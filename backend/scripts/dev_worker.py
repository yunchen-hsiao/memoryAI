"""Local development worker: runs both job queues in a loop.

Usage (from the backend folder, in its own terminal):
    python scripts/dev_worker.py

In production, schedule process_graph_outbox.py and process_background_jobs.py instead.
Without a worker, buttons such as「編譯核心人物檔案」only create a job that never runs.
"""

from __future__ import annotations

import os
import sys
import time

from dotenv import load_dotenv

load_dotenv()
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from observability import configure_logging  # noqa: E402
from services.background_jobs import process_background_jobs  # noqa: E402
from services.graph_outbox import process_graph_sync_jobs  # noqa: E402

INTERVAL_SECONDS = 5


def main() -> None:
    from supabase import create_client

    configure_logging()
    supabase = create_client(
        os.environ["SUPABASE_URL"],
        os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or os.environ["SUPABASE_KEY"],
    )
    print("dev worker 啟動，每 5 秒檢查一次背景任務（Ctrl+C 結束）")
    while True:
        for name, run in (
            ("graph_outbox", lambda: process_graph_sync_jobs(supabase, limit=25)),
            ("background_jobs", lambda: process_background_jobs(supabase, limit=2)),
        ):
            try:
                result = run()
                if result.get("claimed"):
                    print(f"[{name}] {result}")
            except Exception as error:  # noqa: BLE001
                print(f"[{name}] 失敗：{type(error).__name__}: {error}")
        time.sleep(INTERVAL_SECONDS)


if __name__ == "__main__":
    main()
