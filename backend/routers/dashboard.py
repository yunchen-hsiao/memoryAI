"""Dashboard, heatmap, person overview and monthly summary.

All full-history reads go through services.memory_index, which pages past PostgREST's
1000-row limit (earlier versions silently analysed only the first 1000 memories).
"""

from __future__ import annotations

import calendar
import logging

from fastapi import APIRouter, Depends, HTTPException, status

from app_core import get_current_user, raise_internal_error, supabase
from security import decrypt_text, encrypt_text
from services import memory_index
from services.llm import generate
from services.person_analytics_service import compute_trend_direction, trend_label
from services.settings import GENERIC_KEYWORDS, self_reference_names, utc_now_iso

logger = logging.getLogger("memoryai")
router = APIRouter(tags=["dashboard"])

NO_ENTITIES_MESSAGE = "尚未編譯核心人物檔案，請先執行「編譯核心人物檔案」。"


def _person_names(user_id: str) -> list[str]:
    rows = supabase.table("entities").select("name").eq("user_id", user_id).execute().data or []
    return [row["name"] for row in rows if row.get("name")]


def _ignored_keywords() -> frozenset[str]:
    return self_reference_names() | GENERIC_KEYWORDS


@router.get("/api/dashboard/stats")
def get_dashboard_stats(current_user=Depends(get_current_user)):
    user_id = str(current_user.id)
    try:
        memories = memory_index.get_memory_index(supabase, user_id)
        if not memories:
            return {
                "emotion_trends": [], "keyword_distribution": [],
                "summary_stats": {"total_days": 0, "avg_score": 0, "top_keyword": "無"},
                "entity_analysis": [],
            }

        by_date: dict[str, list[dict]] = {}
        for memory in memories:
            if memory.get("diary_date"):
                by_date.setdefault(memory["diary_date"], []).append(memory)

        emotion_trends = []
        daily_averages = []
        for date in sorted(by_date):
            day = by_date[date]
            scores = [m["emotion_score"] for m in day if m.get("emotion_score") is not None]
            if not scores:
                continue
            topics = [m["topic"] for m in day if m.get("topic")]
            average = sum(scores) / len(scores)
            daily_averages.append(average)
            emotion_trends.append({
                "date": date,
                "score": round(average, 1),
                "main_topic": max(set(topics), key=topics.count) if topics else "",
            })

        ignored = _ignored_keywords()
        keyword_counts: dict[str, int] = {}
        for memory in memories:
            for keyword in set(memory.get("keywords") or []):
                if keyword and len(keyword) <= 10 and keyword not in ignored:
                    keyword_counts[keyword] = keyword_counts.get(keyword, 0) + 1
        keyword_distribution = [
            {"name": k, "value": v}
            for k, v in sorted(keyword_counts.items(), key=lambda item: (-item[1], item[0]))[:10]
        ]

        newest_first = list(reversed(memories))
        entity_analysis = []
        for name in _person_names(user_id):
            events = [m for m in newest_first if memory_index.mentions(m, name)]
            if not events:
                continue
            scores = [m["emotion_score"] for m in events if m.get("emotion_score") is not None]
            co_counts: dict[str, int] = {}
            for memory in events:
                for other in set(memory.get("keywords") or []):
                    if other != name and len(other) <= 10 and other not in ignored:
                        co_counts[other] = co_counts.get(other, 0) + 1
            entity_analysis.append({
                "name": name,
                "mentions": len(events),
                "avg_score": round(sum(scores) / len(scores), 1) if scores else 0,
                "co_keywords": [k for k, _ in sorted(co_counts.items(), key=lambda i: (-i[1], i[0]))[:5]],
                "latest_events": [
                    {"date": e["diary_date"], "summary": e.get("summary") or "無摘要"} for e in events[:3]
                ],
            })
        entity_analysis.sort(key=lambda item: (-item["mentions"], item["name"]))

        return {
            "emotion_trends": emotion_trends,
            "keyword_distribution": keyword_distribution,
            "summary_stats": {
                "total_days": len(daily_averages),
                "avg_score": round(sum(daily_averages) / len(daily_averages), 1) if daily_averages else 0,
                "top_keyword": keyword_distribution[0]["name"] if keyword_distribution else "無",
            },
            "entity_analysis": entity_analysis,
        }
    except Exception as error:  # noqa: BLE001
        raise_internal_error("無法載入儀表板資料", error)


@router.get("/api/dashboard/graph")
def get_dashboard_graph(current_user=Depends(get_current_user)):
    """Legacy memory-galaxy graph (top keywords + their memories)."""
    try:
        memories = memory_index.get_memory_index(supabase, str(current_user.id))
        ignored = _ignored_keywords()
        counts: dict[str, int] = {}
        for memory in memories:
            for keyword in set(memory.get("keywords") or []):
                if keyword and len(keyword) <= 10 and keyword not in ignored:
                    counts[keyword] = counts.get(keyword, 0) + 1
        top = [k for k, _ in sorted(counts.items(), key=lambda i: (-i[1], i[0]))[:8]]
        nodes = [{"id": f"entity_{k}", "name": k, "group": "entity", "val": counts[k] * 2} for k in top]
        links = []
        for memory in memories:
            matched = [k for k in top if memory_index.mentions(memory, k)]
            if not matched:
                continue
            node_id = f"mem_{memory['id']}"
            nodes.append({
                "id": node_id, "name": f"{memory['diary_date']} {memory.get('topic', '')}",
                "group": "memory", "val": 3, "score": memory.get("emotion_score", 50),
                "summary": memory.get("summary", ""),
            })
            links.extend({"source": node_id, "target": f"entity_{k}", "value": 1} for k in matched)
        return {"nodes": nodes, "links": links}
    except Exception as error:  # noqa: BLE001
        raise_internal_error("無法載入記憶關係圖", error)


@router.get("/api/dashboard/relationship_heatmap")
def get_relationship_heatmap(current_user=Depends(get_current_user)):
    user_id = str(current_user.id)
    try:
        names = _person_names(user_id)
        if not names:
            return {"success": True, "months": [], "persons": [], "message": NO_ENTITIES_MESSAGE}
        memories = memory_index.get_memory_index(supabase, user_id)
        if not memories:
            return {"success": True, "months": [], "persons": []}

        months = sorted({(m.get("diary_date") or "")[:7] for m in memories if m.get("diary_date")})
        persons = []
        for name in names:
            related = [m for m in memories if memory_index.mentions(m, name)]
            if not related:
                continue
            by_month: dict[str, list[int]] = {}
            for memory in related:
                month = (memory.get("diary_date") or "")[:7]
                if month and memory.get("emotion_score") is not None:
                    by_month.setdefault(month, []).append(memory["emotion_score"])
            all_scores = [s for scores in by_month.values() for s in scores]
            persons.append({
                "name": name,
                "total_count": len(related),
                "avg_score": round(sum(all_scores) / len(all_scores), 1) if all_scores else None,
                "cells": [
                    {"month": month, "count": len(scores), "avg_score": round(sum(scores) / len(scores), 1)}
                    for month, scores in sorted(by_month.items())
                ],
            })
        persons.sort(key=lambda p: -p["total_count"])
        return {"success": True, "months": months, "persons": persons}
    except Exception as error:  # noqa: BLE001
        raise_internal_error("無法載入關係熱力圖", error)


@router.get("/api/dashboard/person_overview")
def get_person_overview(current_user=Depends(get_current_user)):
    user_id = str(current_user.id)
    try:
        names = _person_names(user_id)
        if not names:
            return {"success": True, "persons": [], "message": NO_ENTITIES_MESSAGE}
        memories = memory_index.get_memory_index(supabase, user_id)
        persons = []
        for name in names:
            related = [m for m in memories if memory_index.mentions(m, name)]  # oldest first
            if not related:
                continue
            chronological = [m.get("emotion_score") for m in related]
            scored = [s for s in chronological if s is not None]
            direction = compute_trend_direction(chronological)
            delta = None
            if len(scored) >= 2:
                mid = len(scored) // 2
                delta = round(sum(scored[mid:]) / len(scored[mid:]) - sum(scored[:mid]) / mid, 1)
            dates = [m["diary_date"] for m in related if m.get("diary_date")]
            persons.append({
                "name": name,
                "total_count": len(related),
                "avg_score": round(sum(scored) / len(scored), 1) if scored else None,
                "first_date": min(dates) if dates else None,
                "last_date": max(dates) if dates else None,
                "trend_direction": direction,
                "trend_label": trend_label(direction),
                "trend_delta": delta,
            })
        persons.sort(key=lambda p: -p["total_count"])
        return {"success": True, "persons": persons}
    except Exception as error:  # noqa: BLE001
        raise_internal_error("無法載入人物總覽", error)


@router.get("/api/memories/monthly_summary")
def monthly_summary(year: int, month: int, force_regenerate: bool = False,
                    current_user=Depends(get_current_user)):
    if year < 2000 or year > 2100 or month < 1 or month > 12:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="year/month is out of range")
    user_id = str(current_user.id)
    if not force_regenerate:
        try:
            cached = supabase.table("monthly_summary_cache").select("encrypted_summary, memory_count") \
                .eq("user_id", user_id).eq("summary_year", year).eq("summary_month", month) \
                .limit(1).execute().data
        except Exception as error:  # noqa: BLE001
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                                detail="月度摘要快取服務目前不可用，請先完成 Phase 4 migration。") from error
        if cached:
            return {"success": True, "summary": decrypt_text(cached[0]["encrypted_summary"]),
                    "memory_count": cached[0].get("memory_count", 0), "cached": True}
    try:
        last_day = calendar.monthrange(year, month)[1]
        index = memory_index.get_memory_index(supabase, user_id)
        rows = memory_index.filter_by_scope(index, None, f"{year:04d}-{month:02d}-01",
                                            f"{year:04d}-{month:02d}-{last_day:02d}")
        if not rows:
            return {"success": True, "summary": None, "message": "這個月份還沒有任何記憶。"}
        lines = "\n".join(f"[{m['diary_date']}] {m.get('topic')}: {m.get('summary')}" for m in rows)
        prompt = f"""以下是使用者在 {year}年{month}月的所有記憶片段：

{lines}

請用溫暖、帶點文學性的文字，以第一人稱「我」，把這個月的事情寫成一篇「本月故事小結」。
- 突顯重要的人物互動、情感線索、有趣的小事或亮點；有明顯的故事線就自然地串起來。
- 只寫片段裡有的事，不要補充沒發生的細節。
- 約 200-400 字，繁體中文，直接回傳內文，不要標題。"""
        summary_text = generate([{"role": "user", "content": prompt}], max_tokens=1500).strip()
        try:
            supabase.table("monthly_summary_cache").upsert({
                "user_id": user_id, "summary_year": year, "summary_month": month,
                "encrypted_summary": encrypt_text(summary_text), "memory_count": len(rows),
                "updated_at": utc_now_iso(),
            }).execute()
        except Exception:  # noqa: BLE001
            logger.exception("monthly_summary_cache_write_failed")
        return {"success": True, "summary": summary_text, "memory_count": len(rows), "cached": False}
    except Exception as error:  # noqa: BLE001
        raise_internal_error("無法產生月度摘要", error)
