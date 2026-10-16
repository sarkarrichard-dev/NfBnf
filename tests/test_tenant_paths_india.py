"""India-side per-subscriber paths (plan 05-02): exactly today's path when TENANT_HOME is
unset, inside the subscriber's folder when it is set. SHARED stays in the shared memory
folder either way. Probes run in fresh processes (tests/_tenant_worker.py).
"""

from __future__ import annotations

from _tenant_worker import assert_default_unchanged, assert_inside_home

# (module, attribute, path relative to the home; "" = the folder itself)
MOVED = [
    ("index_ai.strategies.futures.paper", "STATE_PATH", "futures_paper.json"),
    ("index_ai.strategies.futures.paper", "JOURNAL_PATH", "futures_journal.jsonl"),
    ("index_ai.sell_shadow", "STORE", "sell_shadow.json"),
    ("index_ai.daily_ops", "STATE_PATH", "daily_ops.json"),
    ("index_ai.daily_ops", "REPORT_DIR", "daily_reports"),
    ("index_ai.day_review", "CACHE_PATH", "day_review.json"),
]
SHARED = [
    ("index_ai.strategies.futures.paper", "_ATR_PATH", "stock_atr.json"),
]


def test_default_home_is_unchanged():
    assert_default_unchanged(MOVED, SHARED)


def test_tenant_constants_inside_home(tmp_path):
    assert_inside_home(tmp_path, MOVED, SHARED)
