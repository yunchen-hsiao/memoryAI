"""Compatibility wrapper: the background job "graph" still calls this file.

Usage: python scripts/build_graph.py <user_id>
Equivalent to: python scripts/rebuild_graph.py <user_id>
"""

import os
import sys

sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from rebuild_graph import main  # noqa: E402

if __name__ == "__main__":
    main()
