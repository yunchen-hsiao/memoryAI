"""Encrypt legacy plaintext rows, or re-encrypt everything after a key rotation.

Usage (from the backend folder):
    python scripts/rotate_encryption.py              # dry run: count plaintext values
    python scripts/rotate_encryption.py --apply      # encrypt plaintext life contexts & person profiles
    python scripts/rotate_encryption.py --apply --all-tables
        # after setting a new ENCRYPTION_KEY and moving the old key to
        # ENCRYPTION_KEYS_PREVIOUS: re-encrypt every encrypted column with the new key

Already-encrypted values are left as they are unless --all-tables is given.
"""

from __future__ import annotations

import argparse
import os
import sys

from cryptography.fernet import InvalidToken
from dotenv import load_dotenv

load_dotenv()
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from security import fernet, rotate_text  # noqa: E402
from services.memory_index import fetch_all  # noqa: E402

# table -> (primary key, text columns, array columns)
LEGACY_TABLES = {
    "user_contexts": ("user_id", ["life_context"], []),
    "entities": ("id", ["description", "relationship"], []),
}
ALL_TABLES = {
    **LEGACY_TABLES,
    "memories": ("id", ["topic", "summary", "content"], ["keywords"]),
    "memory_imports": ("id", ["source_content"], []),
    "monthly_summary_cache": ("id", ["encrypted_summary"], []),
    "user_context_history": ("id", ["life_context"], []),
}


def is_plaintext(value: str) -> bool:
    if not value:
        return False
    try:
        fernet.decrypt(value.encode("utf-8"))
        return False
    except InvalidToken:
        return True


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--all-tables", action="store_true")
    args = parser.parse_args()

    from supabase import create_client

    supabase = create_client(
        os.environ["SUPABASE_URL"],
        os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or os.environ["SUPABASE_KEY"],
    )
    tables = ALL_TABLES if args.all_tables else LEGACY_TABLES

    for table, (key, text_columns, array_columns) in tables.items():
        columns = ", ".join([key] + text_columns + array_columns)
        try:
            rows = fetch_all(lambda: supabase.table(table).select(columns).order(key))
        except Exception as error:  # noqa: BLE001
            print(f"{table}: 略過（{type(error).__name__}）")
            continue
        changed = 0
        for row in rows:
            update = {}
            for column in text_columns:
                value = row.get(column)
                if value and (args.all_tables or is_plaintext(value)):
                    update[column] = rotate_text(value)
            for column in array_columns:
                values = row.get(column) or []
                if values and (args.all_tables or any(is_plaintext(v) for v in values)):
                    update[column] = [rotate_text(v) for v in values]
            if not update:
                continue
            changed += 1
            if args.apply:
                supabase.table(table).update(update).eq(key, row[key]).execute()
        verb = "已更新" if args.apply else "需要更新（加 --apply 執行）"
        print(f"{table}: {verb} {changed} / {len(rows)} 筆")


if __name__ == "__main__":
    main()
