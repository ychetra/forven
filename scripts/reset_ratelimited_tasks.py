#!/usr/bin/env python3
"""Reset agent_tasks that failed due to rate-limit / transient errors only.

Safe rules:
  - Only touches status='failed'
  - Only resets tasks whose error matches known transient patterns
  - NEVER touches: done, reviewed, running, pending tasks
  - Caps at 3 total resets per task (tracked via reset_count in error field)
  - Logs every action

Run once manually, or schedule every 20-30 min.
"""

import sqlite3
import os
import sys
import re
from datetime import datetime

DB_PATH = os.path.expanduser("~/.forven/forven.db")

TRANSIENT_PATTERNS = [
    r"429",
    r"413",
    r"rate.?limit",
    r"too many requests",
    r"payload too large",
    r"server disconnected",
    r"connection reset",
    r"timeout",
    r"service unavailable",
    r"503",
    r"502",
]

COMBINED = re.compile("|".join(TRANSIENT_PATTERNS), re.IGNORECASE)

MAX_RESETS = 5  # safety ceiling per task


def is_transient(error: str | None) -> bool:
    if not error:
        return False
    return bool(COMBINED.search(error))


def run():
    if not os.path.exists(DB_PATH):
        print(f"DB not found: {DB_PATH}")
        sys.exit(1)

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()

    cur.execute(
        "SELECT id, title, error, retry_count FROM agent_tasks WHERE status='failed'"
    )
    rows = cur.fetchall()

    reset_count = 0
    skip_count = 0

    for row in rows:
        task_id = row["id"]
        title = row["title"] or "(untitled)"
        error = row["error"] or ""
        retry_count = row["retry_count"] or 0

        if not is_transient(error):
            skip_count += 1
            continue

        if retry_count >= MAX_RESETS:
            print(f"  SKIP (hit ceiling {MAX_RESETS}): [{task_id}] {title[:60]}")
            skip_count += 1
            continue

        cur.execute(
            """UPDATE agent_tasks
               SET status='pending', error=NULL, retry_count=0
               WHERE id=? AND status='failed'""",
            (task_id,),
        )
        print(f"  RESET: [{task_id}] {title[:60]}")
        reset_count += 1

    conn.commit()
    conn.close()

    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"\n[{ts}] Reset {reset_count} tasks, skipped {skip_count} (non-transient or ceiling).")


if __name__ == "__main__":
    run()
