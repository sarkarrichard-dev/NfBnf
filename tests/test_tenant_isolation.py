"""Two real subscriber processes, side by side, never see each other's settings.

Each "tenant" is a separate Python process with its own TENANT_HOME (see
tests/_tenant_worker.py). Snippets must never import index_ai.server, and no Telegram
variable is set anywhere.
"""

from __future__ import annotations

import json
from pathlib import Path

from _tenant_worker import finish, start

_TENANT_2 = """
    import os, pathlib
    from index_ai import config, learning, tenant, trade_lots
    learning.init_db()
    trade_lots.set_lots_per_trade(2)
    config.update_env_values({"CRYPTO_MARGIN_PER_POSITION_USD": "40"})
    tenant.set_paused(True)
    learning.record_trade(mode="PAPER", instrument="NIFTY", action="BUY_CE",
                          confidence=0.7, option={}, signal={}, status="OPEN")
    pathlib.Path(os.environ["BARRIER"]).write_text("done")
    result = {
        "status": tenant.status(),
        "db": str(config.DB_PATH),
        "env_path": str(config.ENV_PATH),
        "env_text": config.ENV_PATH.read_text(encoding="utf-8"),
        "rows": len(learning.recent_trades(50)),
    }
"""

_TENANT_3 = """
    import os, pathlib, time
    barrier = pathlib.Path(os.environ["BARRIER"])
    deadline = time.time() + 60
    while not barrier.exists():
        if time.time() > deadline:
            raise RuntimeError("tenant 2 never wrote the barrier file")
        time.sleep(0.1)
    from index_ai import config, learning, tenant
    learning.init_db()
    config.update_env_values({"CRYPTO_MARGIN_PER_POSITION_USD": "100"})
    result = {
        "status": tenant.status(),
        "db": str(config.DB_PATH),
        "env_path": str(config.ENV_PATH),
        "env_text": config.ENV_PATH.read_text(encoding="utf-8"),
        "rows": len(learning.recent_trades(50)),
    }
"""


def _home(tmp_path: Path, name: str, tenant_id: str, lots: int, margin: float) -> Path:
    home = tmp_path / name
    home.mkdir()
    (home / "tenant.json").write_text(
        json.dumps({"tenant_id": tenant_id, "max_lots": lots, "max_margin_usd": margin}),
        encoding="utf-8",
    )
    return home


def test_two_homes_keep_their_own_settings(tmp_path):
    t2 = _home(tmp_path, "t2", "tenant-2", 2, 40)
    t3 = _home(tmp_path, "t3", "tenant-3", 5, 100)
    barrier = tmp_path / "t2.done"

    # both processes are running before either is finished
    p2 = start(t2, _TENANT_2, BARRIER=str(barrier), LOTS_PER_TRADE="")
    p3 = start(t3, _TENANT_3, BARRIER=str(barrier), LOTS_PER_TRADE="")
    r2, r3 = finish(p2), finish(p3)

    s2, s3 = r2["status"], r3["status"]
    assert s2["tenant_id"] == "tenant-2" and s2["own_home"] is True
    assert s2["paused"] is True and s2["lots_per_trade"] == 2
    assert s2["limits"] == {"max_lots": 2, "max_margin_usd": 40.0, "problem": None}
    assert r2["rows"] == 1
    assert "CRYPTO_MARGIN_PER_POSITION_USD=40" in r2["env_text"]
    assert "=100" not in r2["env_text"]

    assert s3["tenant_id"] == "tenant-3" and s3["paused"] is False
    assert s3["lots_per_trade"] == 1
    assert s3["limits"] == {"max_lots": 5, "max_margin_usd": 100.0, "problem": None}
    assert r3["rows"] == 0
    assert "CRYPTO_MARGIN_PER_POSITION_USD=100" in r3["env_text"]
    assert "=40" not in r3["env_text"]

    for r, home in ((r2, t2), (r3, t3)):
        assert Path(r["db"]).resolve() == (home / "trade_memory.sqlite").resolve()
        assert Path(r["env_path"]).resolve() == (home / ".env").resolve()
    assert (t2 / "pause.json").exists()
    assert not (t3 / "pause.json").exists()


_ROUTE_SNIPPET = """
    import os
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from index_ai import tenant, tenant_api
    if os.environ.get("PAUSE_IT") == "yes":
        tenant.set_paused(True)
    app = FastAPI()
    app.include_router(tenant_api.router)
    body = TestClient(app).get("/api/tenant/status").json()
    result = {"body": body, "direct": tenant.status()}
"""


def test_status_route_answers_for_its_own_home(tmp_path):
    t2 = _home(tmp_path, "t2", "tenant-2", 2, 40)
    t3 = _home(tmp_path, "t3", "tenant-3", 5, 100)
    p2 = start(t2, _ROUTE_SNIPPET, PAUSE_IT="yes", LOTS_PER_TRADE="")
    p3 = start(t3, _ROUTE_SNIPPET, PAUSE_IT="no", LOTS_PER_TRADE="")
    r2, r3 = finish(p2), finish(p3)
    assert r2["body"]["tenant_id"] == "tenant-2" and r2["body"]["paused"] is True
    assert r3["body"]["tenant_id"] == "tenant-3" and r3["body"]["paused"] is False
    assert r2["body"] == r2["direct"] and r3["body"] == r3["direct"]
