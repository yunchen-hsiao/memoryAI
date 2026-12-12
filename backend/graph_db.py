"""
graph_db.py — Neo4j (AuraDB) access layer.

Graph model (v2):

    (:User {id})-[:EXPERIENCED]->(:Event {id, user_id, date, emotion_score, importance_weight})
    (:Event)-[:MENTIONS]->(:Keyword {user_id, name, mention_count})
    (:Keyword:Person)  ← keywords confirmed as people by the entities table

Design rules
- Supabase is the source of truth. Neo4j is a rebuildable index: if the AuraDB instance
  disappears, `python scripts/rebuild_graph.py --all` recreates it from Supabase.
- No diary text (topic/summary/content) is ever written here; only structure.
- Every node except User carries user_id, so no node is shared between users.
  (v1 had global (:Date) nodes shared by all users; v2 stores the date as an Event
  property and the rebuild script removes old Date nodes.)
"""

from __future__ import annotations

import logging
import os
import time
from typing import Iterable

from dotenv import load_dotenv
from neo4j import GraphDatabase
from neo4j.exceptions import ServiceUnavailable, SessionExpired

load_dotenv()
logger = logging.getLogger(__name__)

_driver = None

SCHEMA_STATEMENTS = (
    "CREATE CONSTRAINT user_id IF NOT EXISTS FOR (u:User) REQUIRE u.id IS UNIQUE",
    "CREATE CONSTRAINT event_id IF NOT EXISTS FOR (e:Event) REQUIRE e.id IS UNIQUE",
    "CREATE CONSTRAINT kw_name_user_unique IF NOT EXISTS FOR (k:Keyword) REQUIRE (k.user_id, k.name) IS UNIQUE",
    "CREATE INDEX event_user IF NOT EXISTS FOR (e:Event) ON (e.user_id)",
    "CREATE INDEX event_user_date IF NOT EXISTS FOR (e:Event) ON (e.user_id, e.date)",
    "CREATE INDEX keyword_user IF NOT EXISTS FOR (k:Keyword) ON (k.user_id)",
)
_LEGACY_SCHEMA_DROPS = ("DROP CONSTRAINT date_unique IF EXISTS",)

MAX_KEYWORD_LENGTH = 20
_TRANSIENT = (ServiceUnavailable, SessionExpired)


def is_configured() -> bool:
    return all(os.environ.get(name) for name in ("NEO4J_URI", "NEO4J_USERNAME", "NEO4J_PASSWORD"))


def get_driver():
    global _driver
    if not is_configured():
        raise ServiceUnavailable("Neo4j is not configured (NEO4J_URI / NEO4J_USERNAME / NEO4J_PASSWORD)")
    if _driver is None:
        # AuraDB Free routing tables expire quickly; fail fast so callers can fall back.
        _driver = GraphDatabase.driver(
            os.environ["NEO4J_URI"],
            auth=(os.environ["NEO4J_USERNAME"], os.environ["NEO4J_PASSWORD"]),
            max_transaction_retry_time=10,
            connection_timeout=8,
        )
    return _driver


def close_driver():
    global _driver
    if _driver:
        try:
            _driver.close()
        except Exception:  # noqa: BLE001
            pass
        _driver = None


def _reset_driver():
    close_driver()
    return get_driver()


def _run_with_retry(work, *args, **kwargs):
    """Run ``work(session, ...)`` once more on a fresh driver after a routing failure."""
    for attempt in range(2):
        try:
            with get_driver().session() as session:
                return work(session, *args, **kwargs)
        except _TRANSIENT:
            if attempt == 1:
                raise
            time.sleep(1)
            _reset_driver()


def ping() -> bool:
    """True when the instance answers. Also counts as activity for AuraDB auto-pause."""
    try:
        get_driver().verify_connectivity()
        return True
    except Exception:  # noqa: BLE001
        return False


def ensure_schema() -> None:
    def work(session):
        for statement in _LEGACY_SCHEMA_DROPS + SCHEMA_STATEMENTS:
            session.run(statement).consume()
    _run_with_retry(work)


def graph_keywords(keywords: Iterable) -> list[str]:
    """Keywords that become Keyword nodes. Self references must be removed by the caller."""
    result: list[str] = []
    seen: set[str] = set()
    for keyword in keywords or []:
        value = str(keyword).strip()
        if not value or len(value) > MAX_KEYWORD_LENGTH or value in seen:
            continue
        seen.add(value)
        result.append(value)
    return result


# ── Writes ───────────────────────────────────────────────────────────────────

_UPSERT_EVENTS = """
UNWIND $events AS ev
MERGE (u:User {id: $user_id})
MERGE (e:Event {id: ev.id})
SET e.user_id = $user_id,
    e.date = ev.date,
    e.emotion_score = ev.emotion_score,
    e.importance_weight = ev.importance_weight
MERGE (u)-[:EXPERIENCED]->(e)
WITH e, ev
OPTIONAL MATCH (e)-[old:MENTIONS]->(:Keyword)
DELETE old
WITH DISTINCT e, ev
UNWIND ev.keywords AS name
MERGE (k:Keyword {user_id: $user_id, name: name})
MERGE (e)-[:MENTIONS]->(k)
"""

_REFRESH_KEYWORD_COUNTS = """
MATCH (k:Keyword {user_id: $user_id})
WHERE $names IS NULL OR k.name IN $names
OPTIONAL MATCH (k)<-[r:MENTIONS]-(:Event)
WITH k, count(r) AS c
SET k.mention_count = c
WITH k WHERE k.mention_count = 0
DETACH DELETE k
"""

_EVENT_KEYWORDS = """
MATCH (e:Event {id: $memory_id})-[:MENTIONS]->(k:Keyword)
RETURN collect(k.name) AS names
"""


def _event_payload(memory_id: str, date_str: str, keywords, emotion_score, importance_weight) -> dict:
    return {
        "id": str(memory_id),
        "date": str(date_str or ""),
        "keywords": graph_keywords(keywords),
        "emotion_score": int(emotion_score if emotion_score is not None else 50),
        "importance_weight": int(importance_weight if importance_weight is not None else 3),
    }


def upsert_event_to_graph(user_id: str, memory_id: str, date_str: str, keywords: list[str],
                          emotion_score: int, importance_weight: int = 3) -> None:
    """Idempotently create/update one Event and replace its MENTIONS edges."""
    event = _event_payload(memory_id, date_str, keywords, emotion_score, importance_weight)

    def work(session):
        def tx_fn(tx):
            previous = tx.run(_EVENT_KEYWORDS, memory_id=event["id"]).single()
            touched = set(previous["names"] if previous else []) | set(event["keywords"])
            tx.run(_UPSERT_EVENTS, user_id=str(user_id), events=[event]).consume()
            tx.run(_REFRESH_KEYWORD_COUNTS, user_id=str(user_id), names=sorted(touched)).consume()
        session.execute_write(tx_fn)
    _run_with_retry(work)


# Kept for older callers (scripts written against v1).
sync_event_to_graph = upsert_event_to_graph


def upsert_events_batch(user_id: str, events: list[dict], refresh_counts: bool = True) -> None:
    """Bulk upsert used by the rebuild script. ``events`` use the _event_payload shape."""
    if not events:
        return

    def work(session):
        session.execute_write(
            lambda tx: tx.run(_UPSERT_EVENTS, user_id=str(user_id), events=events).consume()
        )
        if refresh_counts:
            session.execute_write(
                lambda tx: tx.run(_REFRESH_KEYWORD_COUNTS, user_id=str(user_id), names=None).consume()
            )
    _run_with_retry(work)


def refresh_keyword_counts(user_id: str) -> None:
    _run_with_retry(lambda session: session.execute_write(
        lambda tx: tx.run(_REFRESH_KEYWORD_COUNTS, user_id=str(user_id), names=None).consume()
    ))


def delete_event_from_graph(user_id: str, memory_id: str) -> None:
    def work(session):
        def tx_fn(tx):
            previous = tx.run(_EVENT_KEYWORDS, memory_id=str(memory_id)).single()
            touched = sorted(previous["names"]) if previous else []
            tx.run(
                "MATCH (e:Event {id: $memory_id, user_id: $user_id}) DETACH DELETE e",
                memory_id=str(memory_id), user_id=str(user_id),
            ).consume()
            if touched:
                tx.run(_REFRESH_KEYWORD_COUNTS, user_id=str(user_id), names=touched).consume()
        session.execute_write(tx_fn)
    _run_with_retry(work)


def wipe_user_graph(user_id: str) -> None:
    """Remove every node that belongs to one user (Events, Keywords and the User)."""
    def work(session):
        for label in ("Event", "Keyword"):
            while True:
                deleted = session.run(
                    f"MATCH (n:{label} {{user_id: $user_id}}) WITH n LIMIT 2000 "
                    "DETACH DELETE n RETURN count(*) AS c",
                    user_id=str(user_id),
                ).single()["c"]
                if not deleted:
                    break
        session.run("MATCH (u:User {id: $user_id}) DETACH DELETE u", user_id=str(user_id)).consume()
    _run_with_retry(work)


def drop_legacy_date_nodes() -> int:
    """v1 created global (:Date) nodes shared by all users; v2 no longer uses them."""
    def work(session):
        total = 0
        while True:
            deleted = session.run(
                "MATCH (d:Date) WITH d LIMIT 5000 DETACH DELETE d RETURN count(*) AS c"
            ).single()["c"]
            total += deleted
            if not deleted:
                return total
    return _run_with_retry(work)


def sync_person_labels(user_id: str, person_names: list[str]) -> None:
    """Mark Keyword nodes that are confirmed people (entities table) with :Person."""
    names = graph_keywords(person_names)

    def work(session):
        session.run(
            "MATCH (k:Keyword:Person {user_id: $user_id}) WHERE NOT k.name IN $names REMOVE k:Person",
            user_id=str(user_id), names=names,
        ).consume()
        session.run(
            "MATCH (k:Keyword {user_id: $user_id}) WHERE k.name IN $names SET k:Person",
            user_id=str(user_id), names=names,
        ).consume()
    _run_with_retry(work)


def list_event_ids(user_id: str) -> set[str]:
    return _run_with_retry(lambda session: {
        str(record["id"]) for record in session.run(
            "MATCH (e:Event {user_id: $user_id}) RETURN e.id AS id", user_id=str(user_id)
        )
    })


# ── Reads ────────────────────────────────────────────────────────────────────

def get_person_connections(user_id: str, person_name: str, limit: int | None = 30) -> list[dict]:
    """Events mentioning a person (structure only, newest first)."""
    limit_clause = "LIMIT $limit" if limit is not None else ""
    query = f"""
        MATCH (e:Event {{user_id: $user_id}})-[:MENTIONS]->(:Keyword {{user_id: $user_id, name: $name}})
        RETURN e.id AS memory_id, e.date AS date,
               e.emotion_score AS emotion_score, e.importance_weight AS importance_weight
        ORDER BY e.date DESC, e.id DESC
        {limit_clause}
    """
    params = {"user_id": str(user_id), "name": person_name}
    if limit is not None:
        params["limit"] = limit
    return _run_with_retry(lambda session: [dict(r) for r in session.run(query, **params)])


def get_co_mentioned_keywords(user_id: str, keyword_name: str, limit: int = 8) -> list[dict]:
    query = """
        MATCH (:Keyword {user_id: $user_id, name: $name})<-[:MENTIONS]-(e:Event)-[:MENTIONS]->(k2:Keyword)
        WHERE k2.name <> $name
        RETURN k2.name AS name, count(DISTINCT e) AS co_count
        ORDER BY co_count DESC, name
        LIMIT $limit
    """
    return _run_with_retry(lambda session: [
        dict(r) for r in session.run(query, user_id=str(user_id), name=keyword_name, limit=limit)
    ])


def get_full_graph(user_id: str) -> dict:
    def work(session):
        nodes = [
            {"id": r["name"], "label": r["name"], "type": "keyword", "size": r["count"]}
            for r in session.run(
                """
                MATCH (k:Keyword {user_id: $user_id}) WHERE k.mention_count > 1
                RETURN k.name AS name, k.mention_count AS count
                ORDER BY count DESC LIMIT 80
                """,
                user_id=str(user_id),
            )
        ]
        names = [n["id"] for n in nodes]
        if not names:
            return {"nodes": [], "links": []}
        links = [
            {"source": r["source"], "target": r["target"], "weight": r["weight"]}
            for r in session.run(
                """
                MATCH (k1:Keyword {user_id: $user_id})<-[:MENTIONS]-(e:Event)-[:MENTIONS]->(k2:Keyword {user_id: $user_id})
                WHERE k1.name < k2.name AND k1.name IN $names AND k2.name IN $names
                RETURN k1.name AS source, k2.name AS target, count(DISTINCT e) AS weight
                ORDER BY weight DESC LIMIT 150
                """,
                user_id=str(user_id), names=names,
            )
        ]
        return {"nodes": nodes, "links": links}
    return _run_with_retry(work)


def get_person_relationship_graph(user_id: str, person_names: list[str]) -> dict:
    names = [n.strip() for n in (person_names or []) if n and n.strip()]
    if not names:
        return {"nodes": [], "links": []}

    def work(session):
        nodes = []
        for r in session.run(
            """
            MATCH (e:Event {user_id: $user_id})-[:MENTIONS]->(k:Keyword {user_id: $user_id})
            WHERE k.name IN $names
            RETURN k.name AS name, count(DISTINCT e) AS event_count,
                   avg(e.emotion_score) AS avg_score, avg(e.importance_weight) AS avg_importance,
                   min(e.date) AS first_date, max(e.date) AS last_date
            ORDER BY event_count DESC, name
            """,
            user_id=str(user_id), names=names,
        ):
            nodes.append({
                "id": r["name"],
                "label": r["name"],
                "size": r["event_count"],
                "event_count": r["event_count"],
                "avg_score": round(r["avg_score"], 1) if r["avg_score"] is not None else None,
                "avg_importance": round(r["avg_importance"], 1) if r["avg_importance"] is not None else None,
                "first_date": r["first_date"],
                "last_date": r["last_date"],
            })
        present = [n["id"] for n in nodes]
        if not present:
            return {"nodes": [], "links": []}
        links = [
            {"source": r["source"], "target": r["target"], "weight": r["weight"]}
            for r in session.run(
                """
                MATCH (k1:Keyword {user_id: $user_id})<-[:MENTIONS]-(e:Event)-[:MENTIONS]->(k2:Keyword {user_id: $user_id})
                WHERE k1.name < k2.name AND k1.name IN $names AND k2.name IN $names
                RETURN k1.name AS source, k2.name AS target, count(DISTINCT e) AS weight
                ORDER BY weight DESC LIMIT 200
                """,
                user_id=str(user_id), names=present,
            )
        ]
        return {"nodes": nodes, "links": links}
    return _run_with_retry(work)
