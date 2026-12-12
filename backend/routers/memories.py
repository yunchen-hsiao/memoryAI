"""記憶時光機 CRUD."""

from __future__ import annotations

import base64
import binascii
import json
import uuid
from datetime import date as Date, time as Time

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status

from app_core import get_current_user, raise_internal_error, supabase
from schemas import MemoryCreate, MemoryUpdate
from security import decrypt_text, encrypt_text
from services.ai_events import build_document_embedding_text
from services.llm import embed_document
from services.memory_writes import after_memory_change, encrypted_memory_row, is_missing_column_error
from services.settings import clean_keywords

router = APIRouter(prefix="/api/memories", tags=["memories"])


def encode_cursor(memory: dict) -> str:
    payload = {
        "date": memory.get("diary_date") or "0001-01-01",
        "time": memory.get("diary_time"),
        "id": str(memory.get("id")),
    }
    encoded = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(encoded).decode("ascii").rstrip("=")


def decode_cursor(cursor: str | None) -> dict | None:
    if not cursor:
        return None
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
        cursor_date = Date.fromisoformat(str(payload["date"]))
        cursor_time = Time.fromisoformat(str(payload["time"])) if payload.get("time") else None
        cursor_id = uuid.UUID(str(payload["id"]))
    except (binascii.Error, KeyError, TypeError, ValueError, json.JSONDecodeError, UnicodeError) as error:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="cursor 格式無效，請重新載入記憶時間軸。") from error
    return {"date": cursor_date.isoformat(), "time": cursor_time.isoformat() if cursor_time else None,
            "id": str(cursor_id)}


def _require_uuid(memory_id: str) -> str:
    try:
        return str(uuid.UUID(memory_id))
    except ValueError as error:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Memory not found") from error


def _decrypt_memory(memory: dict) -> dict:
    memory["summary"] = decrypt_text(memory.get("summary") or "")
    memory["content"] = decrypt_text(memory.get("content") or "")
    memory["topic"] = decrypt_text(memory.get("topic") or "")
    memory["keywords"] = [decrypt_text(k) for k in (memory.get("keywords") or [])]
    memory["timezone"] = memory.get("timezone") or "Asia/Taipei"
    return memory


@router.get("")
def get_memories(current_user=Depends(get_current_user),
                 limit: int = Query(default=30, ge=1, le=100),
                 cursor: str | None = Query(default=None)):
    try:
        params = decode_cursor(cursor) or {}
        rows = supabase.rpc("get_memory_page", {
            "p_user_id": str(current_user.id),
            "p_limit": limit + 1,
            "p_cursor_date": params.get("date"),
            "p_cursor_time": params.get("time"),
            "p_cursor_id": params.get("id"),
        }).execute().data or []
        has_more = len(rows) > limit
        page = [_decrypt_memory(row) for row in rows[:limit]]
        return {"memories": page, "next_cursor": encode_cursor(page[-1]) if has_more and page else None,
                "has_more": has_more}
    except Exception as error:  # noqa: BLE001
        raise_internal_error("無法載入記憶資料", error)


@router.get("/{memory_id}")
def get_memory(memory_id: str, current_user=Depends(get_current_user)):
    """Full original text of one memory (opened from a chat citation)."""
    memory_id = _require_uuid(memory_id)
    try:
        rows = supabase.table("memories").select(
            "id, diary_date, diary_time, timezone, topic, summary, content, keywords, "
            "emotion_score, importance_weight"
        ).eq("id", memory_id).eq("user_id", str(current_user.id)).limit(1).execute().data or []
    except Exception as error:  # noqa: BLE001
        raise_internal_error("無法載入記憶", error)
    if not rows:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Memory not found")
    return {"success": True, "memory": _decrypt_memory(rows[0])}


@router.post("")
def create_memory(memory: MemoryCreate, background_tasks: BackgroundTasks,
                  current_user=Depends(get_current_user)):
    user_id = str(current_user.id)
    try:
        content = memory.original_text or memory.content or ""
        keywords = clean_keywords(memory.keywords)
        embedding = embed_document(build_document_embedding_text(
            memory.diary_date, memory.topic, memory.summary, keywords, content or memory.summary))
        row = encrypted_memory_row(
            user_id, diary_date=memory.diary_date, diary_time=memory.diary_time,
            timezone=memory.timezone, topic=memory.topic, summary=memory.summary,
            content=content, keywords=keywords, emotion_score=memory.emotion_score,
            importance_weight=memory.importance_weight or 3, embedding=embedding,
            with_hash=False,  # manual entries may legitimately repeat text
        )
        response = supabase.table("memories").insert(row).execute()
        created = (response.data or [{}])[0]
        queued = False
        if created.get("id"):
            queued = after_memory_change(
                supabase, user_id, str(created["id"]), "upsert", background_tasks,
                keywords=keywords, date_str=memory.diary_date,
                emotion_score=memory.emotion_score, importance_weight=memory.importance_weight or 3,
            )
        return {"success": True, "data": [{"id": created.get("id")}], "graph_sync_queued": queued}
    except Exception as error:  # noqa: BLE001
        raise_internal_error("無法建立記憶", error)


@router.put("/{memory_id}")
def update_memory(memory_id: str, memory: MemoryUpdate, background_tasks: BackgroundTasks,
                  current_user=Depends(get_current_user)):
    memory_id = _require_uuid(memory_id)
    user_id = str(current_user.id)
    try:
        existing = supabase.table("memories").select(
            "diary_date, topic, summary, keywords, content, emotion_score, importance_weight"
        ).eq("id", memory_id).eq("user_id", user_id).limit(1).execute().data or []
        if not existing:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Memory not found")
        old = _decrypt_memory(existing[0])

        changes = {k: v for k, v in memory.model_dump().items() if v is not None}
        if not changes:
            return {"success": True}
        if changes.get("original_text"):
            changes["content"] = changes["original_text"]
        changes.pop("original_text", None)
        if "keywords" in changes:
            changes["keywords"] = clean_keywords(changes["keywords"])

        merged = {**old, **changes}
        if any(k in changes for k in ("summary", "topic", "keywords", "content", "diary_date")):
            changes["embedding"] = embed_document(build_document_embedding_text(
                merged["diary_date"], merged["topic"], merged["summary"],
                merged["keywords"], merged["content"]))

        for field in ("summary", "content", "topic"):
            if field in changes:
                changes[field] = encrypt_text(changes[field])
        if "content" in changes:
            changes["content_hash"] = None
        if "keywords" in changes:
            changes["keywords"] = [encrypt_text(k) for k in changes["keywords"]]

        def save(payload: dict):
            return supabase.table("memories").update(payload) \
                .eq("id", memory_id).eq("user_id", user_id).execute()

        try:
            save(changes)
        except Exception as error:  # noqa: BLE001
            if not is_missing_column_error(error, "content_hash"):
                raise
            changes.pop("content_hash", None)
            save(changes)

        queued = after_memory_change(
            supabase, user_id, memory_id, "upsert", background_tasks,
            keywords=merged["keywords"], date_str=merged["diary_date"],
            emotion_score=merged.get("emotion_score"), importance_weight=merged.get("importance_weight"),
        )
        return {"success": True, "graph_sync_queued": queued}
    except Exception as error:  # noqa: BLE001
        raise_internal_error("無法更新記憶", error)


@router.delete("/{memory_id}")
def delete_memory(memory_id: str, background_tasks: BackgroundTasks, current_user=Depends(get_current_user)):
    memory_id = _require_uuid(memory_id)
    user_id = str(current_user.id)
    try:
        response = supabase.table("memories").delete().eq("id", memory_id).eq("user_id", user_id).execute()
        if not response.data:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Memory not found")
        queued = after_memory_change(supabase, user_id, memory_id, "delete", background_tasks)
        return {"success": True, "graph_sync_queued": queued}
    except Exception as error:  # noqa: BLE001
        raise_internal_error("無法刪除記憶", error)
