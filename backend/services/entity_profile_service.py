"""
Person profiles ("核心人物檔案").

One implementation shared by:
- the import flow (update only the people mentioned in the new diary), and
- scripts/build_entities.py (full rebuild over all memories).

Profiles (description / relationship) are personality analyses of real people, so they
are encrypted at rest like every other piece of diary-derived text. ``name`` stays
plaintext because chat matching and the person graph look people up by name.
"""

from __future__ import annotations

import json
import logging
import os
import time
from typing import Callable

from security import decrypt_text, encrypt_text
from services.llm import genai_client, with_retries
from services.memory_index import fetch_all
from services.settings import GENERIC_KEYWORDS, is_unresolved_person, self_reference_names, utc_now_iso

logger = logging.getLogger(__name__)

MIN_MENTIONS = 2
MAX_PROFILE_SOURCE_CHARS = 24_000
_supabase = None


def _get_supabase():
    global _supabase
    if _supabase is None:
        from supabase import create_client

        _supabase = create_client(
            os.environ["SUPABASE_URL"],
            os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or os.environ["SUPABASE_KEY"],
        )
    return _supabase


def profile_model() -> str:
    return os.environ.get("GEMINI_PROFILE_MODEL", "gemini-3.5-flash")


def build_profile_prompt(entity_name: str, memories_text: str) -> str:
    return f"""
你是一個細心的人際關係分析師。以下是日記主人與關鍵字「{entity_name}」過去的互動紀錄。
首先，判斷「{entity_name}」是不是具體的「人物」或「真實生活中的人群」（例如：室友、學姐、同事）。
如果它是地點（如台北）、課程、物品、專案或抽象概念，請只回傳 {{"is_person": false}}。

如果是人物，請只根據下面的互動紀錄整理：
{{
  "is_person": true,
  "description": "{entity_name} 在這些紀錄中呈現的行為模式、溝通方式與常見情境（100-200字）。只寫紀錄能支持的觀察，推測請用「可能」，不要下診斷或貼人格標籤。",
  "relationship": "他與日記主人的關係（一句話）"
}}
只輸出 JSON。

【互動紀錄】
{memories_text}
"""


def load_decrypted_memories(supabase, user_id: str) -> list[dict]:
    rows = fetch_all(
        lambda: supabase.table("memories").select("id, summary, content, keywords, diary_date")
        .eq("user_id", user_id).order("diary_date").order("id")
    )
    for row in rows:
        row["summary"] = decrypt_text(row.get("summary") or "")
        row["content"] = decrypt_text(row.get("content") or "")
        row["keywords"] = [decrypt_text(k) for k in (row.get("keywords") or []) if k]
    return rows


def related_memories(memories: list[dict], name: str) -> list[dict]:
    return [m for m in memories if name in (m.get("keywords") or []) or name in (m.get("summary") or "")]


def candidate_names(memories: list[dict], limit: int = 15) -> list[str]:
    excluded = self_reference_names() | GENERIC_KEYWORDS
    counts: dict[str, int] = {}
    for memory in memories:
        for keyword in set(memory.get("keywords") or []):
            if not keyword or len(keyword) > 20 or keyword in excluded or is_unresolved_person(keyword):
                continue
            counts[keyword] = counts.get(keyword, 0) + 1
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return [name for name, count in ranked if count >= MIN_MENTIONS][:limit]


def _generate_profile(entity_name: str, related: list[dict]) -> dict:
    from google.genai import types

    lines, used = [], 0
    for memory in reversed(related):  # newest first so the budget keeps recent context
        line = f"[{memory['diary_date']}] {memory.get('content') or memory.get('summary')}"
        if used + len(line) > MAX_PROFILE_SOURCE_CHARS:
            break
        lines.append(line)
        used += len(line)
    prompt = build_profile_prompt(entity_name, "\n".join(reversed(lines)))
    response = with_retries(lambda: genai_client().models.generate_content(
        model=profile_model(),
        contents=prompt,
        config=types.GenerateContentConfig(response_mime_type="application/json"),
    ))
    profile = json.loads(response.text)
    if not isinstance(profile, dict):
        raise ValueError("profile response is not a JSON object")
    return profile


def _save_profile(supabase, user_id: str, name: str, profile: dict) -> None:
    existing = supabase.table("entities").select("*").eq("name", name).eq("user_id", user_id).limit(1).execute().data
    if existing and existing[0].get("profile_locked"):
        return  # the user wrote this profile by hand
    if not profile.get("is_person", True):
        supabase.table("entities").delete().eq("name", name).eq("user_id", user_id).execute()
        return
    record = {
        "description": encrypt_text(str(profile.get("description") or "")[:3000]),
        "relationship": encrypt_text(str(profile.get("relationship") or "")[:300]),
        "updated_at": utc_now_iso(),
    }
    if existing:
        supabase.table("entities").update(record).eq("id", existing[0]["id"]).execute()
    else:
        supabase.table("entities").insert({"user_id": user_id, "name": name, **record}).execute()


def _sync_graph_person_labels(supabase, user_id: str) -> None:
    try:
        import graph_db

        if not graph_db.is_configured():
            return
        names = [row["name"] for row in supabase.table("entities").select("name")
                 .eq("user_id", user_id).execute().data or [] if row.get("name")]
        graph_db.sync_person_labels(user_id, names)
    except Exception:  # noqa: BLE001 - labels are cosmetic; never fail profiling for them
        logger.info("graph_person_label_sync_skipped")


def update_entity_profiles(user_id: str, names: list[str],
                           progress: Callable[[str], None] | None = None,
                           pause_seconds: float = 0.0) -> dict:
    """(Re)build profiles for ``names``. One failure never stops the others."""
    excluded = self_reference_names() | GENERIC_KEYWORDS
    names = [n.strip() for n in (names or [])
             if n and n.strip() and n.strip() not in excluded and not is_unresolved_person(n)]
    result = {"updated": 0, "skipped": 0, "failed": 0}
    if not names:
        return result

    supabase = _get_supabase()
    from services.people_admin import load_exclusions

    excluded_by_user = load_exclusions(supabase, user_id)
    names = [n for n in names if n not in excluded_by_user]
    memories = load_decrypted_memories(supabase, user_id)
    for name in names:
        related = related_memories(memories, name)
        if len(related) < MIN_MENTIONS:
            result["skipped"] += 1
            continue
        try:
            if progress:
                progress(name)
            _save_profile(supabase, user_id, name, _generate_profile(name, related))
            result["updated"] += 1
        except Exception as error:  # noqa: BLE001
            result["failed"] += 1
            logger.warning("entity_profile_failed", extra={"error_type": type(error).__name__})
        if pause_seconds:
            time.sleep(pause_seconds)

    _sync_graph_person_labels(supabase, user_id)
    return result


def rebuild_all_entity_profiles(user_id: str, progress: Callable[[str], None] | None = None) -> dict:
    """Full rebuild: pick the most-mentioned keywords and profile each one."""
    supabase = _get_supabase()
    names = candidate_names(load_decrypted_memories(supabase, user_id))
    # Gemini free tier is ~15 requests/minute; pause between people.
    return update_entity_profiles(user_id, names, progress=progress, pause_seconds=4.5)
