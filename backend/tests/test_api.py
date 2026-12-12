"""API flows against an in-memory fake Supabase, with the AI providers mocked."""

import json

import pytest

from security import decrypt_text, encrypt_text
from tests.conftest import USER_ID


def _memory(memory_id, date, summary, keywords, score=60, content=None, topic="日常"):
    return {
        "id": memory_id, "user_id": USER_ID, "diary_date": date, "diary_time": None,
        "topic": encrypt_text(topic), "summary": encrypt_text(summary),
        "content": encrypt_text(content or summary), "keywords": [encrypt_text(k) for k in keywords],
        "emotion_score": score, "importance_weight": 3,
    }


@pytest.fixture
def seeded(fake_db):
    fake_db.tables["memories"] = [
        _memory("m1", "2026-10-03", "和小明去看展", ["小明"], 80, "十月三日和小明去看展，聊得很開心。"),
        _memory("m2", "2026-11-05", "小明說要搬去台中", ["小明", "台中"], 40),
        _memory("m3", "2026-11-20", "小華請我吃飯", ["小華"], 75),
    ]
    fake_db.tables["entities"] = [
        {"user_id": USER_ID, "name": "小明", "relationship": encrypt_text("大學同學"), "description": "舊的明文側寫"},
        {"user_id": USER_ID, "name": "小華", "relationship": encrypt_text("同事"), "description": None},
    ]
    return fake_db


@pytest.fixture
def ai(monkeypatch):
    calls = {"generate": [], "embed": []}
    replies = []

    def fake_generate(messages, **kwargs):
        calls["generate"].append(messages)
        return replies.pop(0) if replies else "好的"

    def fake_embed(text):
        calls["embed"].append(text)
        return [0.0] * 4

    from routers import chat, memories
    from services import diary_import

    monkeypatch.setattr(chat, "generate", fake_generate)
    monkeypatch.setattr(chat, "embed_query", fake_embed)
    monkeypatch.setattr(diary_import, "generate", fake_generate)
    monkeypatch.setattr(diary_import, "embed_document", fake_embed)
    monkeypatch.setattr(memories, "embed_document", fake_embed)
    calls["replies"] = replies
    return calls


def test_auth_required(client):
    assert client.get("/api/dashboard/stats", headers={"Authorization": "Bearer bad"}).status_code == 401


def test_person_graph_works_without_neo4j(client, seeded):
    body = client.get("/api/graph/persons").json()
    assert body["graph_source"] == "supabase"
    assert {n["id"] for n in body["nodes"]} == {"小明", "小華"}
    minh = next(n for n in body["nodes"] if n["id"] == "小明")
    assert minh["event_count"] == 2 and minh["relationship"] == "大學同學"
    assert minh["description"] == "舊的明文側寫"  # legacy plaintext still readable

    person = client.get("/api/graph/person/小明").json()
    assert person["event_count"] == 2 and person["graph_source"] == "supabase"
    assert [e["date"] for e in person["events"]] == ["2026-10-03", "2026-11-05"]


def test_dashboard_reads_all_rows(client, seeded):
    body = client.get("/api/dashboard/stats").json()
    assert body["summary_stats"]["total_days"] == 3
    assert {e["name"] for e in body["entity_analysis"]} == {"小明", "小華"}


def test_monthly_summary_route_not_shadowed_by_memory_id(client, seeded):
    response = client.get("/api/memories/monthly_summary?year=2026&month=13")
    assert response.status_code == 400  # handled by the monthly summary route, not /{memory_id}


def test_get_single_memory_for_citation(client, seeded):
    seeded.tables["memories"][0]["id"] = "11111111-1111-1111-1111-111111111111"
    body = client.get("/api/memories/11111111-1111-1111-1111-111111111111").json()
    assert body["memory"]["content"].startswith("十月三日")
    assert client.get("/api/memories/not-a-uuid").status_code == 404


def test_chat_scoped_by_detected_date_with_citation_cleanup(client, seeded, ai, monkeypatch):
    import datetime
    from zoneinfo import ZoneInfo

    from routers import chat
    monkeypatch.setattr(chat, "now_local", lambda tz=None: datetime.datetime(2026, 12, 12, 9, 0, tzinfo=ZoneInfo("Asia/Taipei")))
    seeded.rpc_results["search_memories"] = [{"id": "m3"}, {"id": "m1"}]
    ai["replies"].append(f"上個月小明說要搬去台中 [S1]，還有一件事 [S7]。\n<<<追問>>>\n他搬家後你們還有聯絡嗎？")
    body = client.post("/api/chat", json={
        "message": "上個月發生了什麼事？", "history": [], "response_mode": "memory", "timezone": "Asia/Taipei",
    }).json()

    scope = body["retrieval"]["scope"]
    assert (scope["date_from"], scope["date_to"], scope["in_scope_count"]) == ("2026-11-01", "2026-11-30", 2)
    # Only November events are in scope; the October vector hit must be excluded.
    prompt = ai["generate"][0][0]["content"]
    assert "和小明去看展" not in prompt and "小明說要搬去台中" in prompt
    assert "[S7]" not in body["reply"] and body["retrieval"]["removed_invalid_citations"] == 1
    assert body["sources"][0]["citation"] == "S1"
    assert body["suggested_questions"] == ["他搬家後你們還有聯絡嗎？"]


def test_chat_followup_keeps_person_context(client, seeded, ai):
    seeded.rpc_results["search_memories"] = []
    ai["replies"].append("目前紀錄顯示他要搬去台中 [S2]。")
    body = client.post("/api/chat", json={
        "message": "那他後來呢？",
        "history": [{"role": "user", "content": "小明最近怎麼樣"}, {"role": "ai", "content": "..."}],
    }).json()
    assert body["retrieval"]["mentioned_entities"] == ["小明"]
    assert body["retrieval"]["entities_from_previous_turn"] is True
    assert "小明最近怎麼樣" in ai["embed"][0]  # follow-up search used the previous turn
    assert "小華請我吃飯" not in ai["generate"][0][0]["content"]


def test_summarize_does_not_write_context_until_confirmed(client, seeded, ai):
    ai["replies"].append(json.dumps([
        {"summary": "我和小華去爬山", "topic": "出遊", "keywords": ["小華"], "involved_people": ["小華"],
         "emotion_score": 85, "importance_weight": 3, "exact_quote": "跟小華去爬山"},
        {"__context_update__": "最近常和小華出去"},
    ], ensure_ascii=False))
    body = client.post("/api/chat/summarize", json={
        "history": [{"role": "user", "content": "今天跟小華去爬山"}], "timezone": "Asia/Taipei",
    }).json()
    assert body["context_update"] == "最近常和小華出去"
    assert body["events"][0]["quote_verified"] is True
    assert not seeded.tables.get("user_contexts")

    assert client.post("/api/context/apply", json={"context_update": body["context_update"]}).status_code == 200
    stored = seeded.tables["user_contexts"][0]["life_context"]
    assert stored != "最近常和小華出去" and decrypt_text(stored) == "最近常和小華出去"
    assert client.get("/api/context").json()["life_context"] == "最近常和小華出去"


def test_import_inserts_once_and_dedupes(client, seeded, ai):
    extraction = json.dumps([
        {"summary": "我去咖啡廳讀書", "topic": "讀書", "keywords": ["咖啡廳", "測試本人"],
         "emotion_score": 70, "importance_weight": 2, "exact_quote": "下午去咖啡廳讀書"},
        {"summary": "晚上和小明通電話", "topic": "朋友", "keywords": ["小明"],
         "emotion_score": 65, "importance_weight": 3, "exact_quote": "我跟小明講電話"},
        {"__context_update__": "準備考試中"},
    ], ensure_ascii=False)
    diary = "下午去咖啡廳讀書。\n晚上和小明通電話，聊了很久。"
    ai["replies"].extend([extraction, extraction])

    first = client.post("/api/import/single", json={"date_str": "2026-12-01", "content": diary}).json()
    assert first["inserted_count"] == 2 and first["unverified_quote_count"] == 1
    inserts = [w for w in seeded.writes if w[0] == "memories" and w[1] == "insert"]
    assert len(inserts) == 1  # one batch insert for the whole day
    rows = [r for r in seeded.tables["memories"] if r["diary_date"] == "2026-12-01"]
    assert decrypt_text(rows[1]["content"]) == "晚上和小明通電話，聊了很久。"  # grounded to the real paragraph
    assert [decrypt_text(k) for k in rows[0]["keywords"]] == ["咖啡廳"]  # self name removed
    # Embedding text uses only this event's quote, not the whole day.
    assert "晚上和小明" not in ai["embed"][0]
    assert decrypt_text(seeded.tables["user_contexts"][0]["life_context"]) == "準備考試中"

    # Same file again -> skipped by snapshot; appended text with same events -> deduped.
    again = client.post("/api/import/single", json={"date_str": "2026-12-01", "content": diary}).json()
    assert again.get("skipped") is True
    seeded.tables["memory_imports"] = []
    third = client.post("/api/import/single", json={"date_str": "2026-12-01", "content": diary}).json()
    assert third["inserted_count"] == 0 and third["skipped_event_count"] == 2


def test_graph_build_explains_when_neo4j_missing(client, seeded):
    response = client.post("/api/graph/build")
    assert response.status_code == 503 and "Supabase" in response.json()["detail"]
