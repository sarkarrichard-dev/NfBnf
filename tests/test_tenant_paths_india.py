"""India-side per-subscriber paths (plan 05-02): exactly today's path when TENANT_HOME is
unset, inside the subscriber's folder when it is set. SHARED stays in the shared memory
folder either way. Probes run in fresh processes (tests/_tenant_worker.py).
"""

from __future__ import annotations

import json

from _tenant_worker import assert_default_unchanged, assert_inside_home, run

# (module, attribute, path relative to the home; "" = the folder itself)
MOVED = [
    ("index_ai.strategies.futures.paper", "STATE_PATH", "futures_paper.json"),
    ("index_ai.strategies.futures.paper", "JOURNAL_PATH", "futures_journal.jsonl"),
    ("index_ai.sell_shadow", "STORE", "sell_shadow.json"),
    ("index_ai.daily_ops", "STATE_PATH", "daily_ops.json"),
    ("index_ai.daily_ops", "REPORT_DIR", "daily_reports"),
    ("index_ai.day_review", "CACHE_PATH", "day_review.json"),
    ("index_ai.data_epoch", "_PATH", "data_epoch.txt"),
    ("index_ai.brain.model", "MODEL_DIR", "models"),
    ("index_ai.ml_outcomes", "MODEL_DIR", "models"),
    ("index_ai.brain.commentary", "CACHE_PATH", "ai_commentary.json"),
    ("index_ai.hf_learning", "HF_DIR", "hf"),
    ("index_ai.notify", "_stamp_path()", ".notify_seen.json"),
]
SHARED = [
    ("index_ai.strategies.futures.paper", "_ATR_PATH", "stock_atr.json"),
]


def test_default_home_is_unchanged():
    assert_default_unchanged(MOVED, SHARED)


def test_tenant_constants_inside_home(tmp_path):
    assert_inside_home(tmp_path, MOVED, SHARED)


def test_brain_reads_the_subscribers_own_futures_journal(tmp_path):
    home = tmp_path / "t2"
    home.mkdir()
    row = {"instrument": "NIFTY", "pnl": 120.0, "closed_at": "2026-10-15T11:00:00+05:30"}
    (home / "futures_journal.jsonl").write_text(json.dumps(row) + "\n", encoding="utf-8")
    r = run(
        home,
        """
        from index_ai import learning
        from index_ai.brain import store
        learning.init_db()
        result = {"pairs": [[src, t.get("instrument")] for t, src, _ in store.iter_trades()]}
        """,
    )
    assert r["pairs"].count(["futures", "NIFTY"]) == 1
