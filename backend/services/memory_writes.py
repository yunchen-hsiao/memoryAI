"""Shared write-side helpers: encryption of memory rows, graph sync, cache invalidation."""

from __future__ import annotations

import logging

from fastapi import BackgroundTasks

from security import content_hash, encrypt_text
from services import graph_service, memory_index
from services.graph_outbox import enqueue_graph_sync_job

logger = logging.getLogger(__name__)


def encrypted_memory_row(user_id: str, *, diary_date: str, topic: str, summary: str,
                         content: str, keywords: list[str], emotion_score: int,
                         importance_weight: int, embedding: list[float],
                         diary_time: str | None = None, timezone: str | None = None,
                         with_hash: bool = True, hash_value: str | None = None) -> dict:
    row = {
        "user_id": user_id,
        "diary_date": diary_date,
        "diary_time": diary_time,
        "timezone": timezone,
        "topic": encrypt_text(topic),
        "summary": encrypt_text(summary),
        "content": encrypt_text(content or summary),
        "keywords": [encrypt_text(k) for k in keywords],
        "emotion_score": emotion_score,
        "importance_weight": importance_weight,
        "embedding": embedding,
    }
    if with_hash:
        row["content_hash"] = hash_value or content_hash(user_id, content or summary)
    return row


def is_missing_column_error(error: Exception, column: str) -> bool:
    text = str(error)
    return column in text and ("column" in text.lower() or "PGRST204" in text)


def after_memory_change(supabase, user_id: str, memory_id: str, operation: str,
                        background_tasks: BackgroundTasks | None,
                        keywords: list[str] | None = None, date_str: str = "",
                        emotion_score: int | None = None, importance_weight: int | None = None) -> bool:
    """Invalidate caches and keep Neo4j in sync (durable outbox first)."""
    memory_index.invalidate(user_id)
    if not graph_service.neo4j_configured():
        return False
    if enqueue_graph_sync_job(supabase, user_id, memory_id, operation):
        return True
    if background_tasks is None:
        return False
    # Outbox table missing (old database): apply directly after the response.
    import graph_db

    if operation == "delete":
        background_tasks.add_task(_safe, graph_db.delete_event_from_graph, user_id, memory_id)
    else:
        background_tasks.add_task(
            _safe, graph_db.upsert_event_to_graph, user_id, memory_id, date_str,
            keywords or [], emotion_score, importance_weight,
        )
    return False


def _safe(function, *args):
    try:
        function(*args)
    except Exception as error:  # noqa: BLE001
        logger.warning("graph_direct_sync_failed", extra={"error_type": type(error).__name__})
