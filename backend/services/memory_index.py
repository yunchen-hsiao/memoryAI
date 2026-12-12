"""Decrypted, lightweight per-user memory index built from Supabase (the source of truth).

Used for analytics pages and as the fallback "graph" when Neo4j is not configured or is
unreachable (AuraDB Free instances are deleted after a long pause). The heavy columns
(content, embedding) are never loaded here.

PostgREST returns at most 1000 rows per request by default, so every full-table read in
this project must go through ``fetch_all`` instead of a single ``.execute()``.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable

from security import decrypt_text

PAGE_SIZE = 1000
_CACHE_TTL_SECONDS = 60
_cache: dict[str, tuple[float, list[dict]]] = {}
_cache_lock = threading.Lock()

INDEX_COLUMNS = "id, diary_date, diary_time, emotion_score, importance_weight, topic, summary, keywords"


def fetch_all(build_query: Callable[[], Any], page_size: int = PAGE_SIZE) -> list[dict]:
    """Page through a PostgREST query. ``build_query`` must return a fresh, ordered builder."""
    rows: list[dict] = []
    start = 0
    while True:
        page = build_query().range(start, start + page_size - 1).execute().data or []
        rows.extend(page)
        if len(page) < page_size:
            return rows
        start += page_size


def load_user_memories(supabase, user_id: str, columns: str = INDEX_COLUMNS) -> list[dict]:
    return fetch_all(
        lambda: supabase.table("memories").select(columns)
        .eq("user_id", user_id).order("diary_date").order("id")
    )


def decrypt_index_row(row: dict) -> dict:
    return {
        "id": str(row.get("id")),
        "diary_date": row.get("diary_date"),
        "diary_time": row.get("diary_time"),
        "emotion_score": row.get("emotion_score"),
        "importance_weight": row.get("importance_weight"),
        "topic": decrypt_text(row.get("topic") or ""),
        "summary": decrypt_text(row.get("summary") or ""),
        "keywords": [decrypt_text(k) for k in (row.get("keywords") or []) if k],
    }


def get_memory_index(supabase, user_id: str, use_cache: bool = True) -> list[dict]:
    """All of a user's memories (decrypted, no content/embedding), oldest first."""
    user_id = str(user_id)
    now = time.monotonic()
    if use_cache:
        with _cache_lock:
            cached = _cache.get(user_id)
            if cached and now - cached[0] < _CACHE_TTL_SECONDS:
                return cached[1]
    rows = [decrypt_index_row(row) for row in load_user_memories(supabase, user_id)]
    with _cache_lock:
        _cache[user_id] = (now, rows)
    return rows


def invalidate(user_id: str) -> None:
    with _cache_lock:
        _cache.pop(str(user_id), None)


# ── Pure analytics helpers (no I/O; unit tested) ─────────────────────────────

def mentions(memory: dict, name: str) -> bool:
    """Same matching rule as the dashboard/heatmap pages: keyword or summary hit."""
    return name in (memory.get("keywords") or []) or name in (memory.get("summary") or "")


def person_connections(index: list[dict], name: str, limit: int | None = None) -> list[dict]:
    """Structured events mentioning ``name``, newest first (Neo4j-compatible shape)."""
    hits = [
        {
            "memory_id": m["id"],
            "date": m.get("diary_date"),
            "emotion_score": m.get("emotion_score"),
            "importance_weight": m.get("importance_weight"),
        }
        for m in index if mentions(m, name)
    ]
    hits.sort(key=lambda item: (item.get("date") or "", item["memory_id"]), reverse=True)
    return hits[:limit] if limit is not None else hits


def co_mentioned(index: list[dict], name: str, limit: int = 8,
                 allowed: set[str] | None = None) -> list[dict]:
    counts: dict[str, int] = {}
    for memory in index:
        if not mentions(memory, name):
            continue
        for keyword in set(memory.get("keywords") or []):
            if keyword == name or (allowed is not None and keyword not in allowed):
                continue
            counts[keyword] = counts.get(keyword, 0) + 1
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:limit]
    return [{"name": key, "co_count": value} for key, value in ranked]


def person_relationship_graph(index: list[dict], person_names: list[str]) -> dict:
    """Person-centred graph identical in shape to graph_db.get_person_relationship_graph."""
    names = [n.strip() for n in person_names if n and n.strip()]
    events_by_name: dict[str, list[dict]] = {name: [] for name in names}
    for memory in index:
        for name in names:
            if mentions(memory, name):
                events_by_name[name].append(memory)

    nodes = []
    for name, events in events_by_name.items():
        if not events:
            continue
        scores = [e["emotion_score"] for e in events if e.get("emotion_score") is not None]
        weights = [e["importance_weight"] for e in events if e.get("importance_weight") is not None]
        dates = [e["diary_date"] for e in events if e.get("diary_date")]
        nodes.append({
            "id": name,
            "label": name,
            "size": len(events),
            "event_count": len(events),
            "avg_score": round(sum(scores) / len(scores), 1) if scores else None,
            "avg_importance": round(sum(weights) / len(weights), 1) if weights else None,
            "first_date": min(dates) if dates else None,
            "last_date": max(dates) if dates else None,
        })
    nodes.sort(key=lambda node: (-node["event_count"], node["id"]))

    present = [node["id"] for node in nodes]
    memory_sets = {name: {e["id"] for e in events_by_name[name]} for name in present}
    links = []
    for i, first in enumerate(present):
        for second in present[i + 1:]:
            weight = len(memory_sets[first] & memory_sets[second])
            if weight:
                source, target = sorted((first, second))
                links.append({"source": source, "target": target, "weight": weight})
    links.sort(key=lambda link: -link["weight"])
    return {"nodes": nodes, "links": links[:200]}


def filter_by_scope(index: list[dict], people: list[str] | None = None,
                    date_from: str | None = None, date_to: str | None = None) -> list[dict]:
    result = []
    for memory in index:
        date_value = memory.get("diary_date") or ""
        if date_from and date_value < date_from:
            continue
        if date_to and date_value > date_to:
            continue
        if people and not any(mentions(memory, person) for person in people):
            continue
        result.append(memory)
    return result
