"""Person graph pages and graph/entity maintenance jobs.

Every read works with or without Neo4j (see services.graph_service); responses include
``graph_source`` so the UI can say where the data came from.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, status

from app_core import get_current_user, raise_internal_error, supabase
from security import decrypt_text
from services import graph_service, memory_index
from services.background_jobs import JobConflict, JobStoreUnavailable, enqueue_background_job
from services.person_analytics_service import build_monthly_series, detect_key_moments, summarize_person_state

logger = logging.getLogger("memoryai")
router = APIRouter(tags=["graph"])


@router.get("/api/graph/status")
def graph_status(current_user=Depends(get_current_user)):
    info = graph_service.status()
    if info.get("neo4j") == "configured":
        try:
            import graph_db

            info["neo4j"] = "connected" if graph_db.ping() else "unreachable"
            if info["neo4j"] == "connected":
                graph_service.reset_cooldown()
        except Exception:  # noqa: BLE001
            info["neo4j"] = "unreachable"
    info["fallback"] = "supabase"
    return {"success": True, **info}


@router.get("/api/entities")
def list_entities(current_user=Depends(get_current_user)):
    """Names of core people (used by the chat scope picker)."""
    rows = supabase.table("entities").select("name, relationship") \
        .eq("user_id", str(current_user.id)).execute().data or []
    return {"success": True, "entities": [
        {"name": r["name"], "relationship": decrypt_text(r.get("relationship") or "")}
        for r in rows if r.get("name")
    ]}


@router.get("/api/graph")
def get_graph_data(current_user=Depends(get_current_user)):
    try:
        data, source = graph_service.full_keyword_graph(supabase, str(current_user.id))
        return {"success": True, "graph_source": source, **data}
    except Exception as error:  # noqa: BLE001
        raise_internal_error("無法載入記憶關係圖", error)


@router.get("/api/graph/persons")
def get_persons_graph(current_user=Depends(get_current_user)):
    user_id = str(current_user.id)
    try:
        entities = supabase.table("entities").select("name, description, relationship") \
            .eq("user_id", user_id).execute().data or []
        if not entities:
            return {"success": True, "nodes": [], "links": [],
                    "message": "尚未編譯核心人物檔案，請先執行「編譯核心人物檔案」。"}
        names = [e["name"] for e in entities if e.get("name")]
        graph, source = graph_service.person_relationship_graph(supabase, user_id, names)
        profiles = {
            e["name"]: (decrypt_text(e.get("description") or ""), decrypt_text(e.get("relationship") or ""))
            for e in entities if e.get("name")
        }
        for node in graph["nodes"]:
            node["description"], node["relationship"] = profiles.get(node["id"], ("", ""))
        return {"success": True, "graph_source": source, **graph}
    except Exception as error:  # noqa: BLE001
        raise_internal_error("無法載入人物關係圖", error)


def _profile_updated_at(user_id: str, name: str):
    for column in ("updated_at", "created_at"):
        try:
            rows = supabase.table("entities").select(column).eq("user_id", user_id) \
                .eq("name", name).limit(1).execute().data
            return rows[0].get(column) if rows else None
        except Exception:  # noqa: BLE001 - column may not exist on old databases
            continue
    return None


def person_analytics_bundle(user_id: str, person_name: str) -> dict:
    connections, source = graph_service.person_connections(supabase, user_id, person_name, limit=None)
    wanted = {str(c["memory_id"]) for c in connections if c.get("memory_id")}
    index = {m["id"]: m for m in memory_index.get_memory_index(supabase, user_id)}
    events = [
        {
            "date": index[mid].get("diary_date"),
            "topic": index[mid].get("topic"),
            "summary": index[mid].get("summary"),
            "emotion_score": index[mid].get("emotion_score"),
            "importance_weight": index[mid].get("importance_weight"),
            "memory_id": mid,
        }
        for mid in wanted if mid in index
    ]
    events.sort(key=lambda e: (e.get("date") or "", e["memory_id"]))
    co_mentions, _ = graph_service.co_mentioned(supabase, user_id, person_name)
    scores = [e["emotion_score"] for e in events if e.get("emotion_score") is not None]
    weights = [e["importance_weight"] for e in events if e.get("importance_weight") is not None]
    return {
        "events": events,
        "co_mentioned": co_mentions,
        "monthly_series": build_monthly_series(events),
        "key_moments": detect_key_moments(events),
        "status": summarize_person_state(events, _profile_updated_at(user_id, person_name)),
        "event_count": len(events),
        "avg_score": round(sum(scores) / len(scores), 1) if scores else None,
        "avg_importance": round(sum(weights) / len(weights), 1) if weights else None,
        "graph_source": source,
    }


@router.get("/api/graph/person/{person_name}")
def get_person_graph(person_name: str, current_user=Depends(get_current_user)):
    try:
        return {"success": True, **person_analytics_bundle(str(current_user.id), person_name)}
    except Exception as error:  # noqa: BLE001
        raise_internal_error("無法載入人物分析", error)


@router.get("/api/graph/compare")
def compare_persons(person_a: str, person_b: str, current_user=Depends(get_current_user)):
    if not person_a or not person_b:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="請提供兩位人物的名稱（person_a、person_b）。")
    user_id = str(current_user.id)
    try:
        return {"success": True, "persons": [
            {"name": person_a, **person_analytics_bundle(user_id, person_a)},
            {"name": person_b, **person_analytics_bundle(user_id, person_b)},
        ]}
    except Exception as error:  # noqa: BLE001
        raise_internal_error("無法比較人物資料", error)


def _enqueue(user_id: str, job_type: str, ok_message: str, busy_message: str) -> dict:
    try:
        job_id = enqueue_background_job(supabase, user_id, job_type, {})
        return {"success": True, "job_id": job_id, "message": ok_message}
    except JobConflict as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=busy_message) from error
    except JobStoreUnavailable as error:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail="背景任務服務目前不可用，請先完成 Phase 4 migration。") from error


@router.post("/api/graph/build")
def trigger_build_graph(current_user=Depends(get_current_user)):
    if not graph_service.neo4j_configured():
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail="尚未設定 Neo4j；人物關係圖目前直接使用 Supabase 資料，不需要同步。")
    return _enqueue(str(current_user.id), "graph",
                    "已建立 Neo4j 同步任務（需要有 worker 在執行）。",
                    "Neo4j 圖資料庫同步已在進行中，請等待完成後再試一次。")


@router.post("/api/entities/build")
def trigger_build_entities(current_user=Depends(get_current_user)):
    return _enqueue(str(current_user.id), "entities",
                    "已建立核心人物檔案編譯任務（需要有 worker 在執行）。",
                    "核心人物檔案編譯已在進行中，請等待完成後再試一次。")
