"""Rebuild every core person profile for one user.

Usage: python scripts/build_entities.py <user_id>
Shares all logic with services/entity_profile_service.py (also used after imports).
"""

import os
import sys

from dotenv import load_dotenv

load_dotenv()
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services.entity_profile_service import rebuild_all_entity_profiles  # noqa: E402


def main() -> None:
    if len(sys.argv) < 2:
        raise SystemExit("使用方式：python scripts/build_entities.py <user_id>")
    user_id = sys.argv[1]
    print(f"開始編譯使用者 {user_id} 的核心人物檔案...")
    result = rebuild_all_entity_profiles(user_id, progress=lambda name: print(f"  編譯中：{name}"))
    print(f"完成：更新 {result['updated']}、略過 {result['skipped']}、失敗 {result['failed']}")


if __name__ == "__main__":
    main()
