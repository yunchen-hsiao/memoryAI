"""Graph queries with automatic fallback.

Neo4j is used when it is configured and reachable. If it is not configured, was deleted
(AuraDB Free removes instances paused for 30 days), or a query fails, the same answer is
computed from the decrypted Supabase memory index, so the person pages keep working.
Every function returns ``(result, source)`` where source is "neo4j" or "supabase".
"""

from __future__ import annotations

import logging
import time

from services import memory_index

logger = logging.getLogger(__name__)

try:
    import graph_db
    _graph_module_loaded = True
except Exception:  # noqa: BLE001 - neo4j package missing or broken
    graph_db = None
    _graph_module_loaded = False

# After a failure, skip Neo4j for a while instead of waiting for a timeout on every call.
_COOLDOWN_SECONDS = 300
_neo4j_down_until = 0.0


def neo4j_enabled() -> bool:
    return bool(_graph_module_loaded and graph_db.is_configured() and time.monotonic() >= _neo4j_down_until)


def neo4j_configured() -> bool:
    return bool(_graph_module_loaded and graph_db.is_configured())


def _mark_down(error: Exception) -> None:
    global _neo4j_down_until
    _neo4j_down_until = time.monotonic() + _COOLDOWN_SECONDS
    logger.warning("neo4j_unavailable_using_supabase_fallback", extra={"error_type": type(error).__name__})


def reset_cooldown() -> None:
    global _neo4j_down_until
    _neo4j_down_until = 0.0


def _try_neo4j(call):
    if not neo4j_enabled():
        return None
    try:
        return call()
    except Exception as error:  # noqa: BLE001
        _mark_down(error)
        return None


def person_connections(supabase, user_id: str, name: str, limit: int | None = 30):
    result = _try_neo4j(lambda: graph_db.get_person_connections(user_id, name, limit=limit))
    if result is not None:
        return result, "neo4j"
    index = memory_index.get_memory_index(supabase, user_id)
    return memory_index.person_connections(index, name, limit), "supabase"


def co_mentioned(supabase, user_id: str, name: str, limit: int = 8):
    result = _try_neo4j(lambda: graph_db.get_co_mentioned_keywords(user_id, name, limit=limit))
    if result is not None:
        return result, "neo4j"
    index = memory_index.get_memory_index(supabase, user_id)
    return memory_index.co_mentioned(index, name, limit), "supabase"


def person_relationship_graph(supabase, user_id: str, person_names: list[str]):
    result = _try_neo4j(lambda: graph_db.get_person_relationship_graph(user_id, person_names))
    if result is not None and (result.get("nodes") or not person_names):
        return result, "neo4j"
    # An empty Neo4j answer for a non-empty person list usually means the graph has not
    # been (re)built yet, e.g. right after creating a new AuraDB instance.
    index = memory_index.get_memory_index(supabase, user_id)
    return memory_index.person_relationship_graph(index, person_names), "supabase"


def full_keyword_graph(supabase, user_id: str):
    result = _try_neo4j(lambda: graph_db.get_full_graph(user_id))
    if result is not None and result.get("nodes"):
        return result, "neo4j"
    index = memory_index.get_memory_index(supabase, user_id)
    counts: dict[str, int] = {}
    for memory in index:
        for keyword in set(memory.get("keywords") or []):
            counts[keyword] = counts.get(keyword, 0) + 1
    names = [k for k, v in sorted(counts.items(), key=lambda i: (-i[1], i[0])) if v > 1][:80]
    nodes = [{"id": n, "label": n, "type": "keyword", "size": counts[n]} for n in names]
    graph = memory_index.person_relationship_graph(index, names)
    return {"nodes": nodes, "links": graph["links"][:150]}, "supabase"


def status() -> dict:
    if not _graph_module_loaded:
        return {"neo4j": "module_unavailable"}
    if not graph_db.is_configured():
        return {"neo4j": "not_configured"}
    if time.monotonic() < _neo4j_down_until:
        return {"neo4j": "unreachable_cooldown"}
    return {"neo4j": "configured"}
