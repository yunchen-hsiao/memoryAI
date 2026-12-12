"""Parse and validate the event lists produced by the extraction model.

The model is asked for a JSON array of events plus one ``__context_update__`` object.
Model output is untrusted: it can be wrapped in prose, contain out-of-range scores, or
"quote" text that never appeared in the diary. Everything is normalized here before it
can reach the database, and ``exact_quote`` is always replaced by text that really
exists in the source.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from services.settings import clean_keywords

_TIME_RE = re.compile(r"(\d{1,2}):(\d{2})")


class AIResponseError(ValueError):
    """The model response could not be turned into usable events."""


def extract_json_array(raw_text: str) -> list:
    """Pull the first JSON array (or single object) out of a model reply."""
    text = (raw_text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", text).strip()

    candidates = []
    start, end = text.find("["), text.rfind("]")
    if start != -1 and end > start:
        candidates.append(text[start:end + 1])
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        candidates.append(text[start:end + 1])
    candidates.append(text)

    for candidate in candidates:
        try:
            parsed = json.loads(candidate, strict=False)
        except (json.JSONDecodeError, ValueError):
            continue
        if isinstance(parsed, list):
            return parsed
        if isinstance(parsed, dict):
            # Some models wrap the array: {"events": [...]}.
            for value in parsed.values():
                if isinstance(value, list):
                    return value
            return [parsed]
    raise AIResponseError("model response did not contain valid JSON")


def _clamp_int(value, low: int, high: int, default: int) -> int:
    try:
        number = int(round(float(value)))
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


def _normalize_time(value) -> str | None:
    if value in (None, "", "null"):
        return None
    match = _TIME_RE.search(str(value))
    if not match:
        return None
    hour, minute = int(match.group(1)), int(match.group(2))
    if hour > 23 or minute > 59:
        return None
    return f"{hour:02d}:{minute:02d}"


def _find_ignoring_whitespace(quote: str, source: str) -> tuple[int, int] | None:
    """Locate ``quote`` in ``source`` when they differ only in spaces/newlines."""
    positions = [i for i, ch in enumerate(source) if not ch.isspace()]
    compact_source = "".join(source[i] for i in positions)
    compact_quote = "".join(quote.split())
    if not compact_quote:
        return None
    start = compact_source.find(compact_quote)
    if start == -1:
        return None
    return positions[start], positions[start + len(compact_quote) - 1] + 1


def _bigrams(text: str) -> set[str]:
    compact = "".join((text or "").split())
    return {compact[i:i + 2] for i in range(len(compact) - 1)}


def ground_quote(quote: str, source: str, max_chars: int = 4000) -> tuple[str, bool]:
    """
    Return (verbatim_text, was_exact).

    1. If the model's quote occurs in the source (ignoring whitespace differences),
       return the source's own text.
    2. Otherwise pick the contiguous run of source paragraphs that best overlaps the
       quote (character-bigram overlap), so stored "original text" is always real text.
    3. With no usable overlap, fall back to the whole source (bounded).
    """
    source = (source or "").strip()
    quote = (quote or "").strip()
    if not source:
        return quote, False
    if not quote:
        return source[:max_chars], False

    if quote in source:
        return quote, True
    span = _find_ignoring_whitespace(quote, source)
    if span:
        return source[span[0]:span[1]], True

    paragraphs = [p.strip() for p in re.split(r"\n+", source) if p.strip()]
    if not paragraphs:
        return source[:max_chars], False
    quote_grams = _bigrams(quote)
    if not quote_grams:
        return source[:max_chars], False

    scores = [len(quote_grams & _bigrams(p)) / max(len(quote_grams), 1) for p in paragraphs]
    best_index = max(range(len(paragraphs)), key=lambda i: scores[i])
    if scores[best_index] < 0.25:
        return source[:max_chars], False

    # Grow the window to neighbouring paragraphs that also overlap noticeably.
    lo = hi = best_index
    while lo > 0 and scores[lo - 1] >= 0.25:
        lo -= 1
    while hi < len(paragraphs) - 1 and scores[hi + 1] >= 0.25:
        hi += 1
    return "\n".join(paragraphs[lo:hi + 1])[:max_chars], False


@dataclass
class ExtractedEvent:
    topic: str
    summary: str
    keywords: list[str]
    involved_people: list[str]
    emotion_score: int
    importance_weight: int
    exact_quote: str
    quote_verified: bool
    diary_time: str | None = None
    timezone: str | None = None
    diary_date: str | None = None
    extra: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "topic": self.topic,
            "summary": self.summary,
            "keywords": self.keywords,
            "involved_people": self.involved_people,
            "emotion_score": self.emotion_score,
            "importance_weight": self.importance_weight,
            "exact_quote": self.exact_quote,
            "quote_verified": self.quote_verified,
            "diary_time": self.diary_time,
            "timezone": self.timezone,
            "diary_date": self.diary_date,
        }


def _valid_timezone(value) -> str | None:
    if not value or value == "null" or not isinstance(value, str):
        return None
    from services.settings import resolve_timezone

    zone = resolve_timezone(value.strip())
    return value.strip() if str(zone) == value.strip() else None


def parse_extraction(
    raw_text: str,
    source_text: str,
    default_date: str | None = None,
) -> tuple[list[ExtractedEvent], str | None]:
    """Parse a model reply into validated events and the optional context update."""
    items = extract_json_array(raw_text)
    context_update: str | None = None
    events: list[ExtractedEvent] = []

    for item in items:
        if not isinstance(item, dict):
            continue
        if "__context_update__" in item:
            value = item.get("__context_update__")
            if isinstance(value, str) and value.strip():
                context_update = value.strip()[:2000]
            continue

        summary = str(item.get("summary") or "").strip()
        topic = str(item.get("topic") or "").strip() or "未分類事件"
        if not summary:
            continue

        people = clean_keywords(item.get("involved_people") or [])
        keywords = clean_keywords(list(item.get("keywords") or []) + people)
        quote, verified = ground_quote(str(item.get("exact_quote") or ""), source_text)

        events.append(ExtractedEvent(
            topic=topic[:200],
            summary=summary[:3000],
            keywords=keywords[:30],
            involved_people=people[:30],
            emotion_score=_clamp_int(item.get("emotion_score"), 0, 100, 50),
            importance_weight=_clamp_int(item.get("importance_weight"), 1, 5, 3),
            exact_quote=quote[:20000],
            quote_verified=verified,
            diary_time=_normalize_time(item.get("diary_time")),
            timezone=_valid_timezone(item.get("timezone")),
            diary_date=default_date,
        ))

    if not events:
        raise AIResponseError("model response contained no usable events")
    return events, context_update


def build_document_embedding_text(date_str: str, topic: str, summary: str,
                                  keywords: list[str], quote: str) -> str:
    """Text embedded for one stored memory. Uses only this event's own source quote."""
    return (
        f"[{date_str}] 標籤:{topic} - {summary}。"
        f"相關細節：{', '.join(keywords or [])}。原文：{(quote or '')[:4000]}"
    )
