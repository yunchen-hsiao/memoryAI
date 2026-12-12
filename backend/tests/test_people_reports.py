"""People management (merge / rename / not-a-person / profile lock) and one-click reports."""

import pytest

from security import decrypt_text, encrypt_text
from services import people_admin
from tests.conftest import USER_ID

IDS = [f"{i}{i}{i}{i}{i}{i}{i}{i}-0000-0000-0000-000000000000" for i in range(1, 6)]


def _memory(i, date, summary, keywords, score):
    return {"id": IDS[i], "user_id": USER_ID, "diary_date": date, "topic": encrypt_text("日常"),
            "summary": encrypt_text(summary), "content": encrypt_text(summary + "。原文"),
            "keywords": [encrypt_text(k) for k in keywords], "emotion_score": score, "importance_weight": 3}


@pytest.fixture
def people_db(fake_db):
    fake_db.tables["memories"] = [
        _memory(0, "2026-09-01", "和小宸吃飯", ["小宸"], 80),
        _memory(1, "2026-09-10", "鄭旭宸幫我搬家", ["鄭旭宸"], 85),
        _memory(2, "2026-10-01", "和鄭旭宸吵架", ["鄭旭宸", "台北"], 30),
        _memory(3, "2026-10-05", "去台北看展", ["台北"], 70),
        _memory(4, "2026-10-06", "在台北吃拉麵", ["台北"], 75),
    ]
    fake_db.tables["entities"] = [
        {"id": "e1", "user_id": USER_ID, "name": "鄭旭宸", "relationship": encrypt_text("好友"), "aliases": []},
        {"id": "e2", "user_id": USER_ID, "name": "小宸", "relationship": encrypt_text("朋友"), "aliases": []},
        {"id": "e3", "user_id": USER_ID, "name": "台北", "relationship": encrypt_text("?")},
    ]
    return fake_db


def test_replace_keyword_dedupes():
    assert people_admin.replace_keyword(["小宸", "鄭旭宸", "台北"], "小宸", "鄭旭宸") == ["鄭旭宸", "台北"]
    assert people_admin.replace_keyword(["台北", "x"], "台北", None) == ["x"]


def test_people_overview_lists_counts_and_candidates(client, people_db):
    body = client.get("/api/people").json()
    counts = {p["name"]: p["event_count"] for p in body["people"]}
    assert counts["鄭旭宸"] == 2 and counts["台北"] == 3


def test_merge_moves_events_and_keeps_alias(client, people_db):
    result = client.post("/api/people/merge", json={"source": "小宸", "target": "鄭旭宸"}).json()
    assert result["memories_updated"] == 1 and result["merged"] is True
    first = people_db.tables["memories"][0]
    assert [decrypt_text(k) for k in first["keywords"]] == ["鄭旭宸"]
    names = {e["name"]: e for e in people_db.tables["entities"]}
    assert "小宸" not in names and names["鄭旭宸"]["aliases"] == ["小宸"]


def test_rename_keeps_profile(client, people_db):
    client.post("/api/people/merge", json={"source": "小宸", "target": "林小宸"})
    names = {e["name"]: e for e in people_db.tables["entities"]}
    assert decrypt_text(names["林小宸"]["relationship"]) == "朋友" and "小宸" in names["林小宸"]["aliases"]


def test_not_a_person_and_locked_profile(client, people_db):
    assert client.post("/api/people/exclude", json={"name": "台北"}).status_code == 200
    assert all(e["name"] != "台北" for e in people_db.tables["entities"])
    assert people_db.tables["person_exclusions"][0]["name"] == "台北"
    assert client.get("/api/people").json()["excluded"] == ["台北"]

    client.put("/api/people/profile", json={"name": "鄭旭宸", "relationship": "最好的朋友", "locked": True})
    row = next(e for e in people_db.tables["entities"] if e["name"] == "鄭旭宸")
    assert decrypt_text(row["relationship"]) == "最好的朋友" and row["profile_locked"] is True

    from services import entity_profile_service
    entity_profile_service._save_profile(people_db, USER_ID, "鄭旭宸", {"is_person": True, "description": "AI 寫的"})
    assert decrypt_text(row["relationship"]) == "最好的朋友"  # locked: AI did not overwrite


def test_add_person_rejects_self_name(client, people_db):
    assert client.post("/api/people", json={"name": "測試本人"}).status_code == 400
    assert client.post("/api/people", json={"name": "新朋友"}).status_code == 200


def test_person_report_is_grounded_and_saved(client, people_db, monkeypatch):
    from services import reports
    prompts = []

    def fake_generate(messages, **kwargs):
        prompts.append(messages[0]["content"])
        return "## 一句話總結\n他幫我搬家 [S1]，後來吵架 [S2]，還有不存在的 [S9]。"

    monkeypatch.setattr(reports, "generate", fake_generate)
    body = client.post("/api/reports", json={"kind": "person", "person": "鄭旭宸"}).json()
    assert body["title"] == "我和鄭旭宸的關係報告" and body["event_count"] == 2
    assert "[S9]" not in body["content"] and [s["citation"] for s in body["sources"]] == ["S1", "S2"]
    assert "去台北看展" not in prompts[0]                       # only this person's events
    assert "共 2 則事件" in prompts[0]

    saved = people_db.tables["memory_reports"][0]
    assert saved["content"] != body["content"]                  # encrypted at rest
    listed = client.get("/api/reports").json()["reports"]
    assert listed[0]["title"] == body["title"]
    again = client.get(f"/api/reports/{body['id']}").json()
    assert again["content"] == body["content"] and again["sources"][0]["citation"] == "S1"
    assert client.delete(f"/api/reports/{body['id']}").status_code == 200


def test_period_report_validation(client, people_db):
    assert client.post("/api/reports", json={"kind": "period"}).status_code == 400
    assert client.post("/api/reports", json={"kind": "person", "person": "沒這人"}).status_code == 400
