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


# Titles the diary uses for *several different* people (「教授」 can be any professor).
# A bare title is never treated as one person; it must be qualified, e.g. 「教授（資料庫）」
# or replaced by a real name. Override with ROLE_TITLES=教授,學姐,... in .env.
_DEFAULT_ROLE_TITLES = ("教授", "老師", "助教", "學姐", "學姊", "學長", "學弟", "學妹", "主管", "室友", "同事")
UNSURE_MARKER = "未確定"


def role_titles() -> tuple[str, ...]:
    configured = os.environ.get("ROLE_TITLES", "")
    titles = [item.strip() for item in configured.split(",") if item.strip()]
    return tuple(titles) if titles else _DEFAULT_ROLE_TITLES


def is_bare_role_title(name: str) -> bool:
    return (name or "").strip() in role_titles()


def is_unresolved_person(name: str) -> bool:
    """Bare titles and 「學姐（未確定）」 style placeholders must not become people."""
    return is_bare_role_title(name) or UNSURE_MARKER in (name or "")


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
    """Strip, de-duplicate (order kept) and drop self references, generic words and bare titles."""
    excluded = self_reference_names() | GENERIC_KEYWORDS
    seen: set[str] = set()
    cleaned: list[str] = []
    for keyword in keywords or []:
        if not isinstance(keyword, str):
            continue
        value = keyword.strip()
        if (not value or value in excluded or value in seen or len(value) > 100
                or is_bare_role_title(value)):
            continue
        seen.add(value)
        cleaned.append(value)
    return cleaned


def chat_model() -> str:
    return os.environ.get("COHERE_CHAT_MODEL", "command-r-08-2024").strip() or "command-r-08-2024"


def extraction_model() -> str:
    return os.environ.get("COHERE_EXTRACTION_MODEL", "").strip() or chat_model()


EMBEDDING_MODEL = "gemini-embedding-001"
