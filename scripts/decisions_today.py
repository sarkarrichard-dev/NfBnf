"""Why did (or didn't) the scanner trade? Counts the scan decisions recorded in market_log, read-only.

  python -m scripts.decisions_today              # today (IST)
  python -m scripts.decisions_today 2026-10-19   # a given session
  python -m scripts.decisions_today 2026-10-19 --reasons   # also the most common reasons
"""

from __future__ import annotations

import sqlite3
import sys
from collections import Counter

from index_ai import market_log
from index_ai.market_clock import today_ist_date


def summarize(session: str, db_path=None, with_reasons: bool = False) -> list[tuple]:
    """Rows of (instrument, lane, event, count), most frequent first; with reasons: (..., reason, count)."""
    path = db_path or market_log.DB_PATH
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30)
    try:
        if not with_reasons:
            return con.execute(
                "SELECT instrument, lane, event, COUNT(*) FROM decisions WHERE session=? "
                "GROUP BY 1,2,3 ORDER BY 4 DESC",
                (session,),
            ).fetchall()
        counts: Counter = Counter()
        for inst, lane, event, reason in con.execute(
            "SELECT instrument, lane, event, COALESCE(reason,'') FROM decisions WHERE session=?",
            (session,),
        ):
            counts[(inst, lane, event, reason[:90])] += 1
        return [(*k, n) for k, n in counts.most_common()]
    finally:
        con.close()


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    session = args[0] if args else today_ist_date()
    rows = summarize(session, with_reasons="--reasons" in sys.argv)
    print(f"decisions on {session}: {sum(r[-1] for r in rows)}")
    for r in rows[:40]:
        print("  ", *r)
