"""Thin wrappers around the Cohere (generation) and Gemini (embedding) clients.

Clients are created lazily so tests and scripts can import this module without keys.
All calls retry transient provider errors (429 rate limits, 5xx, timeouts) with
exponential backoff.
"""

from __future__ import annotations

import logging
import os
import time
from typing import Callable, TypeVar

from services.settings import EMBEDDING_MODEL, chat_model

logger = logging.getLogger(__name__)
T = TypeVar("T")

_cohere_client = None
_genai_client = None

_TRANSIENT_MARKERS = (
    "429", "too many requests", "rate limit", "500", "502", "503", "504",
    "unavailable", "timeout", "timed out", "overloaded", "resource_exhausted",
)


def _is_transient(error: Exception) -> bool:
    status = getattr(error, "status_code", None) or getattr(error, "code", None)
    if isinstance(status, int) and (status == 429 or status >= 500):
        return True
    text = f"{type(error).__name__} {error}".lower()
    return any(marker in text for marker in _TRANSIENT_MARKERS)


def with_retries(call: Callable[[], T], attempts: int = 4, base_delay: float = 2.0) -> T:
    for attempt in range(attempts):
        try:
            return call()
        except Exception as error:  # noqa: BLE001 - provider SDKs raise many types
            if attempt == attempts - 1 or not _is_transient(error):
                raise
            delay = base_delay * (2 ** attempt)
            logger.warning(
                "llm_transient_error_retrying",
                extra={"error_type": type(error).__name__},
            )
            time.sleep(delay)
    raise RuntimeError("unreachable")


def cohere_client():
    global _cohere_client
    if _cohere_client is None:
        import cohere

        _cohere_client = cohere.ClientV2(os.environ["COHERE_API_KEY"])
    return _cohere_client


def genai_client():
    global _genai_client
    if _genai_client is None:
        from google import genai

        _genai_client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    return _genai_client


def generate(messages: list[dict], max_tokens: int = 4000, model: str | None = None,
             temperature: float | None = None) -> str:
    """Run a chat completion and return the reply text."""
    kwargs = {"model": model or chat_model(), "messages": messages, "max_tokens": max_tokens}
    if temperature is not None:
        kwargs["temperature"] = temperature

    response = with_retries(lambda: cohere_client().chat(**kwargs))
    parts = getattr(response.message, "content", None) or []
    return "".join(getattr(part, "text", "") or "" for part in parts)


def _embed(text: str, task_type: str) -> list[float]:
    from google.genai import types

    response = with_retries(lambda: genai_client().models.embed_content(
        model=EMBEDDING_MODEL,
        contents=text,
        config=types.EmbedContentConfig(task_type=task_type),
    ))
    return list(response.embeddings[0].values)


def embed_query(text: str) -> list[float]:
    """Embedding for a search question."""
    return _embed(text, "RETRIEVAL_QUERY")


def embed_document(text: str) -> list[float]:
    """Embedding for a stored memory. Must match scripts/reembed_memories.py."""
    return _embed(text, "RETRIEVAL_DOCUMENT")
