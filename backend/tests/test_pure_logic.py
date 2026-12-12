import datetime

import pytest

from services import memory_index
from services import notebook_chat as nb
from services.ai_events import AIResponseError, extract_json_array, ground_quote, parse_extraction
from services.date_query import detect_date_range
from services.settings import clean_keywords, now_local

TODAY = datetime.date(2026, 12, 12)  # a Saturday


# ── settings ────────────────────────────────────────────────────────────────

def test_clean_keywords_removes_self_names_generic_and_duplicates():
    assert clean_keywords(["小明", "我", "測試本人", "聊天", " 小明 ", "台北", ""]) == ["小明", "台北"]


def test_now_local_uses_user_timezone():
    assert now_local("Asia/Taipei").utcoffset() == datetime.timedelta(hours=8)
    assert now_local("Not/AZone").utcoffset() == datetime.timedelta(hours=8)  # falls back to APP_TIMEZONE


# ── AI output parsing ───────────────────────────────────────────────────────

def test_extract_json_array_handles_prose_and_fences():
    assert extract_json_array('好的，結果如下：\n```json\n[{"a": 1}]\n```') == [{"a": 1}]
    assert extract_json_array('{"events": [{"a": 1}]}') == [{"a": 1}]
    with pytest.raises(AIResponseError):
        extract_json_array("沒有 JSON")


def test_ground_quote_exact_whitespace_paragraph_and_fallback():
    source = "早上去上課。\n下午和小明在咖啡廳聊搬家的事，他說下個月要走。\n晚上看電影。"
    assert ground_quote("下午和小明在咖啡廳聊搬家的事", source) == ("下午和小明在咖啡廳聊搬家的事", True)
    assert ground_quote("下午和小明在咖啡廳  聊搬家的事", source) == ("下午和小明在咖啡廳聊搬家的事", True)
    assert ground_quote("早上去上課。 下午和小明", source) == ("早上去上課。\n下午和小明", True)
    # paraphrased quote -> the real paragraph is stored instead
    text, exact = ground_quote("我跟小明去咖啡廳聊他搬家", source)
    assert not exact and text == "下午和小明在咖啡廳聊搬家的事，他說下個月要走。"
    # unrelated quote -> whole source, never invented text
    assert ground_quote("完全無關的句子ABC", source) == (source, False)


def test_parse_extraction_clamps_and_grounds():
    source = "今天和小華吵架了。"
    raw = """[
      {"summary": "我和小華吵架", "topic": "衝突", "keywords": ["小華", "我"],
       "involved_people": ["小華"], "emotion_score": 180, "importance_weight": "9",
       "exact_quote": "和小華吵架", "diary_time": "21:5", "timezone": "Mars/Base"},
      {"summary": "", "topic": "空的"},
      {"__context_update__": "最近和小華關係緊張"}
    ]"""
    events, context = parse_extraction(raw, source, "2026-12-01")
    assert len(events) == 1
    event = events[0]
    assert event.emotion_score == 100 and event.importance_weight == 5
    assert event.keywords == ["小華"]
    assert event.exact_quote == "和小華吵架" and event.quote_verified
    assert event.diary_time is None and event.timezone is None
    assert context == "最近和小華關係緊張"


# ── date ranges ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("text,start,end", [
    ("上個月我跟小明怎麼了", "2026-11-01", "2026-11-30"),
    ("這個月過得如何", "2026-12-01", "2026-12-12"),
    ("8月發生什麼事", "2026-08-01", "2026-08-31"),
    ("十二月", "2026-12-01", "2026-12-31"),
    ("去年三月", "2025-03-01", "2025-03-31"),
    ("2025/7/4 那天", "2025-07-04", "2025-07-04"),
    ("2025年7月", "2025-07-01", "2025-07-31"),
    ("昨天的事", "2026-12-11", "2026-12-11"),
    ("上週", "2026-11-30", "2026-12-06"),
    ("過去7天", "2026-12-06", "2026-12-12"),
    ("最近三個月", "2026-09-14", "2026-12-12"),
    ("12月25日", "2025-12-25", "2025-12-25"),
])
def test_detect_date_range(text, start, end):
    result = detect_date_range(text, TODAY)
    assert result is not None, text
    assert (result.start, result.end) == (start, end)


@pytest.mark.parametrize("text", ["最近好累", "他三個月沒聯絡", "我們每個月見面", "你好"])
def test_detect_date_range_ignores_vague_text(text):
    assert detect_date_range(text, TODAY) is None


# ── notebook chat helpers ───────────────────────────────────────────────────

ENTITIES = [{"name": "小明"}, {"name": "小華"}]
HISTORY = [{"role": "user", "content": "小明最近對我很冷淡"}, {"role": "ai", "content": "..."}]


def test_followup_borrows_previous_turn():
    assert "小明最近對我很冷淡" in nb.build_search_query("那他後來呢？", HISTORY)
    assert nb.build_search_query("我想聊聊今天上班遇到一個很長的會議和主管的反應", HISTORY).startswith("我想")
    assert nb.build_search_query("後來他有再找你嗎", HISTORY).startswith("小明")


def test_focus_entities_carry_over_for_followups():
    focus, carried = nb.resolve_focus_entities("那他後來呢？", HISTORY, ENTITIES)
    assert [e["name"] for e in focus] == ["小明"] and carried
    focus, carried = nb.resolve_focus_entities("小華今天生日", HISTORY, ENTITIES)
    assert [e["name"] for e in focus] == ["小華"] and not carried


def test_contamination_filter_drops_other_peoples_events():
    kept = nb.filter_cross_person_contamination(
        ["a", "b", "c"], {"a": ["小明"], "b": ["小華"], "c": ["咖啡"]}, {}, {"小明"}, {"小明", "小華"})
    assert kept == ["a", "c"]


def test_rank_merges_vector_and_graph():
    ranked = nb.rank_candidates([{"id": "v1"}, {"id": "both"}], {"both": {"rank": 0, "importance": 5},
                                                                  "g1": {"rank": 1, "importance": 1}})
    assert set(ranked) == {"v1", "both", "g1"} and ranked[-1] == "g1"


def test_build_evidence_numbers_chronologically_and_marks_truncation(monkeypatch):
    monkeypatch.setattr(nb, "TIMELINE_MAX_EVENTS", 3)
    details = {"m2": {"diary_date": "2026-02-01", "topic": "B", "summary": "s2", "content": "原文二"}}
    timeline = [
        {"id": f"m{i}", "diary_date": f"2026-0{i}-01", "topic": t, "summary": f"s{i}", "importance_weight": w}
        for i, t, w in [(1, "A", 5), (2, "B", 3), (3, "C", 1), (4, "D", 4)]
    ]
    pack = nb.build_evidence(["m2"], details, timeline)
    assert [s.memory_id for s in pack.sources] == ["m1", "m2", "m4"]
    assert [s.citation for s in pack.sources] == ["S1", "S2", "S3"]
    assert pack.sources[1].detailed and not pack.sources[0].detailed
    assert pack.timeline_total == 4 and pack.timeline_truncated
    assert "原文二" in nb.render_evidence(pack, "人物：小明")


def test_postprocess_removes_invalid_citations_and_extracts_followups():
    reply = f"你們聊到搬家 [S1, S2]。他後來道歉 [S9]。\n{nb.FOLLOWUP_MARKER}\n1. 他為什麼要搬？\n- 搬去哪裡？"
    result = nb.postprocess_reply(reply, {"S1", "S2"})
    assert result.text == "你們聊到搬家 [S1][S2]。他後來道歉 。"
    assert result.cited == ["S1", "S2"] and result.removed_citations == ["S9"]
    assert result.followups == ["他為什麼要搬？", "搬去哪裡？"]


# ── memory index (Supabase graph fallback) ──────────────────────────────────

INDEX = [
    {"id": "1", "diary_date": "2026-01-01", "emotion_score": 80, "importance_weight": 3,
     "summary": "和小明吃飯", "keywords": ["小明", "餐廳"]},
    {"id": "2", "diary_date": "2026-02-01", "emotion_score": 40, "importance_weight": 4,
     "summary": "小明和小華吵架", "keywords": ["小明", "小華"]},
    {"id": "3", "diary_date": "2026-03-01", "emotion_score": 60, "importance_weight": 2,
     "summary": "一個人看書", "keywords": ["書"]},
]


def test_person_connections_newest_first_and_limit():
    assert [c["memory_id"] for c in memory_index.person_connections(INDEX, "小明")] == ["2", "1"]
    assert len(memory_index.person_connections(INDEX, "小明", limit=1)) == 1


def test_relationship_graph_and_co_mentions():
    graph = memory_index.person_relationship_graph(INDEX, ["小明", "小華", "不存在"])
    assert [n["id"] for n in graph["nodes"]] == ["小明", "小華"]
    assert graph["nodes"][0]["avg_score"] == 60.0
    assert graph["links"] == [{"source": "小明", "target": "小華", "weight": 1}]
    assert {"name": "小華", "co_count": 1} in memory_index.co_mentioned(INDEX, "小明")


def test_filter_by_scope():
    assert [m["id"] for m in memory_index.filter_by_scope(INDEX, ["小華"])] == ["2"]
    assert [m["id"] for m in memory_index.filter_by_scope(INDEX, None, "2026-02-01", "2026-03-31")] == ["2", "3"]


def test_fetch_all_pages_past_the_row_limit():
    data = [{"id": i} for i in range(2500)]

    class Builder:
        def range(self, start, end):
            self.slice = (start, end)
            return self

        def execute(self):
            from types import SimpleNamespace
            return SimpleNamespace(data=data[self.slice[0]:self.slice[1] + 1])

    assert len(memory_index.fetch_all(Builder)) == 2500


# ── security ────────────────────────────────────────────────────────────────

def test_encryption_roundtrip_legacy_plaintext_and_hash():
    from security import content_hash, decrypt_text, encrypt_text, rotate_text

    token = encrypt_text("秘密")
    assert token != "秘密" and decrypt_text(token) == "秘密"
    assert decrypt_text("舊的明文") == "舊的明文"
    assert decrypt_text(rotate_text("舊的明文")) == "舊的明文"
    assert content_hash("u", "a  b") == content_hash("u", "a b") != content_hash("u2", "a b")
