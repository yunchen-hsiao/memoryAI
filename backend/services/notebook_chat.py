"""NotebookLM-style grounded chat helpers (pure functions, no I/O).

Principles borrowed from NotebookLM:
1. Answers come from the user's own sources; every claim about the past cites [S#].
2. The user can scope the "notebook" (people, date range). When a scope is active and
   small enough, *all* in-scope events are given to the model as a dated timeline
   instead of only the top semantic matches, so "what happened with X" is complete.
3. Follow-up questions keep their context ("那他後來呢?" still searches for the person
   and topic of the previous turn).
4. Citations are validated after generation: markers that point to no source are
   removed, and the UI only shows sources that were actually cited.
5. The model suggests a few follow-up questions grounded in the same sources.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from services.entity_resolver import resolve_mentioned_entities

SOURCE_DETAIL_LIMIT = 12          # events that get a full original-text excerpt
SOURCE_EXCERPT_CHARS = 900        # per detailed source
DETAIL_CHAR_BUDGET = 14_000       # all detailed excerpts together
TIMELINE_MAX_EVENTS = 80          # scoped mode: events listed as a dated timeline
TIMELINE_SUMMARY_CHARS = 140

FOLLOWUP_MARKER = "<<<追問>>>"

_FOLLOWUP_PREFIXES = ("那", "所以", "然後", "還有", "後來", "為什麼", "他", "她", "那他", "那她", "這樣", "結果")
_FOLLOWUP_PHRASES = ("後來", "那時", "當時", "這件事", "那件事", "還有呢", "怎麼會這樣", "再說一次", "繼續說")
_TIMELINE_HINTS = ("時間線", "時間軸", "經過", "變化", "歷程", "整理", "總結", "回顧", "所有",
                   "每次", "從頭", "發展", "演變", "來龍去脈", "怎麼走到")
_CITATION_GROUP_RE = re.compile(r"\[\s*(S\d+(?:\s*[,，、]\s*S\d+)+)\s*\]")
_CITATION_RE = re.compile(r"\[(S\d+)\]")


def compact(text: str, limit: int) -> str:
    normalized = " ".join((text or "").replace("\r", "\n").split())
    return normalized if len(normalized) <= limit else f"{normalized[:limit].rstrip()}…"


def recent_user_messages(history: list[dict], count: int = 2) -> list[str]:
    messages = [
        str(item.get("content") or "") for item in history
        if item.get("role") == "user" and item.get("content")
    ]
    return messages[-count:]


def looks_like_followup(message: str) -> bool:
    text = message.strip()
    return (len(text) <= 12 or text.startswith(_FOLLOWUP_PREFIXES)
            or any(phrase in text for phrase in _FOLLOWUP_PHRASES))


def build_search_query(message: str, history: list[dict]) -> str:
    """Standalone retrieval query: short / pronoun-heavy follow-ups borrow the last turn."""
    previous = recent_user_messages(history, 1)
    if previous and looks_like_followup(message):
        return f"{compact(previous[0], 400)}\n{message}"
    return message


def resolve_focus_entities(message: str, history: list[dict], entities: list[dict]) -> tuple[list[dict], bool]:
    """People in the message; for follow-ups without names, people from the last turns.

    Returns (entities, carried_over_from_history).
    """
    direct = resolve_mentioned_entities(message, entities)
    if direct:
        return direct, False
    if not looks_like_followup(message):
        return [], False
    for previous in reversed(recent_user_messages(history, 2)):
        carried = resolve_mentioned_entities(previous, entities)
        if carried:
            return carried, True
    return [], False


def wants_timeline(message: str, response_mode: str) -> bool:
    return response_mode == "memory" or any(hint in message for hint in _TIMELINE_HINTS)


def rank_candidates(vector_results: list[dict], graph_candidates: dict[str, dict],
                    limit: int = SOURCE_DETAIL_LIMIT) -> list[str]:
    """Merge semantic and graph evidence by source-local rank (robust to score scales)."""
    vector_rank = {str(item["id"]): i for i, item in enumerate(vector_results) if item.get("id")}
    candidate_ids = set(vector_rank) | set(graph_candidates)
    vector_count = max(len(vector_rank), 1)
    graph_count = max(len(graph_candidates), 1)

    scored: list[tuple[float, str]] = []
    for memory_id in candidate_ids:
        score = 0.0
        if memory_id in vector_rank:
            score += 0.75 * (1 - vector_rank[memory_id] / vector_count)
        if memory_id in graph_candidates:
            graph = graph_candidates[memory_id]
            score += 0.25 * (1 - graph["rank"] / graph_count)
            score += 0.10 * max(0.0, min(float(graph.get("importance") or 3), 5.0)) / 5
        scored.append((score, memory_id))
    return [memory_id for _, memory_id in sorted(scored, reverse=True)[:limit]]


def filter_cross_person_contamination(
    ranked_ids: list[str],
    keywords_by_id: dict[str, list[str]],
    graph_candidates: dict[str, dict],
    focus_names: set[str],
    all_names: set[str],
) -> list[str]:
    """Drop vector-only hits that are about *other* known people and not the focus person."""
    if not focus_names:
        return ranked_ids
    others = all_names - focus_names
    if not others:
        return ranked_ids
    kept = []
    for memory_id in ranked_ids:
        if memory_id in graph_candidates:
            kept.append(memory_id)
            continue
        names = set(keywords_by_id.get(memory_id) or [])
        if names & others and not names & focus_names:
            continue
        kept.append(memory_id)
    return kept


@dataclass
class Source:
    citation: str
    memory_id: str
    date: str | None
    diary_time: str | None
    topic: str
    summary: str
    excerpt: str
    detailed: bool
    emotion_score: int | None = None

    def public(self) -> dict:
        return {
            "citation": self.citation,
            "memory_id": self.memory_id,
            "date": self.date,
            "diary_time": self.diary_time,
            "topic": self.topic,
            "summary": compact(self.summary, 240),
            "excerpt": compact(self.excerpt or self.summary, 360),
        }


@dataclass
class EvidencePack:
    sources: list[Source] = field(default_factory=list)
    timeline_total: int = 0           # in-scope events available (scoped mode)
    timeline_truncated: bool = False

    def by_citation(self) -> dict[str, Source]:
        return {source.citation: source for source in self.sources}


def build_evidence(
    detail_ids: list[str],
    detail_memories: dict[str, dict],
    timeline_memories: list[dict] | None = None,
    max_timeline: int | None = None,
    detail_budget: int | None = None,
) -> EvidencePack:
    """
    detail_memories: id -> decrypted {diary_date, diary_time, topic, summary, content, emotion_score}
    timeline_memories: decrypted index rows (no content) for scoped mode, any order.

    Citations are numbered chronologically so the model reads a coherent story.
    """
    pack = EvidencePack()
    chosen: dict[str, dict] = {}
    detail_set: set[str] = set()
    used = 0
    budget = detail_budget or DETAIL_CHAR_BUDGET
    for memory_id in detail_ids:
        memory = detail_memories.get(memory_id)
        if not memory or used >= budget:
            continue
        text = memory.get("content") or memory.get("summary") or ""
        excerpt = compact(text, min(SOURCE_EXCERPT_CHARS, budget - used))
        if not excerpt:
            continue
        used += len(excerpt)
        chosen[memory_id] = {**memory, "_excerpt": excerpt}
        detail_set.add(memory_id)

    if timeline_memories:
        pack.timeline_total = len(timeline_memories)
        ordered = sorted(
            timeline_memories,
            key=lambda m: (-(m.get("importance_weight") or 3), m.get("diary_date") or ""),
        )
        room = max((max_timeline or TIMELINE_MAX_EVENTS) - len(chosen), 0)
        extra = [m for m in ordered if str(m["id"]) not in chosen][:room]
        pack.timeline_truncated = len(chosen) + len(extra) < len(timeline_memories)
        for memory in extra:
            chosen[str(memory["id"])] = memory

    ordered_ids = sorted(
        chosen,
        key=lambda mid: (chosen[mid].get("diary_date") or "", chosen[mid].get("diary_time") or "", mid),
    )
    for number, memory_id in enumerate(ordered_ids, start=1):
        memory = chosen[memory_id]
        detailed = memory_id in detail_set
        pack.sources.append(Source(
            citation=f"S{number}",
            memory_id=memory_id,
            date=memory.get("diary_date"),
            diary_time=memory.get("diary_time"),
            topic=memory.get("topic") or "未分類事件",
            summary=memory.get("summary") or "",
            excerpt=memory.get("_excerpt") or "",
            detailed=detailed,
            emotion_score=memory.get("emotion_score"),
        ))
    return pack


def render_evidence(pack: EvidencePack, scope_label: str | None) -> str:
    if not pack.sources:
        return "【來源】\n本次沒有找到符合條件的記憶。"
    lines = ["【來源】（依時間排序；只能根據這些來源回答過去發生的事）"]
    if scope_label:
        lines.append(f"本次範圍：{scope_label}；範圍內共有 {pack.timeline_total or len(pack.sources)} 則事件。")
    if pack.timeline_truncated:
        lines.append("注意：範圍內事件太多，以下只列出較重要的一部分；回答時請說明可能不完整。")
    for source in pack.sources:
        time_text = f" {source.diary_time}" if source.diary_time else ""
        header = f"[{source.citation}] {source.date or '日期不明'}{time_text}｜{source.topic}"
        if source.emotion_score is not None:
            header += f"｜情緒 {source.emotion_score}"
        lines.append(header)
        if source.detailed:
            lines.append(f"  摘要：{compact(source.summary, 240) or '（無）'}")
            lines.append(f"  原文：{source.excerpt}")
        else:
            lines.append(f"  摘要：{compact(source.summary, TIMELINE_SUMMARY_CHARS) or '（無）'}")
    return "\n".join(lines)


GROUNDING_RULES = """【回答規則 — 以來源為準（像 NotebookLM 一樣）】
1. 關於過去發生的事，只能使用【來源】裡的內容。每一句提到具體事件、對話、日期或行為的句子，句尾都要加上來源標記，例如「你們在咖啡廳聊到搬家 [S3]。」多個來源寫成 [S2][S5]。
2. 不可以引用不存在的編號，不可以把一個來源沒寫的細節加在它身上。
3. 來源沒有提到的事，直接說「我的記憶裡沒有這部分的紀錄」，不要用一般常識或想像補上。
4. 把三種內容分清楚：來源記錄的事實（要標註）、你的推論（用「可能」「或許」表示，不標註）、無法確定的部分。不要把別人的想法說成事實。
5. 每則來源的標題就是該事件的時間和主題；不要把 A 的事件放到 B 身上。
6. 「人物背景」與「長期脈絡」只幫助理解，不能當作事件證據；和來源衝突時以來源為準。
7. 問到時間線或「發生了什麼」時，依時間順序整理，並在每個重點標註來源。"""

FOLLOWUP_RULE = f"""【延伸問題】
回答完後，另起一行輸出 {FOLLOWUP_MARKER}，接著列出 3 個使用者可能想繼續問、而且能用這些來源回答的短問題，每行一個，不要編號。"""


def build_system_prompt(mode_instruction: str, now_text: str, evidence_text: str,
                        entity_context: str, life_context: str, feedback_context: str) -> str:
    return f"""你是使用者的 MemoryAI：一個記得使用者故事、能一起拆解情境的聰明好友與幕僚。
先判斷使用者現在是在分享、吐槽、求判讀，還是要下一步策略，再回應。

【本輪回應模式】
{mode_instruction}

{GROUNDING_RULES}

【語氣】
- 配合使用者的情緒；沒被要求時不要說教、不要叫使用者冷靜或要求理解對方。
- 自然、具體、可以有人情味；短段落或條列皆可。
- 一律使用繁體中文。

目前時間（使用者時區）：{now_text}

{feedback_context}

{entity_context}

【長期脈絡（可能過時，僅作輔助，不可引用為來源）】
{life_context}

{evidence_text}

{FOLLOWUP_RULE}
"""


@dataclass
class ProcessedReply:
    text: str
    cited: list[str]
    removed_citations: list[str]
    followups: list[str]


def postprocess_reply(reply: str, valid_citations: set[str]) -> ProcessedReply:
    text = reply or ""
    followups: list[str] = []
    if FOLLOWUP_MARKER in text:
        text, _, tail = text.partition(FOLLOWUP_MARKER)
        for line in tail.splitlines():
            question = re.sub(r"^\s*(?:[-*•]|\d+[.)、])\s*", "", line).strip()
            if question and len(question) <= 80:
                followups.append(question)
        followups = followups[:3]

    # [S1, S2] / [S1、S2] -> [S1][S2]
    text = _CITATION_GROUP_RE.sub(
        lambda m: "".join(f"[{c.strip()}]" for c in re.split(r"[,，、]", m.group(1))), text
    )

    removed: list[str] = []

    def keep_or_drop(match: re.Match) -> str:
        citation = match.group(1)
        if citation in valid_citations:
            return match.group(0)
        removed.append(citation)
        return ""

    text = _CITATION_RE.sub(keep_or_drop, text).rstrip()
    cited: list[str] = []
    for citation in _CITATION_RE.findall(text):
        if citation not in cited:
            cited.append(citation)
    return ProcessedReply(text=text, cited=cited, removed_citations=removed, followups=followups)
