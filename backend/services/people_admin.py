"""People management: rename, merge, mark as not-a-person, aliases and manual profiles.

Names live in two places that must stay in sync: the ``entities`` table (profiles) and
each memory's encrypted ``keywords`` (which drive every statistic and the graph).
"""

from __future__ import annotations

import logging

from security import decrypt_text, encrypt_text
from services import memory_index
from services.memory_writes import after_memory_change
from services.settings import (GENERIC_KEYWORDS, clean_keywords, is_unresolved_person,
                               self_reference_names, utc_now_iso)

logger = logging.getLogger(__name__)

MAX_NAME_LENGTH = 30


class PeopleError(ValueError):
    """User-facing validation error."""


def validate_name(name: str) -> str:
    value = (name or "").strip()
    if not value or len(value) > MAX_NAME_LENGTH:
        raise PeopleError("名稱不可空白，且最多 30 字")
    if value in self_reference_names() or value in GENERIC_KEYWORDS:
        raise PeopleError("這個名稱是你自己或通用詞，不能當成人物")
    return value


# ── reads ────────────────────────────────────────────────────────────────────

def load_exclusions(supabase, user_id: str) -> set[str]:
    try:
        rows = supabase.table("person_exclusions").select("name").eq("user_id", user_id).execute().data or []
        return {r["name"] for r in rows if r.get("name")}
    except Exception:  # noqa: BLE001 - table added by migration 20261212_people_and_reports
        return set()


def load_entities(supabase, user_id: str) -> list[dict]:
    for columns in ("name, relationship, description, aliases, profile_locked, updated_at",
                    "name, relationship, description, aliases", "name, relationship, description"):
        try:
            return supabase.table("entities").select(columns).eq("user_id", user_id).execute().data or []
        except Exception:  # noqa: BLE001 - older databases lack some columns
            continue
    return []


def entity_row(supabase, user_id: str, name: str) -> dict | None:
    rows = supabase.table("entities").select("*").eq("user_id", user_id).eq("name", name).limit(1).execute().data
    return rows[0] if rows else None


def people_overview(index: list[dict], entities: list[dict], exclusions: set[str]) -> dict:
    """Pure: people with counts, plus frequent keywords that could be added as people."""
    people = []
    names = set()
    for entity in entities:
        name = entity.get("name")
        if not name:
            continue
        names.add(name)
        events = [m for m in index if memory_index.mentions(m, name)]
        dates = [m["diary_date"] for m in events if m.get("diary_date")]
        people.append({
            "name": name,
            "relationship": decrypt_text(entity.get("relationship") or ""),
            "description": decrypt_text(entity.get("description") or ""),
            "aliases": list(entity.get("aliases") or []),
            "profile_locked": bool(entity.get("profile_locked")),
            "updated_at": entity.get("updated_at"),
            "event_count": len(events),
            "last_date": max(dates) if dates else None,
        })
    people.sort(key=lambda p: (-p["event_count"], p["name"]))

    counts: dict[str, int] = {}
    for memory in index:
        for keyword in set(clean_keywords(memory.get("keywords"))):
            counts[keyword] = counts.get(keyword, 0) + 1
    candidates = [
        {"name": k, "count": v}
        for k, v in sorted(counts.items(), key=lambda i: (-i[1], i[0]))
        if v >= 2 and k not in names and k not in exclusions and not is_unresolved_person(k) and len(k) <= 20
    ][:30]
    return {"people": people, "candidates": candidates, "excluded": sorted(exclusions)}


# ── keyword rewriting ────────────────────────────────────────────────────────

def replace_keyword(keywords: list[str], old: str, new: str | None) -> list[str]:
    """Replace (or with new=None, remove) ``old``; keeps order, removes duplicates."""
    result: list[str] = []
    for keyword in keywords:
        value = new if keyword == old else keyword
        if value and value not in result:
            result.append(value)
    return result


def rewrite_keyword(supabase, user_id: str, old: str, new: str | None, background_tasks=None) -> int:
    index = memory_index.get_memory_index(supabase, user_id, use_cache=False)
    changed = 0
    for memory in index:
        keywords = memory.get("keywords") or []
        if old not in keywords:
            continue
        updated = replace_keyword(keywords, old, new)
        supabase.table("memories").update({"keywords": [encrypt_text(k) for k in updated]}) \
            .eq("id", memory["id"]).eq("user_id", user_id).execute()
        after_memory_change(supabase, user_id, memory["id"], "upsert", background_tasks,
                            keywords=updated, date_str=memory.get("diary_date") or "",
                            emotion_score=memory.get("emotion_score"),
                            importance_weight=memory.get("importance_weight"))
        changed += 1
    memory_index.invalidate(user_id)
    return changed


# ── writes ───────────────────────────────────────────────────────────────────

def add_person(supabase, user_id: str, name: str) -> None:
    name = validate_name(name)
    try:
        supabase.table("person_exclusions").delete().eq("user_id", user_id).eq("name", name).execute()
    except Exception:  # noqa: BLE001 - exclusions table is optional
        pass
    if not entity_row(supabase, user_id, name):
        supabase.table("entities").insert({"user_id": user_id, "name": name}).execute()


def merge_people(supabase, user_id: str, source: str, target: str, background_tasks=None) -> dict:
    """Everything recorded as ``source`` becomes ``target``; source becomes an alias."""
    source, target = validate_name(source), validate_name(target)
    if source == target:
        raise PeopleError("兩個名稱相同")
    changed = rewrite_keyword(supabase, user_id, source, target, background_tasks)

    source_row = entity_row(supabase, user_id, source)
    target_row = entity_row(supabase, user_id, target)
    aliases = set((target_row or {}).get("aliases") or []) | set((source_row or {}).get("aliases") or []) | {source}
    aliases.discard(target)
    if target_row:
        try:
            supabase.table("entities").update({"aliases": sorted(aliases)}).eq("id", target_row["id"]).execute()
        except Exception:  # noqa: BLE001 - aliases column missing
            logger.warning("alias_update_failed")
        if source_row:
            supabase.table("entities").delete().eq("id", source_row["id"]).execute()
    elif source_row:
        # Plain rename: keep the existing profile under the new name.
        update = {"name": target, "aliases": sorted(aliases)}
        try:
            supabase.table("entities").update(update).eq("id", source_row["id"]).execute()
        except Exception:  # noqa: BLE001
            supabase.table("entities").update({"name": target}).eq("id", source_row["id"]).execute()
    else:
        supabase.table("entities").insert({"user_id": user_id, "name": target}).execute()
    return {"memories_updated": changed, "merged": bool(target_row)}


def mark_not_person(supabase, user_id: str, name: str) -> None:
    name = (name or "").strip()
    if not name:
        raise PeopleError("名稱不可空白")
    try:
        supabase.table("person_exclusions").upsert({"user_id": user_id, "name": name}).execute()
    except Exception as error:  # noqa: BLE001
        raise PeopleError("請先在 Supabase 執行 migration 20261212_people_and_reports.sql") from error
    supabase.table("entities").delete().eq("user_id", user_id).eq("name", name).execute()


def unexclude(supabase, user_id: str, name: str) -> None:
    supabase.table("person_exclusions").delete().eq("user_id", user_id).eq("name", name).execute()


def set_aliases(supabase, user_id: str, name: str, aliases: list[str]) -> list[str]:
    row = entity_row(supabase, user_id, name)
    if not row:
        raise PeopleError("找不到這個人物")
    cleaned = sorted({a.strip() for a in aliases if a and a.strip() and a.strip() != name and len(a.strip()) <= 30})
    try:
        supabase.table("entities").update({"aliases": cleaned}).eq("id", row["id"]).execute()
    except Exception as error:  # noqa: BLE001
        raise PeopleError("請先在 Supabase 執行 migration_aliases.sql") from error
    return cleaned


def update_profile(supabase, user_id: str, name: str, relationship: str | None,
                   description: str | None, locked: bool | None) -> None:
    row = entity_row(supabase, user_id, name)
    if not row:
        raise PeopleError("找不到這個人物")
    update: dict = {"updated_at": utc_now_iso()}
    if relationship is not None:
        update["relationship"] = encrypt_text(relationship.strip()[:300])
    if description is not None:
        update["description"] = encrypt_text(description.strip()[:3000])
    if locked is not None:
        update["profile_locked"] = locked
    try:
        supabase.table("entities").update(update).eq("id", row["id"]).execute()
    except Exception:  # noqa: BLE001 - profile_locked column missing
        update.pop("profile_locked", None)
        supabase.table("entities").update(update).eq("id", row["id"]).execute()
