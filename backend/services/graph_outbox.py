"""Durable Neo4j synchronization queue backed by Supabase.

The outbox stores only (user_id, memory_id, operation). The worker re-reads the memory
from Supabase when it runs, so the queue never holds plaintext keywords (earlier versions
stored people's names in the jsonb payload) and always applies the latest state.
"""

from __future__ import annotations

import json
import logging
import socket
from typing import Any

logger = logging.getLogger(__name__)


def _graph_db():
    import graph_db

    return graph_db


def enqueue_graph_sync_job(
    supabase_client: Any,
    user_id: str,
    memory_id: str,
    operation: str,
    payload: dict[str, Any] | None = None,  # kept for call compatibility; not stored
) -> bool:
    """Queue a graph operation. Returns False when Neo4j is not configured or the queue is absent."""
    if operation not in {"upsert", "delete"}:
        raise ValueError("unsupported graph sync operation")
    try:
        if not _graph_db().is_configured():
            return False
    except Exception:  # noqa: BLE001
        return False

    try:
        result = supabase_client.table("graph_sync_outbox").insert({
            "user_id": user_id,
            "memory_id": memory_id,
            "operation": operation,
            "payload": {},
        }).execute()
        return bool(result.data)
    except Exception as error:  # noqa: BLE001
        logger.warning("graph_outbox_enqueue_failed", extra={"error_type": type(error).__name__})
        return False


def _apply_job(supabase_client: Any, job: dict) -> None:
    from security import decrypt_text
    from services.settings import clean_keywords

    graph_db = _graph_db()
    user_id = str(job["user_id"])
    memory_id = str(job["memory_id"])
    if job["operation"] == "delete":
        graph_db.delete_event_from_graph(user_id, memory_id)
        return

    rows = supabase_client.table("memories").select(
        "id, diary_date, keywords, emotion_score, importance_weight"
    ).eq("id", memory_id).eq("user_id", user_id).limit(1).execute().data or []
    if not rows:
        # Memory was deleted after the upsert was queued.
        graph_db.delete_event_from_graph(user_id, memory_id)
        return

    row = rows[0]
    payload = job.get("payload") or {}
    if isinstance(payload, str):
        payload = json.loads(payload or "{}")
    keywords = clean_keywords([decrypt_text(k) for k in (row.get("keywords") or [])])
    graph_db.upsert_event_to_graph(
        user_id=user_id,
        memory_id=memory_id,
        date_str=str(row.get("diary_date") or ""),
        keywords=keywords,
        emotion_score=row.get("emotion_score"),
        importance_weight=row.get("importance_weight"),
    )


def process_graph_sync_jobs(
    supabase_client: Any,
    limit: int = 10,
    worker_id: str | None = None,
) -> dict[str, int]:
    """Claim and process a bounded batch of idempotent Neo4j operations."""
    if not _graph_db().is_configured():
        return {"claimed": 0, "completed": 0, "failed": 0, "skipped": "neo4j_not_configured"}

    worker_id = worker_id or f"{socket.gethostname()}-{id(supabase_client)}"
    claimed = supabase_client.rpc(
        "claim_graph_sync_jobs",
        {"p_worker_id": worker_id, "p_limit": limit},
    ).execute().data or []
    completed = 0
    failed = 0

    for job in claimed:
        job_id = str(job["id"])
        try:
            _apply_job(supabase_client, job)
            supabase_client.rpc(
                "complete_graph_sync_job",
                {"p_job_id": job_id, "p_success": True, "p_error": None},
            ).execute()
            completed += 1
        except Exception as error:  # noqa: BLE001
            failed += 1
            logger.warning("graph_job_failed", extra={"job_id": job_id, "error_type": type(error).__name__})
            try:
                supabase_client.rpc(
                    "complete_graph_sync_job",
                    {"p_job_id": job_id, "p_success": False, "p_error": f"{type(error).__name__}: {error}"[:500]},
                ).execute()
            except Exception:  # noqa: BLE001
                logger.exception("graph_job_status_update_failed", extra={"job_id": job_id})

    return {"claimed": len(claimed), "completed": completed, "failed": failed}
