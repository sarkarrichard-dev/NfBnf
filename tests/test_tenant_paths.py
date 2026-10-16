"""Every per-subscriber path is listed in the MOVED table and checked both ways: exactly
today's path when TENANT_HOME is unset, inside the subscriber's folder when it is set.
SHARED paths (market data) must stay in the shared memory folder either way.

The later leak guard (plan 05-04) catches anything new that is not classified.
"""

from __future__ import annotations

import subprocess
import sys

from _tenant_worker import REPO, assert_default_unchanged, assert_inside_home, run, tenant_env

# (module, attribute, path relative to the home; "" = the folder itself)
MOVED = [
    ("index_ai.config", "ENV_PATH", ".env"),
    ("index_ai.config", "DB_PATH", "trade_memory.sqlite"),
    ("index_ai.config", "TENANT_DIR", ""),
    ("index_ai.learning", "DB_PATH", "trade_memory.sqlite"),
    ("index_ai.tenant", "TENANT_FILE", "tenant.json"),
    ("index_ai.tenant", "PAUSE_PATH", "pause.json"),
]
SHARED = [
    ("index_ai.config", "MEMORY_DIR", ""),
    ("index_ai.market_log", "DB_PATH", "market_log.sqlite"),
    ("index_ai.market_context.spread_calib", "SAMPLES_PATH", "spread_samples.jsonl"),
]


def test_default_home_is_unchanged():
    assert_default_unchanged(MOVED, SHARED)
    r = run(
        None,
        """
        from index_ai import config
        result = {"ro": config.SHARED_READ_ONLY, "same": config.TENANT_DIR == config.MEMORY_DIR}
        """,
    )
    assert r == {"ro": False, "same": True}


def test_tenant_constants_inside_home(tmp_path):
    assert_inside_home(tmp_path, MOVED, SHARED)
    home = tmp_path / "t2"
    r = run(home, "from index_ai import config\nresult = {'ro': config.SHARED_READ_ONLY}")
    assert r == {"ro": True}


def test_tenant_home_must_be_its_own_existing_folder(tmp_path):
    for bad in (REPO / "memory", REPO / "memory" / "anything", REPO, tmp_path / "missing"):
        p = subprocess.Popen(
            [sys.executable, "-c", "import index_ai.config"],
            cwd=REPO,
            env=tenant_env(bad),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        _, err = p.communicate(timeout=120)
        assert p.returncode != 0 and "TENANT_HOME" in err, f"{bad}: {err[-500:]}"
