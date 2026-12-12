"""Diary import, chat archiving (summarize → user review → save) and the life context."""

from __future__ import annotations

import logging

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status

from app_core import get_current_user, raise_internal_error, supabase
from schemas import ChatRequest, ContextApplyRequest, ImportSingleRequest
from security import decrypt_text
from services import life_context as life_context_service
from services.diary_import import ExtractionFailed, extract_events, import_diary_day
from services.memory_writes import after_memory_change
from services.settings import now_local

logger = logging.getLogger("memoryai")
router = APIRouter(tags=["import"])


@router.post("/api/import/single")
def import_single_day(request: ImportSingleRequest, background_tasks: BackgroundTasks,
                      current_user=Depends(get_current_user)):
    user_id = str(current_user.id)

    def sync_graph(memory_id: str, event) -> None:
        after_memory_change(
            supabase, user_id, memory_id, "upsert", background_tasks,
            keywords=event.keywords, date_str=request.date_str,
            emotion_score=event.emotion_score, importance_weight=event.importance_weight,
        )

    try:
        return import_diary_day(supabase, user_id, request.date_str, request.content, on_inserted=sync_graph)
    except ValueError as error:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="日記內容不能是空白") from error
    except ExtractionFailed as error:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY,
                            detail="AI 回傳的事件格式無法解析，請再試一次") from error
    except Exception as error:  # noqa: BLE001
        raise_internal_error("無法匯入日記", error)


@router.post("/api/chat/summarize")
def summarize_chat(request: ChatRequest, current_user=Depends(get_current_user)):
    """Draft events from a chat. Nothing is saved here — the user reviews first."""
    user_id = str(current_user.id)
    lines = []
    for message in request.history:
        if message.get("role") == "error":
            continue
        speaker = "我" if message.get("role") == "user" else "AI"
        lines.append(f"{speaker}: {message['content']}")
    if request.message:
        lines.append(f"我: {request.message}")
    chat_text = "\n".join(lines)
    if not chat_text.strip():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="沒有可以歸檔的對話")

    try:
        local_now = now_local(request.timezone)
        events, context_update = extract_events(
            supabase, user_id, "對話紀錄", chat_text, local_now.date().isoformat())
    except ExtractionFailed as error:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY,
                            detail="AI 回傳的事件格式無法解析，請再試一次") from error
    except Exception as error:  # noqa: BLE001
        raise_internal_error("無法摘要聊天內容", error)

    drafts = []
    for event in events:
        draft = event.as_dict()
        draft["diary_time"] = event.diary_time or local_now.strftime("%H:%M")
        draft["timezone"] = event.timezone or request.timezone or None
        drafts.append(draft)
    # context_update is NOT saved here; the frontend sends it to /api/context/apply
    # only after the user confirms the archive.
    return {"success": True, "events": drafts, "context_update": context_update}


@router.post("/api/context/apply")
def apply_context(request: ContextApplyRequest, current_user=Depends(get_current_user)):
    if not life_context_service.set_life_context(
            supabase, str(current_user.id), request.context_update, "chat_archive"):
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="無法更新前情提要")
    return {"success": True}


@router.get("/api/context")
def get_context(current_user=Depends(get_current_user)):
    return {"success": True,
            "life_context": life_context_service.get_life_context(supabase, str(current_user.id))}


@router.get("/api/context/history")
def get_context_history(current_user=Depends(get_current_user)):
    try:
        return {"success": True, "history": life_context_service.list_history(supabase, str(current_user.id))}
    except Exception as error:  # noqa: BLE001
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail="請先執行 20261212 migration 才能查看前情提要歷史") from error


@router.post("/api/context/restore/{history_id}")
def restore_context(history_id: str, current_user=Depends(get_current_user)):
    user_id = str(current_user.id)
    try:
        rows = supabase.table("user_context_history").select("life_context") \
            .eq("id", history_id).eq("user_id", user_id).limit(1).execute().data or []
    except Exception as error:  # noqa: BLE001
        raise_internal_error("無法讀取前情提要歷史", error)
    if not rows:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="找不到這個版本")
    life_context_service.set_life_context(supabase, user_id, decrypt_text(rows[0]["life_context"]), "restore")
    return {"success": True}
