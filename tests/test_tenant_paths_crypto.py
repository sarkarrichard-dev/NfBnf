"""Account files, commodities, crypto and the server log (plan 05-03): exactly today's path
when TENANT_HOME is unset, inside the subscriber's folder when it is set. SHARED stays in
the shared memory folder either way. Probes run in fresh processes (tests/_tenant_worker.py).
"""

from __future__ import annotations

import subprocess
import sys
import textwrap
import time

from _tenant_worker import REPO, assert_default_unchanged, assert_inside_home, tenant_env

# (module, attribute, path relative to the home; "" = the folder itself)
MOVED = [
    ("index_ai.single_instance", "_LOCK_PATH", ".server.lock"),
    ("index_ai.dhan_auth", "_OAUTH_STATE_PATH", "dhan_oauth_state.json"),
    ("index_ai.token_scheduler", "_STATE_PATH", "dhan_token_schedule.json"),
    ("commodities.lanes", "STATE_PATH", "commodity_state.json"),
    ("commodities.lanes", "JOURNAL_PATH", "commodity_journal.jsonl"),
    ("crypto.config", "CRYPTO_MEMORY", ""),
    ("crypto.journal", "STATE_PATH", "crypto_state.json"),
    ("crypto.journal", "JOURNAL_PATH", "crypto_journal.jsonl"),
    ("crypto.journal", "BLOCKED_PATH", "crypto_blocked.jsonl"),
    ("crypto.day_review", "CACHE_PATH", "crypto_day_review.json"),
    ("crypto.ml.model", "MODEL_DIR", "models"),
    ("crypto.ml.optimize", "_PARAMS_PATH", "crypto_strategy_params.json"),
]
SHARED = [
    ("commodities.instruments", "UNIVERSE_META_PATH", "commodity_universe.json"),
    ("crypto.config", "CRYPTO_SHARED", ""),
    ("crypto.candle_cache", "CACHE_ROOT", "crypto_candles"),
    ("crypto.charges", "_SAMPLES_PATH", "crypto_spread_samples.jsonl"),
    ("crypto.charges", "_FUNDING_SAMPLES_PATH", "crypto_funding_samples.jsonl"),
    ("crypto.delta.products", "_CACHE_PATH", "crypto_products.json"),
]


def test_default_home_is_unchanged():
    assert_default_unchanged(MOVED, SHARED)


def test_tenant_constants_inside_home(tmp_path):
    assert_inside_home(tmp_path, MOVED, SHARED)


_HOLD = """
import sys, time, pathlib
from index_ai.single_instance import acquire_or_exit
acquire_or_exit()
pathlib.Path(sys.argv[1]).write_text("ready")
end = time.time() + 60
while time.time() < end and not pathlib.Path(sys.argv[2]).exists():
    time.sleep(0.1)
"""
_TRY = "from index_ai.single_instance import acquire_or_exit; acquire_or_exit()"


def _child(home, code, *args):
    # PYTEST_CURRENT_TEST is dropped so acquire_or_exit really takes the lock. Safe: the home
    # is a tmp folder, so the only .env the child could load is the empty one in that folder.
    env = tenant_env(home, PYTHONIOENCODING="utf-8")
    env.pop("PYTEST_CURRENT_TEST")
    return subprocess.Popen(
        [sys.executable, "-c", textwrap.dedent(code), *map(str, args)],
        cwd=REPO,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )


def test_two_subscribers_can_start_on_one_checkout(tmp_path):
    t2, t3 = tmp_path / "t2", tmp_path / "t3"
    t2.mkdir()
    t3.mkdir()
    ready, release = tmp_path / "ready", tmp_path / "release"
    a = _child(t2, _HOLD, ready, release)
    try:
        deadline = time.time() + 120
        while not ready.exists():
            assert a.poll() is None, a.communicate()[1][-2000:]
            assert time.time() < deadline, "first subscriber never took its lock"
            time.sleep(0.2)
        b = _child(t3, _TRY)
        c = _child(t2, _TRY)
        b_err = b.communicate(timeout=120)[1]
        _, c_err = c.communicate(timeout=120)
        assert b.returncode == 0, b_err[-2000:]
        assert c.returncode != 0 and "already running" in c_err, c_err[-2000:]
    finally:
        release.write_text("go")
    a.communicate(timeout=120)
    assert a.returncode == 0
    assert (t2 / ".server.lock").exists() and (t3 / ".server.lock").exists()
