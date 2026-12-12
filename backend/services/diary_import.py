"""Import one day of diary text: extract events, store them, update the life context.

Shared by POST /api/import/single and scripts/import_history_v2.py so both behave the same.
"""

from __future__ import annotations

import hashlib
import logging
from typing import Any, Callable

from security import content_hash, decrypt_text, encrypt_text
from services import life_context as life_context_service
from services import memory_index
from services.ai_events import AIResponseError, ExtractedEvent, build_document_embedding_text, parse_extraction
from services.background_jobs import JobConflict, JobStoreUnavailable, enqueue_background_job
from services.extraction_prompts import build_extraction_prompt
from services.llm import embed_document, generate
from services.memory_writes import encrypted_memory_row, is_missing_column_error
from services.settings import extraction_model, is_unresolved_person, role_titles

logger = logging.getLogger(__name__)


class ExtractionFailed(RuntimeError):
    """The model did not return usable events after retrying."""


def normalize_import_content(content: str) -> str:
    return (content or "").replace("\r\n", "\n").replace("\r", "\n").strip()


def import_source_hash(content: str) -> str:
    return hashlib.sha256(normalize_import_content(content).encode("utf-8")).hexdigest()


def _latest_snapshot(supabase, user_id: str, date_str: str) -> dict | None:
    try:
        rows = supabase.table("memory_imports").select("source_hash, source_content") \
            .eq("user_id", user_id).eq("diary_date", date_str) \
            .order("created_at", desc=True).limit(1).execute().data
        return rows[0] if rows else None
    except Exception:  # noqa: BLE001 - table optional before migration
        logger.info("memory_imports_unavailable")
        return None


def _save_snapshot(supabase, user_id: str, date_str: str, content: str) -> None:
    normalized = normalize_import_content(content)
    try:
        supabase.table("memory_imports").insert({
            "user_id": user_id,
            "diary_date": date_str,
            "source_hash": import_source_hash(normalized),
            "source_content": encrypt_text(normalized),
        }).execute()
    except Exception:  # noqa: BLE001
        logger.warning("memory_import_snapshot_save_failed")


def _existing_hashes(supabase, user_id: str, date_str: str) -> set[str]:
    try:
        rows = supabase.table("memories").select("content, content_hash") \
            .eq("diary_date", date_str).eq("user_id", user_id).execute().data or []
    except Exception as error:  # noqa: BLE001
        if not is_missing_column_error(error, "content_hash"):
            raise
        rows = supabase.table("memories").select("content") \
            .eq("diary_date", date_str).eq("user_id", user_id).execute().data or []
    hashes = {row["content_hash"] for row in rows if row.get("content_hash")}
    hashes |= {content_hash(user_id, decrypt_text(row["content"])) for row in rows if row.get("content")}
    return hashes


def known_people(supabase, user_id: str) -> list[str]:
    """People for the prompt, with aliases: 「王大明（資料庫教授、教授（資料庫））」."""
    try:
        rows = supabase.table("entities").select("name, aliases").eq("user_id", user_id).execute().data or []
    except Exception:  # noqa: BLE001 - aliases column is optional
        try:
            rows = supabase.table("entities").select("name").eq("user_id", user_id).execute().data or []
        except Exception:  # noqa: BLE001
            return []
    people = []
    for row in rows:
        name = row.get("name")
        if not name or is_unresolved_person(name):
            continue
        aliases = [a for a in (row.get("aliases") or []) if a]
        people.append(f"{name}（{'、'.join(aliases[:4])}）" if aliases else name)
    return sorted(people)


def extract_events(supabase, user_id: str, source_label: str, source_text: str,
                   default_date: str | None) -> tuple[list[ExtractedEvent], str | None]:
    prompt = build_extraction_prompt(
        source_label, source_text, life_context_service.get_life_context(supabase, user_id),
        known_people=known_people(supabase, user_id), titles=role_titles())
    last_error: Exception | None = None
    for _ in range(2):  # one more attempt if the JSON is broken
        raw = generate([{"role": "user", "content": prompt}], max_tokens=4000,
                       model=extraction_model(), temperature=0.2)
        try:
            return parse_extraction(raw, source_text, default_date)
        except AIResponseError as error:
            last_error = error
    raise ExtractionFailed("AI 回傳的事件格式無法解析") from last_error


def queue_profile_update(supabase, user_id: str, events: list[ExtractedEvent]) -> str | None:
    names = sorted({name for event in events for name in event.keywords if not is_unresolved_person(name)})
    if not names:
        return None
    try:
        return enqueue_background_job(supabase, user_id, "entity_profile", {"mentioned_names": names})
    except JobConflict:
        logger.info("entity_profile_job_already_active")
    except JobStoreUnavailable:
        logger.warning("entity_profile_job_store_unavailable")
    return None


def import_diary_day(
    supabase: Any,
    user_id: str,
    date_str: str,
    content: str,
    on_inserted: Callable[[str, ExtractedEvent], None] | None = None,
) -> dict:
    """Returns a result dict; raises ExtractionFailed when the model output is unusable."""
    normalized = normalize_import_content(content)
    if not normalized:
        raise ValueError("diary content is empty")

    snapshot = _latest_snapshot(supabase, user_id, date_str)
    if snapshot and snapshot.get("source_hash") == import_source_hash(normalized):
        return {"success": True, "skipped": True, "message": "Content already imported"}

    # Same day re-imported with paragraphs appended: only analyse the new tail.
    analysis_content = normalized
    if snapshot and snapshot.get("source_content"):
        previous = normalize_import_content(decrypt_text(snapshot["source_content"]))
        if previous and normalized.startswith(previous):
            analysis_content = normalized[len(previous):].strip()
            if not analysis_content:
                return {"success": True, "skipped": True, "message": "Content already imported"}

    existing = _existing_hashes(supabase, user_id, date_str)
    events, context_update = extract_events(
        supabase, user_id, f"{date_str} 的日記", analysis_content, date_str)

    rows, row_events, skipped = [], [], 0
    batch_hashes: set[str] = set()
    for event in events:
        quote_hash = content_hash(user_id, event.exact_quote)
        if quote_hash in batch_hashes:
            # Two events of this import were grounded to the same paragraph: keep both.
            quote_hash = content_hash(user_id, f"{event.exact_quote}\n{event.summary}")
        elif quote_hash in existing:
            skipped += 1  # stored by an earlier import of this date
            continue
        batch_hashes.add(quote_hash)
        embedding = embed_document(build_document_embedding_text(
            date_str, event.topic, event.summary, event.keywords, event.exact_quote))
        rows.append(encrypted_memory_row(
            user_id, diary_date=date_str, diary_time=event.diary_time, timezone=event.timezone,
            topic=event.topic, summary=event.summary, content=event.exact_quote,
            keywords=event.keywords, emotion_score=event.emotion_score,
            importance_weight=event.importance_weight, embedding=embedding, hash_value=quote_hash,
        ))
        row_events.append(event)

    # One insert for the whole day: either all of the day's events are stored or none.
    inserted: list[dict] = []
    if rows:
        try:
            inserted = supabase.table("memories").insert(rows).execute().data or []
        except Exception as error:  # noqa: BLE001
            if not is_missing_column_error(error, "content_hash"):
                raise
            for row in rows:
                row.pop("content_hash", None)
            inserted = supabase.table("memories").insert(rows).execute().data or []

    memory_index.invalidate(user_id)
    if on_inserted:
        for row, event in zip(inserted, row_events):  # PostgREST keeps request order
            on_inserted(str(row["id"]), event)

    _save_snapshot(supabase, user_id, date_str, normalized)
    if context_update:
        # Diary imports have no review step, so the update is applied (previous value kept in history).
        life_context_service.set_life_context(supabase, user_id, context_update, "diary_import")

    return {
        "success": True,
        "inserted_count": len(inserted),
        "skipped_event_count": skipped,
        "unverified_quote_count": sum(1 for e in events if not e.quote_verified),
        "appended": analysis_content != normalized,
        "entity_profile_job_id": queue_profile_update(supabase, user_id, events),
    }
