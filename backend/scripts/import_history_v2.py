"""Bulk-import a diary text file, one day at a time.

Usage (from the backend folder):
    python scripts/import_history_v2.py <user_id> <diary_file>

The file uses a date line before each day, e.g.

    2026/08/05
    今天...

Uses exactly the same pipeline as the web importer (services/diary_import.py): event
extraction with grounded quotes, duplicate protection, encrypted life context with history.
"""

from __future__ import annotations

import os
import re
import sys
import time

from dotenv import load_dotenv

load_dotenv()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services.diary_import import ExtractionFailed, import_diary_day  # noqa: E402
from services.graph_outbox import enqueue_graph_sync_job  # noqa: E402

DATE_LINE = re.compile(r"^(\d{4}[/-]\d{1,2}[/-]\d{1,2})\s*$", re.MULTILINE)
PAUSE_SECONDS = 5  # stay under free-tier rate limits


def split_diary(text: str) -> dict[str, str]:
    parts = DATE_LINE.split(text)
    by_date: dict[str, str] = {}
    for i in range(1, len(parts), 2):
        year, month, day = parts[i].strip().replace("/", "-").split("-")
        date_str = f"{year}-{int(month):02d}-{int(day):02d}"
        body = parts[i + 1].strip() if i + 1 < len(parts) else ""
        if body:
            by_date[date_str] = f"{by_date[date_str]}\n\n{body}" if date_str in by_date else body
    return by_date


def main() -> None:
    if len(sys.argv) < 3:
        raise SystemExit("使用方式：python scripts/import_history_v2.py <user_id> <diary_file>")
    user_id, diary_file = sys.argv[1], sys.argv[2]

    from supabase import create_client

    supabase = create_client(
        os.environ["SUPABASE_URL"],
        os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or os.environ["SUPABASE_KEY"],
    )
    with open(diary_file, encoding="utf-8") as handle:
        by_date = split_diary(handle.read())
    print(f"共找到 {len(by_date)} 天的日記")

    inserted = skipped = failed = 0
    for date_str in sorted(by_date):
        try:
            result = import_diary_day(
                supabase, user_id, date_str, by_date[date_str],
                on_inserted=lambda memory_id, _event: enqueue_graph_sync_job(
                    supabase, user_id, memory_id, "upsert"),
            )
        except ExtractionFailed:
            failed += 1
            print(f"  {date_str}：AI 回傳格式錯誤，略過（可再執行一次補上）")
            continue
        except Exception as error:  # noqa: BLE001
            failed += 1
            print(f"  {date_str}：失敗 {type(error).__name__}: {error}")
            continue
        if result.get("skipped"):
            skipped += 1
            print(f"  {date_str}：內容相同，跳過")
            continue
        inserted += result["inserted_count"]
        print(f"  {date_str}：新增 {result['inserted_count']} 個事件"
              + (f"（{result['unverified_quote_count']} 個原文由系統對回段落）"
                 if result["unverified_quote_count"] else ""))
        time.sleep(PAUSE_SECONDS)

    print(f"完成：新增事件 {inserted}、跳過 {skipped} 天、失敗 {failed} 天")
    print("Neo4j 同步任務已排入 outbox；有設定 Neo4j 時請執行 scripts/dev_worker.py 或 rebuild_graph.py。")


if __name__ == "__main__":
    main()
