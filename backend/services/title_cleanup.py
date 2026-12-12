"""Split ambiguous titles (「教授」「學姐」) in existing memories into specific people.

Flow: find events that only say the title → the model suggests who each one is
(「教授（資料庫）」, a real name, …) → the user confirms or edits → keywords are rewritten,
the event is re-embedded, the graph is re-synced and the merged profile is removed.
"""

from __future__ import annotations

import json
import logging
import re

from security import decrypt_text, encrypt_text
from services import memory_index
from services.ai_events import build_document_embedding_text, extract_json_array
from services.entity_resolver import derived_aliases
from services.llm import embed_document, generate
from services.memory_writes import after_memory_change
from services.settings import UNSURE_MARKER, clean_keywords, extraction_model, role_titles

logger = logging.getLogger(__name__)

SUGGEST_BATCH = 20
MAX_EVENTS = 200


def _qualified_prefix(title: str) -> tuple[str, str]:
    return f"{title}（", f"{title}("


def needs_cleanup(memory: dict, title: str, people: frozenset[str] = frozenset()) -> bool:
    """Event refers to ``title`` without saying which person it is.

    A title only in the summary counts as resolved once the event is linked to a
    qualified name (「教授（資料庫）」) or to a known person (e.g. a real name).
    """
    keywords = memory.get("keywords") or []
    if title in keywords or f"{title}（{UNSURE_MARKER}）" in keywords:
        return True
    resolved = any(k.startswith(_qualified_prefix(title)) or k in people for k in keywords)
    return title in (memory.get("summary") or "") and not resolved


def find_title_events(index: list[dict], title: str, people: frozenset[str] = frozenset()) -> list[dict]:
    return [m for m in index if needs_cleanup(m, title, people)]


def person_names(supabase, user_id: str) -> frozenset[str]:
    rows = supabase.table("entities").select("name").eq("user_id", user_id).execute().data or []
    return frozenset(r["name"] for r in rows if r.get("name") and r["name"] not in role_titles())


def title_counts(index: list[dict], people: frozenset[str] = frozenset()) -> list[dict]:
    counts = []
    for title in role_titles():
        count = len(find_title_events(index, title, people))
        if count:
            counts.append({"title": title, "count": count})
    return sorted(counts, key=lambda item: -item["count"])


def known_names_for(entity_rows: list[dict], title: str) -> list[str]:
    """Names already in use (with aliases), qualified names for this title first."""
    prefixes = _qualified_prefix(title)
    labels = []
    for row in entity_rows:
        name = row.get("name") or ""
        if not name or name in role_titles() or UNSURE_MARKER in name:
            continue
        aliases = [a for a in (row.get("aliases") or []) if a]
        labels.append((not name.startswith(prefixes), f"{name}（{'、'.join(aliases[:4])}）" if aliases else name))
    return [label for _, label in sorted(labels)]


def build_suggest_prompt(title: str, known: list[str], events: list[dict]) -> str:
    lines = [
        f"- id={e['id']}｜{e.get('diary_date')}｜{e.get('topic', '')}｜摘要：{e.get('summary', '')}｜原文：{e.get('excerpt', '')}"
        for e in events
    ]
    if title in ("教授", "老師", "助教"):
        rule = (f"判斷每則事件裡的「{title}」是誰：能看出本名（包括從已知人物的別稱判斷）就寫本名；"
                f"看不出本名就寫是哪門課的{title}，格式「{title}（課名）」，例如「{title}（資料庫）」。")
    else:
        rule = f"判斷每則事件裡的「{title}」是誰，原文、摘要或已知人物的別稱能看出本名就寫本名。"
    return f"""以下是日記中用「{title}」稱呼某人的事件。{rule}
已知人物如下（括號內是別稱），同一人請一字不差地沿用本名：{'、'.join(known) or '（目前沒有）'}
看不出來是哪一位時，寫「{title}（{UNSURE_MARKER}）」，不要猜。
一則事件提到兩位時可以列兩個；如果「{title}」在該事件裡不是指具體某人，回傳空陣列。

只輸出 JSON 物件，key 是事件 id，value 是名稱陣列，例如：
{{"<id>": ["{title}（資料庫）"]}}

【事件】
{chr(10).join(lines)}
"""


def parse_suggestions(raw: str, valid_ids: set[str]) -> dict[str, list[str]]:
    text = (raw or "").strip()
    match = re.search(r"\{.*\}", text, re.S)
    data = None
    if match:
        try:
            data = json.loads(match.group(0), strict=False)
        except json.JSONDecodeError:
            data = None
    if not isinstance(data, dict):
        # Fallback: a list of {"id": ..., "names": [...]} objects.
        try:
            data = {str(i.get("id")): i.get("names") for i in extract_json_array(text) if isinstance(i, dict)}
        except Exception:  # noqa: BLE001
            return {}
    result = {}
    for key, value in data.items():
        if str(key) in valid_ids and isinstance(value, list):
            result[str(key)] = [str(v).strip() for v in value if str(v).strip()][:5]
    return result


def suggest(supabase, user_id: str, title: str) -> dict:
    index = memory_index.get_memory_index(supabase, user_id, use_cache=False)
    events = find_title_events(index, title, person_names(supabase, user_id))[:MAX_EVENTS]
    try:
        entity_rows = supabase.table("entities").select("name, aliases").eq("user_id", user_id).execute().data or []
    except Exception:  # noqa: BLE001 - aliases column is optional
        entity_rows = supabase.table("entities").select("name").eq("user_id", user_id).execute().data or []
    known = known_names_for(entity_rows, title)

    ids = [e["id"] for e in events]
    contents: dict[str, str] = {}
    for start in range(0, len(ids), 100):
        rows = supabase.table("memories").select("id, content").eq("user_id", user_id) \
            .in_("id", ids[start:start + 100]).execute().data or []
        contents.update({str(r["id"]): decrypt_text(r.get("content") or "") for r in rows})
    for event in events:
        event["excerpt"] = " ".join(contents.get(event["id"], "").split())[:300]

    suggestions: dict[str, list[str]] = {}
    for start in range(0, len(events), SUGGEST_BATCH):
        batch = events[start:start + SUGGEST_BATCH]
        try:
            raw = generate([{"role": "user", "content": build_suggest_prompt(title, known, batch)}],
                           max_tokens=2000, model=extraction_model(), temperature=0.1)
            suggestions.update(parse_suggestions(raw, {e["id"] for e in batch}))
        except Exception as error:  # noqa: BLE001 - user can still fill names by hand
            logger.warning("title_suggest_failed", extra={"error_type": type(error).__name__})

    return {
        "title": title,
        "known_names": known,
        "events": [
            {
                "memory_id": e["id"],
                "date": e.get("diary_date"),
                "topic": e.get("topic"),
                "summary": e.get("summary"),
                "excerpt": e.get("excerpt"),
                "suggested": suggestions.get(e["id"], [f"{title}（{UNSURE_MARKER}）"]),
            }
            for e in events
        ],
    }


def replace_title(keywords: list[str], title: str, names: list[str]) -> list[str]:
    kept = [k for k in keywords if k != title and k != f"{title}（{UNSURE_MARKER}）"]
    return clean_keywords(kept + names)


def learned_aliases(title: str, assignments: list[dict]) -> dict[str, set[str]]:
    """User replaced 「教授（資料庫）」 with a real name → remember 資料庫教授 = that person."""
    prefixes = _qualified_prefix(title)
    learned: dict[str, set[str]] = {}
    for assignment in assignments:
        suggested = [s for s in assignment.get("suggested") or []
                     if s.startswith(prefixes) and UNSURE_MARKER not in s]
        chosen = [n.strip() for n in assignment.get("names") or []
                  if n.strip() and not n.strip().startswith(prefixes) and n.strip() not in role_titles()]
        # Only unambiguous one-to-one replacements teach an alias.
        if len(suggested) == 1 and len(chosen) == 1:
            learned.setdefault(chosen[0], set()).update([suggested[0], *derived_aliases(suggested[0])])
    return learned


def save_aliases(supabase, user_id: str, learned: dict[str, set[str]]) -> int:
    saved = 0
    for name, aliases in learned.items():
        try:
            rows = supabase.table("entities").select("id, aliases").eq("user_id", user_id) \
                .eq("name", name).limit(1).execute().data or []
            if rows:
                merged = sorted(set(rows[0].get("aliases") or []) | aliases)
                supabase.table("entities").update({"aliases": merged}).eq("id", rows[0]["id"]).execute()
            else:
                supabase.table("entities").insert({"user_id": user_id, "name": name,
                                                   "aliases": sorted(aliases)}).execute()
            saved += 1
        except Exception:  # noqa: BLE001 - needs migration_aliases.sql
            logger.warning("entity_alias_save_failed")
    return saved


def apply(supabase, user_id: str, title: str, assignments: list[dict], background_tasks=None) -> dict:
    updated = 0
    new_names: set[str] = set()
    for assignment in assignments:
        memory_id = str(assignment["memory_id"])
        names = [n.strip() for n in assignment.get("names", []) if n and n.strip()][:5]
        rows = supabase.table("memories").select(
            "diary_date, topic, summary, content, keywords, emotion_score, importance_weight"
        ).eq("id", memory_id).eq("user_id", user_id).limit(1).execute().data or []
        if not rows:
            continue
        row = rows[0]
        keywords = [decrypt_text(k) for k in (row.get("keywords") or [])]
        new_keywords = replace_title(keywords, title, names)
        if new_keywords == keywords:
            continue
        embedding = embed_document(build_document_embedding_text(
            row.get("diary_date") or "", decrypt_text(row.get("topic") or ""),
            decrypt_text(row.get("summary") or ""), new_keywords, decrypt_text(row.get("content") or "")))
        supabase.table("memories").update({
            "keywords": [encrypt_text(k) for k in new_keywords],
            "embedding": embedding,
        }).eq("id", memory_id).eq("user_id", user_id).execute()
        after_memory_change(supabase, user_id, memory_id, "upsert", background_tasks,
                            keywords=new_keywords, date_str=row.get("diary_date") or "",
                            emotion_score=row.get("emotion_score"),
                            importance_weight=row.get("importance_weight"))
        new_names.update(n for n in names if UNSURE_MARKER not in n)
        updated += 1

    # The merged 「教授」 profile described several people at once; remove it.
    supabase.table("entities").delete().eq("user_id", user_id).eq("name", title).execute()
    aliases_saved = save_aliases(supabase, user_id, learned_aliases(title, assignments))
    # Make sure every assigned person exists so the events count as resolved right away;
    # the profile job fills in description/relationship afterwards.
    existing = person_names(supabase, user_id)
    for name in sorted(new_names - existing):
        try:
            supabase.table("entities").insert({"user_id": user_id, "name": name}).execute()
        except Exception:  # noqa: BLE001
            logger.warning("entity_placeholder_insert_failed")
    memory_index.invalidate(user_id)
    return {"updated": updated, "new_names": sorted(new_names), "aliases_saved": aliases_saved}
