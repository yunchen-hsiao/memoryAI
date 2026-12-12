"""Compatibility wrapper. The rebuild script already removes orphan events.

Usage: python scripts/reconcile_graph.py <user_id>
"""

import os
import sys

sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from rebuild_graph import main  # noqa: E402

if __name__ == "__main__":
    main()
