"""Every per-subscriber path is listed in the MOVED table and checked both ways: exactly
today's path when TENANT_HOME is unset, inside the subscriber's folder when it is set.
SHARED paths (market data) must stay in the shared memory folder either way.

The later leak guard (plan 05-04) catches anything new that is not classified.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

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


# --- the permanent leak guard (plan 05-04) -------------------------------------------------
# Amended D-01: market data stays in the shared memory/ folder, in two groups.
#   READ_ONLY_LOGS  - the big single-writer logs. Read-only in a subscriber instance, enforced
#                     in code by SHARED_READ_ONLY (see WRITE_GATES for each writer's file).
#   REFRESHABLE_CACHES - small idempotent public-data caches any instance may refresh until the
#                     AWS shared-data service exists. linkmap's outlook.sqlite is one in
#                     principle, but its LLM-driven writer is refused in a subscriber instance.
# A path that is neither belongs in the subscriber's own home (TENANT_DIR), never the shared folder.
READ_ONLY_LOGS = {
    "market_log.sqlite",
    "spread_samples.jsonl",
    "spread_skips.json",
    "candles",
    "crypto_candles",
    "crypto_spread_samples.jsonl",
    "crypto_funding_samples.jsonl",
}
REFRESHABLE_CACHES = {
    "market_context.json",
    "oi_snapshots.json",
    "participant_oi.json",
    "vix.json",
    "stock_atr.json",
    "stock_universe.json",
    "commodity_universe.json",
    "crypto_products.json",
    "linkmap",
    "investing",
}
SELF_CHECK_NAMES = {  # names used only by modules' own __main__ self-checks
    "no-such-samples.jsonl",
    "_no_such_spread_samples.jsonl",
    "_no_such_funding_samples.jsonl",
}
SHARED_NAMES = READ_ONLY_LOGS | REFRESHABLE_CACHES | SELF_CHECK_NAMES
WRITE_GATES = {
    "market_log.sqlite": "index_ai/market_log.py",
    "spread_samples.jsonl": "index_ai/daily_ops.py",
    "spread_skips.json": "index_ai/daily_ops.py",
    "candles": "index_ai/candle_cache.py",
    "crypto_candles": "crypto/candle_cache.py",
    "crypto_spread_samples.jsonl": "crypto/charges.py",
    "crypto_funding_samples.jsonl": "crypto/charges.py",
    "linkmap/outlook.sqlite": "investing/outlook/api.py",
}
# The only file allowed to build a shared path with a name that is not on the list above.
SHARED_NAME_EXCEPTION = ("index_ai/cloud_backup.py", "trade_memory.sqlite")
ALLOWED_SHARED_FILES = {
    "index_ai/config.py",
    "index_ai/candle_cache.py",
    "index_ai/cloud_backup.py",
    "index_ai/market_log.py",
    "index_ai/market_context/context.py",
    "index_ai/market_context/oi_flow.py",
    "index_ai/market_context/participant_oi.py",
    "index_ai/market_context/spread_calib.py",
    "index_ai/market_context/vix.py",
    "index_ai/strategies/futures/paper.py",
    "index_ai/strategies/futures/stock_universe.py",
    "index_ai/strategies/options_cpr/viability.py",
    "commodities/instruments.py",
    "crypto/config.py",
    "investing/linkmap/extract.py",
    "investing/linkmap/prices.py",
    "investing/linkmap/validate.py",
    "investing/outlook/store.py",
    "investing/universe.py",
}
_PACKAGES = ("index_ai", "crypto", "commodities", "investing")
_SHARED_EXPR = re.compile(r'(?:MEMORY_DIR|CRYPTO_SHARED)\s*/\s*"([^"]+)"')
_HOME_EXPR = re.compile(r'(?:TENANT_DIR|CRYPTO_MEMORY)\s*/\s*"([^"]+)"')
_IMPORT_STMT = re.compile(
    r"^[ \t]*(?:from[ \t]+\S+[ \t]+import[ \t]*\([^)]*\)|(?:from|import)[ \t][^\n]*)", re.M
)
_FIX = (
    "classify the new file as a read-only log (and gate its writer on SHARED_READ_ONLY) or a "
    "refreshable cache in tests/test_tenant_paths.py, or move it to TENANT_DIR"
)


def _sources():
    for pkg in _PACKAGES:
        for path in sorted((REPO / pkg).rglob("*.py")):
            yield path.relative_to(REPO).as_posix(), path.read_text(encoding="utf-8")


def test_no_unclassified_shared_paths():
    bad: list[str] = []
    mentions: set[str] = set()
    for rel, text in _sources():
        for name in _SHARED_EXPR.findall(text):
            if name not in SHARED_NAMES and (rel, name) != SHARED_NAME_EXCEPTION:
                bad.append(f"{rel} builds a shared path for '{name}' - {_FIX}")
        for name in _HOME_EXPR.findall(text):
            if name in SHARED_NAMES:
                bad.append(f"{rel} puts shared name '{name}' in the subscriber's home")
        if re.search(r"\bMEMORY_DIR\b", _IMPORT_STMT.sub("", text)):
            mentions.add(rel)
    assert not bad, "\n".join(bad)
    assert mentions == ALLOWED_SHARED_FILES, (
        f"files using the shared memory folder changed: new {sorted(mentions - ALLOWED_SHARED_FILES)}, "
        f"gone {sorted(ALLOWED_SHARED_FILES - mentions)} - {_FIX}"
    )


def test_read_only_logs_keep_their_write_gate():
    gated = {k.split("/")[0] for k in WRITE_GATES}
    assert READ_ONLY_LOGS <= gated, f"read-only logs without a write gate: {sorted(READ_ONLY_LOGS - gated)}"
    for name, rel in WRITE_GATES.items():
        text = (REPO / rel).read_text(encoding="utf-8")
        assert "SHARED_READ_ONLY" in text, f"{rel} lost its SHARED_READ_ONLY gate ({name})"


_PATH_SNIPPET = """
    import importlib, json, os
    from pathlib import Path
    result = {"values": [], "errors": []}
    for name in json.loads(os.environ["MODULES"]):
        try:
            m = importlib.import_module(name)
        except Exception as exc:
            result["errors"].append(name + ": " + repr(exc)[:200])
            continue
        for attr, v in vars(m).items():
            if isinstance(v, Path):
                result["values"].append([name, attr, str(v.resolve())])
"""


def test_no_per_subscriber_path_left_in_the_shared_folder(tmp_path):
    home = tmp_path / "t2"
    home.mkdir()
    modules = []
    for rel, text in _sources():
        if rel in {"index_ai/server.py", "index_ai/config.py"}:
            continue
        if re.search(r"\b(TENANT_DIR|MEMORY_DIR|CRYPTO_MEMORY|CRYPTO_SHARED)\b", text):
            modules.append(rel[:-3].replace("/", ".").removesuffix(".__init__"))
    r = run(home, _PATH_SNIPPET, MODULES=json.dumps(modules))
    assert not r["errors"], "modules that would not import in a subscriber instance:\n" + "\n".join(r["errors"])

    memory, here = (REPO / "memory").resolve(), home.resolve()
    inside, bad = 0, []
    for mod, attr, value in r["values"]:
        p = Path(value)
        if p == here or here in p.parents:
            inside += 1
        elif p != memory and memory in p.parents:
            first = p.relative_to(memory).parts[0]
            if first not in SHARED_NAMES:
                bad.append(f"{mod}.{attr} = {p} (shared name '{first}') - {_FIX}")
    assert not bad, "\n".join(bad)
    assert inside >= 25, f"only {inside} module paths sit inside a subscriber's home"
