"""Grounded chat over the user's memories (NotebookLM-style)."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, status

from app_core import get_current_user, raise_internal_error, supabase
from schemas import CHAT_FEEDBACK_TYPES, ChatFeedbackRequest, ChatRequest, ChatScope
from security import decrypt_text
from services import graph_service, memory_index
from services import notebook_chat as nb
from services.date_query import detect_date_range
from services.life_context import get_life_context
from services.llm import embed_query, generate
from services.settings import now_local

logger = logging.getLogger("memoryai")
router = APIRouter(tags=["chat"])

MODE_INSTRUCTIONS = {
    "companion": "陪我吐槽：先自然接住情緒與荒謬點，像懂脈絡的好友聊天；除非使用者主動要求，不要展開長篇分析或給策略。",
    "analysis": "冷靜分析：先提出有來源支持的行為／互動模式，再分開說明合理推論與未知處；不要只重述使用者的話或退回泛用安慰。",
    "strategy": "幫我想下一步：先用簡短證據說明判斷前提，再給 2～3 個可選且尊重使用者既有邊界的行動方案。",
    "memory": "查記憶：依時間順序整理日期、人物與事件；只陳述來源支持的內容，不做人格分析、讀心或建議。",
}


def _load_entities(user_id: str) -> list[dict]:
    rows = supabase.table("entities").select("name, aliases, relationship, description") \
        .eq("user_id", user_id).execute().data or []
    for row in rows:
        row["relationship"] = decrypt_text(row.get("relationship") or "")
        row["description"] = decrypt_text(row.get("description") or "")
    return rows


def _load_entities_safe(user_id: str) -> list[dict]:
    try:
        return _load_entities(user_id)
    except Exception:  # noqa: BLE001 - aliases column is optional (migration_aliases.sql)
        rows = supabase.table("entities").select("name, relationship, description") \
            .eq("user_id", user_id).execute().data or []
        for row in rows:
            row["relationship"] = decrypt_text(row.get("relationship") or "")
            row["description"] = decrypt_text(row.get("description") or "")
        return rows


def _fetch_details(user_id: str, memory_ids: list[str]) -> dict[str, dict]:
    if not memory_ids:
        return {}
    rows = supabase.table("memories").select(
        "id, diary_date, diary_time, topic, summary, content, keywords, emotion_score, importance_weight"
    ).eq("user_id", user_id).in_("id", memory_ids).execute().data or []
    result = {}
    for row in rows:
        result[str(row["id"])] = {
            "id": str(row["id"]),
            "diary_date": row.get("diary_date"),
            "diary_time": row.get("diary_time"),
            "topic": decrypt_text(row.get("topic") or ""),
            "summary": decrypt_text(row.get("summary") or ""),
            "content": decrypt_text(row.get("content") or ""),
            "keywords": [decrypt_text(k) for k in (row.get("keywords") or [])],
            "emotion_score": row.get("emotion_score"),
            "importance_weight": row.get("importance_weight"),
        }
    return result


def _entity_context(user_id: str, focus: list[dict]) -> str:
    if not focus:
        return ""
    lines = ["【人物背景（輔助脈絡，不是事件證據，不可引用為來源）】"]
    for entity in focus:
        name = entity.get("name", "未命名人物")
        lines.append(f"- {name}｜關係：{nb.compact(entity.get('relationship', ''), 100) or '未編譯'}")
        if entity.get("description"):
            lines.append(f"  人物檔案：{nb.compact(entity['description'], 280)}")
        try:
            co, _ = graph_service.co_mentioned(supabase, user_id, name, limit=3)
            names = [item["name"] for item in co if item.get("name")]
            if names:
                lines.append(f"  常一起出現：{', '.join(names)}")
        except Exception:  # noqa: BLE001
            logger.info("co_mention_lookup_failed")
    return "\n".join(lines)


def _feedback_context(user_id: str) -> str:
    try:
        rows = supabase.table("chat_response_feedback").select("feedback_type") \
            .eq("user_id", user_id).order("created_at", desc=True).limit(40).execute().data or []
    except Exception:  # noqa: BLE001 - optional migration
        return ""
    counts: dict[str, int] = {}
    for row in rows:
        if row.get("feedback_type") in CHAT_FEEDBACK_TYPES:
            counts[row["feedback_type"]] = counts.get(row["feedback_type"], 0) + 1
    notes = []
    if counts.get("too_neutral"):
        notes.append("使用者不喜歡為了中立而替他人合理化；先回應使用者明確描述的情境與邊界。")
    if counts.get("too_speculative"):
        notes.append("使用者不喜歡腦補；推論要保留條件，並和已知事實分開。")
    if counts.get("wrong_memory"):
        notes.append("使用者很在意記憶正確性；只引用真正支持說法的 [S#]，不確定就明講。")
    if counts.get("liked"):
        notes.append("使用者喜歡有具體脈絡、自然直接且不說教的回覆。")
    return "【使用者過往回饋偏好】\n- " + "\n- ".join(notes) if notes else ""


def _scope_label(people: list[str], date_from: str | None, date_to: str | None, date_label: str | None) -> str | None:
    parts = []
    if people:
        parts.append("人物：" + "、".join(people))
    if date_from or date_to:
        span = date_label or f"{date_from or '最早'} ～ {date_to or '今天'}"
        parts.append(f"期間：{span}")
    return "；".join(parts) or None


@router.post("/api/chat")
def chat(request: ChatRequest, current_user=Depends(get_current_user)):
    message = request.message.strip()
    if not message:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="message cannot be empty")
    user_id = str(current_user.id)
    try:
        local_now = now_local(request.timezone)
        entities = _load_entities_safe(user_id)
        all_names = {e["name"] for e in entities if e.get("name")}
        focus, carried = nb.resolve_focus_entities(message, request.history, entities)
        focus_names = [e["name"] for e in focus]

        # ── 1. Scope (explicit from the UI, or inferred from the question) ──
        scope = request.scope or ChatScope()
        date_from, date_to, date_label = scope.date_from, scope.date_to, None
        if not (date_from or date_to):
            detected = detect_date_range(message, local_now.date())
            if not detected and nb.looks_like_followup(message):
                for previous in reversed(nb.recent_user_messages(request.history, 1)):
                    detected = detect_date_range(previous, local_now.date())
            if detected:
                date_from, date_to, date_label = detected.start, detected.end, detected.label
        scope_people = list(scope.people)
        if not scope_people and focus_names and nb.wants_timeline(message, request.response_mode):
            scope_people = focus_names
        scoped = bool(scope_people or date_from or date_to)

        timeline_rows = None
        in_scope_ids: set[str] | None = None
        if scoped:
            index = memory_index.get_memory_index(supabase, user_id)
            timeline_rows = memory_index.filter_by_scope(index, scope_people, date_from, date_to)
            in_scope_ids = {row["id"] for row in timeline_rows}

        # ── 2. Graph candidates: events of the people being discussed ──
        graph_candidates: dict[str, dict] = {}
        graph_source = None
        for name in dict.fromkeys(scope_people + focus_names):
            try:
                connections, graph_source = graph_service.person_connections(supabase, user_id, name, limit=30)
            except Exception:  # noqa: BLE001
                logger.warning("graph_retrieval_failed")
                continue
            for rank, connection in enumerate(connections):
                memory_id = str(connection.get("memory_id") or "")
                if not memory_id or (in_scope_ids is not None and memory_id not in in_scope_ids):
                    continue
                current = graph_candidates.get(memory_id)
                if not current or rank < current["rank"]:
                    graph_candidates[memory_id] = {"rank": rank, "importance": connection.get("importance_weight")}

        # ── 3. Vector candidates: semantic matches for a standalone version of the question ──
        vector_results: list[dict] = []
        search_query = nb.build_search_query(message, request.history)
        try:
            vector_results = supabase.rpc("search_memories", {
                "query_embedding": embed_query(search_query),
                "match_threshold": 0.4,
                "match_count": 40 if scoped else 15,
                "p_user_id": user_id,
                "time_weight_factor": 0.2,
            }).execute().data or []
            if in_scope_ids is not None:
                vector_results = [r for r in vector_results if str(r.get("id")) in in_scope_ids]
        except Exception:  # noqa: BLE001
            logger.warning("vector_retrieval_failed")

        # ── 4. Merge, drop other people's look-alike events, build evidence ──
        ranked = nb.rank_candidates(vector_results, graph_candidates, limit=nb.SOURCE_DETAIL_LIMIT + 8)
        details = _fetch_details(user_id, ranked)
        if not scope.people:
            ranked = nb.filter_cross_person_contamination(
                ranked, {mid: d["keywords"] for mid, d in details.items()},
                graph_candidates, set(focus_names), all_names,
            )
        detail_ids = ranked[:nb.SOURCE_DETAIL_LIMIT]
        pack = nb.build_evidence(detail_ids, details, timeline_rows)
        scope_text = _scope_label(scope_people, date_from, date_to, date_label)

        system_prompt = nb.build_system_prompt(
            mode_instruction=MODE_INSTRUCTIONS[request.response_mode],
            now_text=local_now.strftime("%Y-%m-%d %H:%M") + f"（星期{'一二三四五六日'[local_now.weekday()]}）",
            evidence_text=nb.render_evidence(pack, scope_text),
            entity_context=_entity_context(user_id, focus),
            life_context=nb.compact(get_life_context(supabase, user_id), 650),
            feedback_context=_feedback_context(user_id),
        )

        history = []
        for item in request.history[-15:]:
            role = item.get("role")
            if role not in ("user", "ai", "assistant") or not item.get("content"):
                continue
            history.append({"role": "user" if role == "user" else "assistant", "content": item["content"]})

        reply = generate(
            [{"role": "system", "content": system_prompt}, *history, {"role": "user", "content": message}],
            max_tokens=3000, temperature=0.3,
        )
        processed = nb.postprocess_reply(reply, set(pack.by_citation()))
        by_citation = pack.by_citation()
        cited_sources = [by_citation[c].public() for c in processed.cited]

        modes = []
        if graph_candidates:
            modes.append(f"graph:{graph_source or 'unknown'}")
        if vector_results:
            modes.append("vector")
        if timeline_rows is not None:
            modes.append("timeline")

        return {
            "reply": processed.text,
            "sources": cited_sources,
            "suggested_questions": processed.followups,
            "response_mode": request.response_mode,
            "retrieval": {
                "mode": "+".join(modes) or "none",
                "source_count": len(cited_sources),
                "available_source_count": len(pack.sources),
                "mentioned_entities": focus_names,
                "entities_from_previous_turn": carried,
                "scope": {
                    "people": scope_people,
                    "date_from": date_from,
                    "date_to": date_to,
                    "label": scope_text,
                    "in_scope_count": pack.timeline_total if timeline_rows is not None else None,
                    "truncated": pack.timeline_truncated,
                },
                "removed_invalid_citations": len(processed.removed_citations),
            },
        }
    except Exception as error:  # noqa: BLE001
        raise_internal_error("聊天服務暫時無法使用", error)


@router.post("/api/chat/feedback")
def record_chat_feedback(feedback: ChatFeedbackRequest, current_user=Depends(get_current_user)):
    """Store only a coarse preference signal; never chat text."""
    try:
        supabase.table("chat_response_feedback").insert({
            "user_id": str(current_user.id),
            "feedback_type": feedback.feedback_type,
            "response_mode": feedback.response_mode,
        }).execute()
        return {"success": True}
    except Exception as error:  # noqa: BLE001
        raise_internal_error("無法記錄聊天回饋", error)
