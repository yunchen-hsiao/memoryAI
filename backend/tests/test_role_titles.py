"""Ambiguous titles such as 「教授」 must not merge different people."""

import json

import pytest

from security import decrypt_text, encrypt_text
from services import title_cleanup as tc
from services.entity_resolver import derived_aliases, resolve_mentioned_entities
from services.extraction_prompts import build_extraction_prompt
from services.settings import clean_keywords, is_unresolved_person
from tests.conftest import USER_ID


def test_bare_titles_never_become_keywords():
    assert clean_keywords(["教授", "教授（資料庫）", "學姐", "王大明"]) == ["教授（資料庫）", "王大明"]
    assert is_unresolved_person("教授") and is_unresolved_person("學姐（未確定）")
    assert not is_unresolved_person("教授（資料庫）")


def test_qualified_names_and_aliases_match_chat_phrases():
    assert "資料庫教授" in derived_aliases("教授（資料庫）")
    entities = [{"name": "教授（資料庫）"}, {"name": "王大明", "aliases": ["統計教授"]}]
    assert [e["name"] for e in resolve_mentioned_entities("資料庫教授今天點名", entities)] == ["教授（資料庫）"]
    assert [e["name"] for e in resolve_mentioned_entities("統計教授很兇", entities)] == ["王大明"]
    assert resolve_mentioned_entities("教授說要考試", entities) == []


def test_prompt_prefers_real_names_and_lists_aliases():
    prompt = build_extraction_prompt("日記", "今天教授...", "", ["王大明（資料庫教授）"], ("教授", "學姐"))
    assert "優先使用本名" in prompt and "王大明（資料庫教授）" in prompt


def test_find_events_parse_and_replace():
    index = [
        {"id": "a", "keywords": ["教授"], "summary": "教授點名"},
        {"id": "b", "keywords": ["教授（資料庫）"], "summary": "教授出作業"},
        {"id": "c", "keywords": [], "summary": "教授延後考試"},
        {"id": "d", "keywords": ["教授（未確定）"], "summary": "..."},
    ]
    assert [m["id"] for m in tc.find_title_events(index, "教授")] == ["a", "c", "d"]
    raw = '好的：{"a": ["教授（資料庫）"], "zzz": ["x"], "c": []}'
    assert tc.parse_suggestions(raw, {"a", "c"}) == {"a": ["教授（資料庫）"], "c": []}
    assert tc.replace_title(["教授", "咖啡"], "教授", ["王大明"]) == ["咖啡", "王大明"]


def test_learned_aliases_only_from_clear_replacements():
    learned = tc.learned_aliases("教授", [
        {"names": ["王大明"], "suggested": ["教授（資料庫）"]},
        {"names": ["教授（統計）"], "suggested": ["教授（統計）"]},        # accepted as is
        {"names": ["李一", "陳二"], "suggested": ["教授（線代）"]},        # ambiguous
    ])
    assert set(learned) == {"王大明"} and "資料庫教授" in learned["王大明"]


@pytest.fixture
def titled_db(fake_db, monkeypatch):
    def memory(mid, summary, keywords):
        return {"id": mid, "user_id": USER_ID, "diary_date": "2026-10-01", "topic": encrypt_text("上課"),
                "summary": encrypt_text(summary), "content": encrypt_text(summary + "（原文）"),
                "keywords": [encrypt_text(k) for k in keywords], "emotion_score": 60, "importance_weight": 3}
    fake_db.tables["memories"] = [
        memory("11111111-1111-1111-1111-111111111111", "資料庫課教授點名", ["教授"]),
        memory("22222222-2222-2222-2222-222222222222", "統計教授出了很多作業", ["教授", "作業"]),
    ]
    fake_db.tables["entities"] = [{"id": "e1", "user_id": USER_ID, "name": "教授", "description": "混在一起的側寫"}]
    from services import title_cleanup
    monkeypatch.setattr(title_cleanup, "embed_document", lambda text: [0.0])
    monkeypatch.setattr(title_cleanup, "generate", lambda *a, **k: json.dumps({
        "11111111-1111-1111-1111-111111111111": ["教授（資料庫）"],
        "22222222-2222-2222-2222-222222222222": ["教授（統計）"],
    }))
    return fake_db


def test_cleanup_flow_splits_professors_and_learns_real_name(client, titled_db):
    titles = client.get("/api/people/titles").json()["titles"]
    assert titles == [{"title": "教授", "count": 2}]

    suggested = client.post("/api/people/suggest", json={"title": "教授"}).json()
    by_id = {e["memory_id"]: e for e in suggested["events"]}
    assert by_id["11111111-1111-1111-1111-111111111111"]["suggested"] == ["教授（資料庫）"]

    result = client.post("/api/people/assign", json={"title": "教授", "assignments": [
        {"memory_id": "11111111-1111-1111-1111-111111111111", "names": ["王大明"], "suggested": ["教授（資料庫）"]},
        {"memory_id": "22222222-2222-2222-2222-222222222222", "names": ["教授（統計）"], "suggested": ["教授（統計）"]},
    ]}).json()
    assert result["updated"] == 2 and result["aliases_saved"] == 1

    rows = {r["id"]: r for r in titled_db.tables["memories"]}
    assert [decrypt_text(k) for k in rows["11111111-1111-1111-1111-111111111111"]["keywords"]] == ["王大明"]
    assert [decrypt_text(k) for k in rows["22222222-2222-2222-2222-222222222222"]["keywords"]] == ["作業", "教授（統計）"]
    names = {e["name"]: e for e in titled_db.tables["entities"]}
    assert "教授" not in names                                  # merged profile removed
    assert "資料庫教授" in names["王大明"]["aliases"]             # real name learned
    assert client.get("/api/people/titles").json()["titles"] == []

    assert client.post("/api/people/suggest", json={"title": "隨便"}).status_code == 400
