"""Rebuild the Neo4j graph from Supabase (the source of truth).

Usage (run from the backend folder):
    python scripts/rebuild_graph.py --check            # only test the Neo4j connection
    python scripts/rebuild_graph.py --all              # every user that has memories
    python scripts/rebuild_graph.py <user_id>          # one user
    python scripts/rebuild_graph.py --all --wipe       # delete each user's graph first

Safe to run repeatedly: every write is an idempotent MERGE, events that no longer exist
in Supabase are removed, and no diary text is written to Neo4j.
"""

from __future__ import annotations

import argparse
import os
import sys
import time

from dotenv import load_dotenv

load_dotenv()
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import graph_db  # noqa: E402
from security import decrypt_text  # noqa: E402
from services.memory_index import fetch_all  # noqa: E402
from services.settings import clean_keywords  # noqa: E402

BATCH_SIZE = 200


def _supabase():
    from supabase import create_client

    return create_client(
        os.environ["SUPABASE_URL"],
        os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or os.environ["SUPABASE_KEY"],
    )


def all_user_ids(supabase) -> list[str]:
    rows = fetch_all(lambda: supabase.table("memories").select("user_id").order("user_id").order("id"))
    return sorted({str(row["user_id"]) for row in rows if row.get("user_id")})


def rebuild_user(supabase, user_id: str, wipe: bool) -> dict:
    started = time.monotonic()
    if wipe:
        graph_db.wipe_user_graph(user_id)

    memories = fetch_all(
        lambda: supabase.table("memories")
        .select("id, diary_date, keywords, emotion_score, importance_weight")
        .eq("user_id", user_id).order("diary_date").order("id")
    )
    events = [
        graph_db._event_payload(
            row["id"],
            row.get("diary_date") or "",
            clean_keywords([decrypt_text(k) for k in (row.get("keywords") or []) if k]),
            row.get("emotion_score"),
            row.get("importance_weight"),
        )
        for row in memories
    ]
    for start in range(0, len(events), BATCH_SIZE):
        graph_db.upsert_events_batch(user_id, events[start:start + BATCH_SIZE], refresh_counts=False)
        print(f"  已同步 {min(start + BATCH_SIZE, len(events))}/{len(events)} 筆事件", end="\r")
    print()

    orphans = graph_db.list_event_ids(user_id) - {event["id"] for event in events}
    for memory_id in orphans:
        graph_db.delete_event_from_graph(user_id, memory_id)
    graph_db.refresh_keyword_counts(user_id)

    people = [row["name"] for row in supabase.table("entities").select("name")
              .eq("user_id", user_id).execute().data or [] if row.get("name")]
    graph_db.sync_person_labels(user_id, people)
    return {
        "events": len(events),
        "orphans_removed": len(orphans),
        "people": len(people),
        "seconds": round(time.monotonic() - started, 1),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Rebuild the Neo4j graph from Supabase")
    parser.add_argument("user_id", nargs="?", help="Supabase user id (auth.users.id)")
    parser.add_argument("--all", action="store_true", help="rebuild every user that has memories")
    parser.add_argument("--wipe", action="store_true", help="delete the user's existing graph first")
    parser.add_argument("--check", action="store_true", help="only test the connection")
    args = parser.parse_args()

    if not graph_db.is_configured():
        raise SystemExit("找不到 NEO4J_URI / NEO4J_USERNAME / NEO4J_PASSWORD，請先在 backend/.env 設定。")
    print("測試 Neo4j 連線...")
    if not graph_db.ping():
        raise SystemExit(
            "連不上 Neo4j。請確認：1) AuraDB instance 是 Running 狀態（不是 Paused）；"
            "2) .env 的 URI 是 neo4j+s:// 開頭；3) 帳號密碼來自新 instance 的 credentials 檔。"
        )
    print("連線成功。")
    if args.check:
        return
    if not args.all and not args.user_id:
        parser.error("請提供 user_id，或使用 --all")

    print("建立 constraints / indexes...")
    graph_db.ensure_schema()
    removed = graph_db.drop_legacy_date_nodes()
    if removed:
        print(f"已移除 {removed} 個舊版 Date 節點")

    supabase = _supabase()
    user_ids = all_user_ids(supabase) if args.all else [args.user_id]
    if not user_ids:
        raise SystemExit("Supabase 裡沒有任何記憶，無需重建。")

    for user_id in user_ids:
        print(f"重建使用者 {user_id} ...")
        result = rebuild_user(supabase, user_id, args.wipe)
        print(
            f"  完成：事件 {result['events']}、移除孤兒 {result['orphans_removed']}、"
            f"人物 {result['people']}、耗時 {result['seconds']} 秒"
        )
    graph_db.close_driver()
    print("全部完成。重新整理網頁的人物關係圖即可看到結果。")


if __name__ == "__main__":
    main()
