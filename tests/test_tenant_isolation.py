"""Two real subscriber processes, side by side, never see each other's settings.

Each "tenant" is a separate Python process with its own TENANT_HOME (see
tests/_tenant_worker.py). Snippets never import the dashboard server module, and no Telegram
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


# D-06 / ISOL-01: one subscriber's stopped day never reaches another. Risk state and both kill
# switches are recomputed from each instance's own journals, so separate journals are the proof.
# No broker client is built, no order function is called, ALLOW_LIVE_TRADING stays "false", and
# each child silences Telegram itself.
_KILL_COMMON = """
    import os, pathlib
    from index_ai import config, learning, notify, risk_manager, trade_lots
    notify.send = lambda *a, **k: None
    notify.alert = lambda *a, **k: None
    from crypto import executor, journal
    from index_ai.risk import kill_switch_state
    learning.init_db()
    trade_lots.set_lots_per_trade(1)  # daily budget 9,000 rupees
"""

_KILL_READ = """
    env_path = config.ENV_PATH
    result = {
        "day": risk_manager.account_day(),
        "kill": kill_switch_state(config.settings().risk),
        "crypto_kill": list(executor.kill_switch()),
        "gate": list(executor.live_gate()),
        "env_text": env_path.read_text(encoding="utf-8") if env_path.exists() else "",
        "india_rows": len(learning.recent_trades(50)),
        "crypto_rows": len(journal.recent(500)),
    }
"""

_KILL_TENANT_2 = (
    _KILL_COMMON
    + """
    from datetime import datetime, timezone
    from index_ai.market_clock import now_ist
    trade_id = learning.record_trade(mode="LIVE", instrument="NIFTY", action="SELL_CE",
                                     confidence=0.7, option={}, signal={}, status="LIVE_TRADED")
    with learning.connect() as db:  # a losing India live trade, stamped with today's IST time
        db.execute("UPDATE trades SET pnl = ?, status = ?, created_at = ? WHERE id = ?",
                   (-6000.0, "CLOSED", now_ist().isoformat(), trade_id))
    now = datetime.now(timezone.utc)
    journal.journal({"mode": "live", "strategy": "cpr_trend", "asset": "BTCUSD",
                     "pnl_usd": -40.0, "closed_at": now.isoformat(), "day": now.date().isoformat()})
"""
    + _KILL_READ
    + """
    pathlib.Path(os.environ["BARRIER"]).write_text("done")
"""
)

_KILL_TENANT_3 = (
    """
    import os, pathlib, time
    barrier = pathlib.Path(os.environ["BARRIER"])
    deadline = time.time() + 60
    while not barrier.exists():
        if time.time() > deadline:
            raise RuntimeError("tenant 2 never wrote the barrier file")
        time.sleep(0.1)
"""
    + _KILL_COMMON
    + _KILL_READ
)

_LIVE_ENV = {
    "TRADING_MODE": "LIVE",
    "ALLOW_LIVE_TRADING": "false",
    "CRYPTO_TRADING_MODE": "LIVE",
    "CRYPTO_ALLOW_LIVE": "true",
    "DELTA_API_KEY": "test-key",
    "DELTA_API_SECRET": "test-secret",
    "CRYPTO_USDINR": "88",
    "LOTS_PER_TRADE": "",
    "PYTHONIOENCODING": "utf-8",  # the kill-switch log line has a dash; keep the console codepage out
}


def test_kill_switch_trip_never_crosses(tmp_path):
    t2 = _home(tmp_path, "t2", "tenant-2", 2, 50)
    t3 = _home(tmp_path, "t3", "tenant-3", 2, 50)
    barrier = tmp_path / "t2.done"

    p2 = start(t2, _KILL_TENANT_2, BARRIER=str(barrier), **_LIVE_ENV)
    p3 = start(t3, _KILL_TENANT_3, BARRIER=str(barrier), **_LIVE_ENV)
    r2, r3 = finish(p2), finish(p3)

    # tenant 2: -6,000 India + (-40 USD x 88 = -3,520) crypto = 9,520 >= the 9,000 budget
    assert r2["day"]["state"] == "STOPPED"
    assert r2["kill"]["active"] is True
    tripped, why = r2["crypto_kill"]
    assert tripped is True and "India + crypto" in why
    allowed, reason = r2["gate"]
    assert allowed is False and reason.startswith("kill switch")
    assert "CRYPTO_ALLOW_LIVE=false" in r2["env_text"]
    assert (t2 / "crypto_journal.jsonl").exists()

    # tenant 3 read after tenant 2 had written everything, and saw none of it
    assert r3["day"]["state"] == "NORMAL" and r3["day"]["lost_rupees"] == 0
    assert r3["kill"]["active"] is False
    assert r3["crypto_kill"] == [False, ""]
    assert r3["gate"] == [True, ""]
    assert r3["india_rows"] == 0 and r3["crypto_rows"] == 0
    assert "CRYPTO_ALLOW_LIVE=false" not in r3["env_text"]
    assert not (t3 / "crypto_journal.jsonl").exists()


# D-06 headline: two subscribers side by side, every Phase 5 mechanism at once. Both hammer their
# own size settings from eight threads while tenant 2 then loses its day, trips both kill
# switches (which disarms its .env) and pauses; tenant 3 reads afterwards and must see none of
# it; a brand-new tenant 2 process must still see its pause and its stopped notice.
_SIDE_COMMON = """
    import os, pathlib, random, threading, time
    from dotenv import dotenv_values
    from index_ai import config, learning, notify, risk_manager, tenant, trade_lots
    notify.send = lambda *a, **k: None
    notify.alert = lambda *a, **k: None
    from crypto import executor, journal
    from crypto.ml import gate as ml_gate
    from index_ai.risk import kill_switch_state
    from index_ai.trade_lots import LotsAboveLimit, get_lots_per_trade, set_lots_per_trade
    learning.init_db()
"""

_SIDE_READ = """
    def read_state():
        st = tenant.status()
        with learning.connect() as db:
            integrity = db.execute("PRAGMA integrity_check").fetchone()[0]
        return {
            "day": risk_manager.account_day(),
            "kill": kill_switch_state(config.settings().risk),
            "crypto_kill": list(executor.kill_switch()),
            "gate": list(executor.live_gate()),
            "env": dict(dotenv_values(config.ENV_PATH)) if config.ENV_PATH.exists() else {},
            "india_rows": len(learning.recent_trades(50)),
            "crypto_rows": len(journal.recent(500)),
            "paused": tenant.paused(),
            "exposure_level": st["exposure"]["level"],
            "notice_levels": [n["level"] for n in st["notices"]],
            "lots": get_lots_per_trade(),
            "integrity": integrity,
            "ml_gate": ml_gate.check({"features": {"asset": "BTCUSD"}})["allowed"],
        }
"""

_SIDE_STORM = """
    NAME, OVER = os.environ["T_NAME"], int(os.environ["T_OVER"])
    LOTS = [int(x) for x in os.environ["T_LOTS"].split(",")]
    MARGINS = os.environ["T_MARGINS"].split(",")
    config.update_env_values({"SENTINEL": NAME})
    stats = {"attempts": 0, "refusals": 0}
    errors = []
    guard = threading.Lock()

    def work(seed):
        rng = random.Random(seed)
        for _ in range(20):
            try:
                if rng.random() < 0.2:
                    with guard:
                        stats["attempts"] += 1
                    try:
                        set_lots_per_trade(OVER)
                    except LotsAboveLimit:
                        with guard:
                            stats["refusals"] += 1
                else:
                    set_lots_per_trade(rng.choice(LOTS))
                    config.update_env_values(
                        {"CRYPTO_MARGIN_PER_POSITION_USD": rng.choice(MARGINS)}
                    )
            except Exception as exc:
                with guard:
                    errors.append(repr(exc))

    threads = [threading.Thread(target=work, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    storm = {"attempts": stats["attempts"], "refusals": stats["refusals"], "errors": errors}
"""

_SIDE_TENANT_2 = (
    _SIDE_COMMON
    + _SIDE_READ
    + _SIDE_STORM
    + """
    from index_ai.market_clock import now_ist
    from datetime import datetime, timezone
    set_lots_per_trade(1)  # the day's limit is exactly 9,000 rupees whatever the storm left
    trade_id = learning.record_trade(mode="LIVE", instrument="NIFTY", action="SELL_CE",
                                     confidence=0.7, option={}, signal={}, status="LIVE_TRADED")
    with learning.connect() as db:
        db.execute("UPDATE trades SET pnl = ?, status = ?, created_at = ? WHERE id = ?",
                   (-6000.0, "CLOSED", now_ist().isoformat(), trade_id))
    now = datetime.now(timezone.utc)
    journal.journal({"mode": "live", "strategy": "cpr_trend", "asset": "BTCUSD",
                     "pnl_usd": -40.0, "closed_at": now.isoformat(), "day": now.date().isoformat()})
    tenant.set_paused(True)
    result = {**read_state(), **storm}  # read_state() also calls live_gate(), which trips and disarms
    pathlib.Path(os.environ["BARRIER"]).write_text("done")
"""
)

_SIDE_TENANT_3 = (
    _SIDE_COMMON
    + _SIDE_READ
    + _SIDE_STORM
    + """
    barrier = pathlib.Path(os.environ["BARRIER"])
    deadline = time.time() + 120
    while not barrier.exists():
        if time.time() > deadline:
            raise RuntimeError("tenant 2 never wrote the barrier file")
        time.sleep(0.1)
    result = {**read_state(), **storm}
"""
)

_SIDE_RESTART = _SIDE_COMMON + _SIDE_READ + "\n    result = read_state()\n"


def test_two_subscribers_side_by_side(tmp_path):
    t2 = _home(tmp_path, "t2", "tenant-2", 2, 40)
    t3 = _home(tmp_path, "t3", "tenant-3", 4, 80)
    barrier = tmp_path / "t2.done"
    env = dict(_LIVE_ENV, CRYPTO_ML_GATE="true", BARRIER=str(barrier))

    # both are running before either finishes; B waits for A's barrier only after its own storm
    p2 = start(t2, _SIDE_TENANT_2, T_NAME="tenant-2", T_OVER="3", T_LOTS="1,2", T_MARGINS="30,40", **env)
    p3 = start(t3, _SIDE_TENANT_3, T_NAME="tenant-3", T_OVER="5", T_LOTS="3,4", T_MARGINS="70,80", **env)
    a, b = finish(p2), finish(p3)
    c = finish(start(t2, _SIDE_RESTART, **env))  # a brand-new tenant 2 process

    # tenant 2: its own stopped day, tripped switches, disarmed .env, pause, size, journal
    assert a["day"]["state"] == "STOPPED" and a["kill"]["active"] is True
    tripped, why = a["crypto_kill"]
    assert tripped is True and "India + crypto" in why
    allowed, reason = a["gate"]
    assert allowed is False and reason.startswith("kill switch")
    assert a["env"]["CRYPTO_ALLOW_LIVE"] == "false" and a["env"]["SENTINEL"] == "tenant-2"
    assert a["env"]["CRYPTO_MARGIN_PER_POSITION_USD"] in ("30", "40")
    assert a["paused"] is True and a["lots"] == 1
    assert a["india_rows"] == 1 and a["crypto_rows"] == 1
    assert a["errors"] == [] and a["attempts"] > 0 and a["refusals"] == a["attempts"]
    assert a["integrity"] == "ok"

    # tenant 3 read after tenant 2 had written everything, and saw none of it
    assert b["day"]["state"] == "NORMAL" and b["day"]["lost_rupees"] == 0
    assert b["kill"]["active"] is False and b["crypto_kill"] == [False, ""]
    assert b["gate"] == [True, ""]
    assert b["paused"] is False and b["exposure_level"] == "normal"
    assert "paused" not in b["notice_levels"] and "stopped" not in b["notice_levels"]
    assert b["india_rows"] == 0 and b["crypto_rows"] == 0
    assert b["lots"] in (3, 4)
    assert b["env"]["CRYPTO_MARGIN_PER_POSITION_USD"] in ("70", "80")
    assert b["env"]["SENTINEL"] == "tenant-3" and "CRYPTO_ALLOW_LIVE" not in b["env"]
    assert b["errors"] == [] and b["attempts"] > 0 and b["refusals"] == b["attempts"]
    assert b["integrity"] == "ok"
    assert b["ml_gate"] is True  # a fresh subscriber has no model: the crypto ML gate lets it through

    # neither .env holds the other's values
    assert a["env"]["CRYPTO_MARGIN_PER_POSITION_USD"] not in ("70", "80")
    assert b["env"]["CRYPTO_MARGIN_PER_POSITION_USD"] not in ("30", "40")

    # a fresh tenant 2 process still sees its pause and its stopped day
    assert c["paused"] is True and c["exposure_level"] == "stopped" and c["lots"] == 1
    assert {"paused", "stopped"} <= set(c["notice_levels"])
    assert c["day"]["state"] == "STOPPED" and c["gate"][0] is False
    assert c["env"]["SENTINEL"] == "tenant-2" and c["integrity"] == "ok"
