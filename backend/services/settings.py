"""Small, dependency-free runtime settings shared by the API, workers and scripts.

Everything here reads environment variables only; nothing touches the network, so the
functions are safe to import from unit tests.
"""

from __future__ import annotations

import datetime
import os
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_TIMEZONE = "Asia/Taipei"

# Words that refer to the diary author rather than to another person. The author's own
# real name belongs in the SELF_REFERENCE_NAMES env var, never in source code.
_BASE_SELF_REFERENCES = ("我", "自己", "本人")

# Generic nouns the extraction model sometimes emits as "keywords"; they are never people.
GENERIC_KEYWORDS = frozenset({
    "聊天", "訊息", "回覆", "朋友", "晚餐", "午餐", "今天", "明天", "昨天", "感覺",
    "覺得", "事情", "時候", "最近", "有點", "一起", "一下", "一個",
})


def app_timezone_name() -> str:
    return os.environ.get("APP_TIMEZONE", DEFAULT_TIMEZONE).strip() or DEFAULT_TIMEZONE


def resolve_timezone(name: str | None) -> ZoneInfo:
    """Return a ZoneInfo for ``name``; fall back to APP_TIMEZONE, then UTC."""
    for candidate in (name, app_timezone_name(), "UTC"):
        if not candidate:
            continue
        try:
            return ZoneInfo(candidate)
        except (ZoneInfoNotFoundError, ValueError):
            continue
    return ZoneInfo("UTC")


def now_local(tz_name: str | None = None) -> datetime.datetime:
    """Current time in the user's timezone (servers usually run in UTC)."""
    return datetime.datetime.now(resolve_timezone(tz_name))


def utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def self_reference_names() -> frozenset[str]:
    extra = os.environ.get("SELF_REFERENCE_NAMES", "")
    names = {item.strip() for item in extra.split(",") if item.strip()}
    return frozenset(names.union(_BASE_SELF_REFERENCES))


def clean_keywords(keywords: list | None) -> list[str]:
    """Strip, de-duplicate (order kept) and drop self references / generic words."""
    excluded = self_reference_names() | GENERIC_KEYWORDS
    seen: set[str] = set()
    cleaned: list[str] = []
    for keyword in keywords or []:
        if not isinstance(keyword, str):
            continue
        value = keyword.strip()
        if not value or value in excluded or value in seen or len(value) > 100:
            continue
        seen.add(value)
        cleaned.append(value)
    return cleaned


def chat_model() -> str:
    return os.environ.get("COHERE_CHAT_MODEL", "command-r-08-2024").strip() or "command-r-08-2024"


def extraction_model() -> str:
    return os.environ.get("COHERE_EXTRACTION_MODEL", "").strip() or chat_model()


EMBEDDING_MODEL = "gemini-embedding-001"
