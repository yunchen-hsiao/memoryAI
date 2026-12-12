"""One-click reports (NotebookLM-style briefing documents) with [S#] citations.

Two kinds:
- person: 「我和某人的關係報告」 — every event mentioning the person (optionally in a date range)
- period: 「某段時間的回顧」 — every event in a date range

The full in-scope timeline is given to the model, important / emotional turning points
get their original text, and citations are validated before the report is saved
(encrypted) so it can be reopened later.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass

from security import decrypt_text, encrypt_text
from services import memory_index
from services import notebook_chat as nb
from services.llm import generate

logger = logging.getLogger(__name__)

REPORT_TIMELINE_MAX = 150
REPORT_DETAIL_EVENTS = 18
REPORT_DETAIL_BUDGET = 16_000


class ReportError(ValueError):
    """User-facing problem (bad parameters, nothing in scope, missing migration)."""


@dataclass
class ReportRequest:
    kind: str
    person: str | None = None
    date_from: str | None = None
    date_to: str | None = None


def report_title(request: ReportRequest) -> str:
    span = ""
    if request.date_from or request.date_to:
        span = f"（{request.date_from or '最早'} ～ {request.date_to or '今天'}）"
    if request.kind == "person":
        return f"我和{request.person}的關係報告{span}"
    return f"回顧{span or '（全部）'}"


def scope_events(index: list[dict], request: ReportRequest) -> list[dict]:
    people = [request.person] if request.kind == "person" and request.person else None
    return memory_index.filter_by_scope(index, people, request.date_from, request.date_to)


def pick_detail_ids(events: list[dict], limit: int = REPORT_DETAIL_EVENTS) -> list[str]:
    """Events that deserve full original text: important ones and emotional turning points."""
    ordered = sorted(events, key=lambda m: (m.get("diary_date") or "", m["id"]))
    swings: dict[str, float] = {}
    previous = None
    for memory in ordered:
        score = memory.get("emotion_score")
        if score is not None and previous is not None:
            swings[memory["id"]] = abs(score - previous)
        if score is not None:
            previous = score
    ranked = sorted(
        ordered,
        key=lambda m: -((m.get("importance_weight") or 3) * 10 + swings.get(m["id"], 0)),
    )
    return [m["id"] for m in ranked[:limit]]


def monthly_stats(events: list[dict]) -> str:
    months: dict[str, list[int]] = {}
    for memory in events:
        month = (memory.get("diary_date") or "")[:7]
        if month:
            months.setdefault(month, [])
            if memory.get("emotion_score") is not None:
                months[month].append(memory["emotion_score"])
    lines = [
        f"- {month}：{len(scores) if scores else 0} 則有情緒分數，平均 "
        f"{round(sum(scores) / len(scores), 1) if scores else '—'}"
        for month, scores in sorted(months.items())
    ]
    scores = [m["emotion_score"] for m in events if m.get("emotion_score") is not None]
    overall = round(sum(scores) / len(scores), 1) if scores else "—"
    return f"共 {len(events)} 則事件，平均情緒 {overall}（0-100）。\n每月情緒：\n" + "\n".join(lines)


_PERSON_SECTIONS = """## 一句話總結
## 關係時間線
（依時期分段，例如「認識初期」「變熟」「最近」，每段說明發生了什麼）
## 轉折點
（情緒或關係明顯改變的事件，說明前後差異）
## 互動模式
（反覆出現的相處方式；先寫來源記錄的事實，再寫你的推論並標明「可能」）
## 我的感受變化
（根據情緒分數與內容）
## 記憶裡還沒有答案的事"""

_PERIOD_SECTIONS = """## 這段時間的重點
## 重要事件時間線
## 主要人物
（每位重要人物在這段時間的角色與互動）
## 情緒變化
## 值得記住的小事
## 記憶裡還沒有答案的事"""


def build_report_prompt(request: ReportRequest, evidence_text: str, stats: str, life_context: str) -> str:
    if request.kind == "person":
        task = f"請寫一份「我和{request.person}的關係報告」，只談{request.person}與我之間的事。"
        sections = _PERSON_SECTIONS
    else:
        task = "請寫一份這段期間的回顧報告。"
        sections = _PERIOD_SECTIONS
    return f"""你是使用者的 MemoryAI，要根據使用者自己的日記記憶寫報告。{task}

{nb.GROUNDING_RULES}

【報告格式】
- 用 Markdown，依序使用以下標題，每個標題下 1～4 段或條列：
{sections}
- 第一人稱「我」指使用者，用「你」稱呼使用者也可以，但全文一致。
- 每一句提到具體事件的句子都要加 [S#]。不要編造來源沒有的細節。
- 語氣溫和、具體、不說教；繁體中文；全文約 600～1200 字。

【統計（由系統計算，可直接引用數字，不需要標註來源）】
{stats}

【長期脈絡（可能過時，只作背景，不可引用為來源）】
{life_context}

{evidence_text}
"""


def generate_report(supabase, user_id: str, request: ReportRequest, life_context: str) -> dict:
    if request.kind not in ("person", "period"):
        raise ReportError("不支援的報告類型")
    if request.kind == "person" and not request.person:
        raise ReportError("請選擇人物")
    if request.kind == "period" and not (request.date_from or request.date_to):
        raise ReportError("請選擇期間")

    index = memory_index.get_memory_index(supabase, user_id)
    events = scope_events(index, request)
    if not events:
        raise ReportError("這個範圍內沒有任何記憶")

    detail_ids = pick_detail_ids(events)
    rows = supabase.table("memories").select("id, content").eq("user_id", user_id) \
        .in_("id", detail_ids).execute().data or []
    content_by_id = {str(r["id"]): decrypt_text(r.get("content") or "") for r in rows}
    details = {
        m["id"]: {**m, "content": content_by_id.get(m["id"], "")}
        for m in events if m["id"] in content_by_id
    }
    pack = nb.build_evidence(detail_ids, details, events,
                             max_timeline=REPORT_TIMELINE_MAX, detail_budget=REPORT_DETAIL_BUDGET)
    title = report_title(request)
    prompt = build_report_prompt(request, nb.render_evidence(pack, title), monthly_stats(events),
                                 nb.compact(life_context, 650))
    raw = generate([{"role": "user", "content": prompt}], max_tokens=3500, temperature=0.3)
    processed = nb.postprocess_reply(raw, set(pack.by_citation()))
    sources = [pack.by_citation()[c].public() for c in processed.cited]
    return {
        "kind": request.kind,
        "title": title,
        "content": processed.text,
        "sources": sources,
        "event_count": len(events),
        "truncated": pack.timeline_truncated,
        "params": {"person": request.person, "date_from": request.date_from, "date_to": request.date_to},
    }


# ── storage (encrypted) ─────────────────────────────────────────────────────

def save_report(supabase, user_id: str, report: dict) -> str | None:
    try:
        rows = supabase.table("memory_reports").insert({
            "user_id": user_id,
            "kind": report["kind"],
            "title": encrypt_text(report["title"]),
            "content": encrypt_text(report["content"]),
            "sources": encrypt_text(json.dumps(report["sources"], ensure_ascii=False)),
            "params": {k: v for k, v in report["params"].items() if v},
        }).execute().data or []
        return str(rows[0]["id"]) if rows else None
    except Exception:  # noqa: BLE001 - table added by migration 20261212_people_and_reports
        logger.warning("report_save_failed")
        return None


def list_reports(supabase, user_id: str) -> list[dict]:
    rows = supabase.table("memory_reports").select("id, kind, title, params, created_at") \
        .eq("user_id", user_id).order("created_at", desc=True).limit(100).execute().data or []
    return [{**row, "title": decrypt_text(row["title"])} for row in rows]


def get_report(supabase, user_id: str, report_id: str) -> dict | None:
    rows = supabase.table("memory_reports").select("*").eq("user_id", user_id) \
        .eq("id", report_id).limit(1).execute().data or []
    if not rows:
        return None
    row = rows[0]
    return {
        "id": str(row["id"]),
        "kind": row["kind"],
        "title": decrypt_text(row["title"]),
        "content": decrypt_text(row["content"]),
        "sources": json.loads(decrypt_text(row["sources"]) or "[]"),
        "params": row.get("params") or {},
        "created_at": row.get("created_at"),
    }
