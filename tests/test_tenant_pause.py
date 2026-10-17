"""Pause my trading (ISOL-03): a subscriber's own switch stops NEW automated entries only.

Open positions keep their stops and exits; the manual Close buttons are untouched.
No test here sets a Telegram variable, touches the real memory/ folder, or consults a
real clock.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import textwrap
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from _tenant_worker import REPO, finish, start
from index_ai import scanner, tenant, tenant_api

PAUSE_URL = "/api/tenant/pause"


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(tenant_api.router)
    return TestClient(app)  # never as a context manager


# --------------------------------------------------------------------------- endpoint


def test_pause_endpoint_is_absolute():
    c = _client()
    for _ in range(2):  # repeating the same value never toggles
        r = c.post(PAUSE_URL, json={"paused": True})
        assert r.status_code == 200 and r.json()["paused"] is True
        assert json.loads(tenant.PAUSE_PATH.read_text())["paused"] is True
    r = c.post(PAUSE_URL, json={"paused": False})
    assert r.status_code == 200 and r.json()["paused"] is False
    assert json.loads(tenant.PAUSE_PATH.read_text())["paused"] is False


@pytest.mark.parametrize(
    "raw",
    [
        "[]",
        '"x"',
        "{}",
        '{"paused": "yes"}',
        '{"paused": 1}',
        '{"toggle": true}',
        "not json",
    ],
)
def test_pause_endpoint_refuses_junk_with_400(raw):
    r = _client().post(PAUSE_URL, content=raw, headers={"content-type": "application/json"})
    assert r.status_code == 400
    assert r.json()["detail"] == "Send paused as true or false."
    assert not tenant.PAUSE_PATH.exists()  # junk never changes the switch


# --------------------------------------------------------------------------- India lane


def _drive_india(monkeypatch):
    """Run scanner._scan_index once with everything outside the gate stubbed. Returns
    (events logged, exits awaited, session checks reached)."""
    from index_ai import market_clock

    events: list[tuple[str, dict]] = []
    exits: list[str] = []
    session_checks: list[object] = []

    signal = {"action": "BUY_CE", "confidence": 80}
    plan = {"allowed": True, "mode": "PAPER", "reason": "ok"}
    result = {
        "signal": signal,
        "buy_signal": signal,
        "sell_signal": {},
        "plan": plan,
        "opportunities": [{"lane": "buy", "signal": signal, "option": {}, "plan": plan}],
    }

    async def _exits(*a, **k):
        exits.append("exits")

    def _session(ts):
        session_checks.append(ts)
        return False  # stop right after the check: nothing below it runs

    monkeypatch.setattr(scanner, "plan_instrument", lambda **kw: result)
    monkeypatch.setattr(scanner, "_apply_strategy_exits_for_index", _exits)
    monkeypatch.setattr(scanner, "_log", lambda event, **kw: events.append((event, kw)))
    monkeypatch.setattr(market_clock, "is_entry_session_timestamp", _session)
    cfg = SimpleNamespace(risk=SimpleNamespace(trading_mode="PAPER"))
    asyncio.run(scanner._scan_index(None, cfg, "NIFTY"))
    return events, exits, session_checks


def test_india_scan_skips_new_entries_when_paused(monkeypatch):
    tenant.set_paused(True)
    events, exits, checks = _drive_india(monkeypatch)
    assert exits == ["exits"]  # open trades were looked after first
    name, fields = events[-1]
    assert name == "skip_paused" and fields["reason"] == "paused by you"
    assert checks == []  # nothing past the pause was reached


def test_india_scan_not_paused_reaches_the_session_check(monkeypatch):
    events, exits, checks = _drive_india(monkeypatch)
    assert exits == ["exits"]
    assert all(name != "skip_paused" for name, _ in events)
    assert len(checks) == 1


def test_india_scan_with_a_corrupt_pause_file_holds_new_entries(monkeypatch):
    tenant.PAUSE_PATH.write_text("{not json", encoding="utf-8")
    events, exits, checks = _drive_india(monkeypatch)
    assert exits == ["exits"]
    assert events[-1][0] == "skip_paused"
    assert checks == []


def test_skip_paused_is_a_recorded_decision():
    assert "skip_paused" in scanner._DECISION_EVENTS


# --------------------------------------------------------------------------- per subscriber


def test_pause_is_per_subscriber_and_survives_restart(tmp_path):
    t2, t3 = tmp_path / "t2", tmp_path / "t3"
    t2.mkdir()
    t3.mkdir()
    post = """
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from index_ai import tenant_api
        app = FastAPI()
        app.include_router(tenant_api.router)
        r = TestClient(app).post("/api/tenant/pause", json={"paused": True})
        result = {"code": r.status_code, "paused": r.json()["paused"]}
    """
    read = """
        from index_ai import tenant
        result = {"paused": tenant.paused(), "paused_at": tenant.status()["paused_at"]}
    """
    a = finish(start(t2, post))
    assert a == {"code": 200, "paused": True}
    b, c = start(t2, read), start(t3, read)  # a brand-new t2 process, and t3 side by side
    b, c = finish(b), finish(c)
    assert b["paused"] is True and b["paused_at"]
    assert c["paused"] is False and c["paused_at"] is None
    assert (t2 / "pause.json").is_file() and not (t3 / "pause.json").exists()


# --------------------------------------------------------------------------- password gate


def _server_run(code: str, home, **env: str) -> subprocess.CompletedProcess:
    """A throwaway process that imports the real server (like tests/test_dashboard_password.py)."""
    full = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("TELEGRAM_", "TENANT_")) and k != "DASHBOARD_PASSWORD"
    }
    full.update(PYTEST_CURRENT_TEST="subprocess", TENANT_HOME=str(home), PYTHONIOENCODING="utf-8")
    full.update(env)
    return subprocess.run(
        [sys.executable, "-c", textwrap.dedent(code)],
        cwd=REPO,
        env=full,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=180,
    )


def test_subscriber_instance_without_a_password_refuses_to_start(tmp_path):
    home = tmp_path / "t2"
    home.mkdir()
    r = _server_run("import index_ai.server", home)
    assert r.returncode != 0 and "DASHBOARD_PASSWORD" in r.stderr


def test_pause_routes_need_the_dashboard_password(tmp_path):
    home = tmp_path / "t2"
    home.mkdir()
    r = _server_run(
        """
        from fastapi.testclient import TestClient
        from index_ai.server import app
        c = TestClient(app)
        assert c.get("/api/tenant/status").status_code == 401
        assert c.post("/api/tenant/pause", json={"paused": True}).status_code == 401
        ok = c.get("/api/tenant/status", auth=("x", "correct-horse-battery"))
        assert ok.status_code == 200, ok.status_code
        print("ok")
        """,
        home,
        DASHBOARD_PASSWORD="correct-horse-battery",
        ALLOWED_HOSTS="testserver",
    )
    assert r.returncode == 0, r.stderr[-2000:]
    assert not (home / "pause.json").exists()  # the unauthenticated POST changed nothing


# --------------------------------------------------------------------------- futures / commodities lanes


def _two_session_frame():
    """~33 hours of 5m bars: always two dated sessions, no real clock involved."""
    import numpy as np
    import pandas as pd

    n = 400
    c = 6000.0 + np.linspace(0, 40, n)
    return pd.DataFrame(
        {
            "datetime": pd.date_range("2026-10-13 09:00", periods=n, freq="5min"),
            "open": c,
            "high": c + 2,
            "low": c - 2,
            "close": c,
            "volume": [50.0] * n,
        }
    )


def _journal_rows(path) -> list[str]:
    return path.read_text().splitlines() if path.exists() else []


def _futures_lane(tmp_path, monkeypatch):
    from datetime import datetime

    from index_ai.strategies.futures import paper
    from index_ai.strategies.futures.engine import LONG, TrendRead

    frame = _two_session_frame()
    monkeypatch.setattr(paper, "STATE_PATH", tmp_path / "s.json")
    monkeypatch.setattr(paper, "JOURNAL_PATH", tmp_path / "j.jsonl")
    monkeypatch.setattr(paper, "_fetch", lambda client, key, interval, days=6: frame)
    # a fixed Wednesday 10:30 IST: inside the entry window whatever day the test runs
    monkeypatch.setattr(paper, "now_ist", lambda: datetime(2026, 10, 14, 10, 30))
    price = float(frame["close"].iloc[-1])
    monkeypatch.setattr(
        paper, "trend_read", lambda *a, **k: TrendRead(LONG, price, 1, 1, 1, price - 10, "forced")
    )
    monkeypatch.setattr(paper, "entry_trigger", lambda *a, **k: (True, "test"))
    monkeypatch.setattr(paper, "_brain_check", lambda *a, **k: {"allowed": True, "reason": "test"})
    return paper


def test_futures_paused_blocks_entry_but_exits_still_run(tmp_path, monkeypatch):
    paper = _futures_lane(tmp_path, monkeypatch)

    tenant.set_paused(False)  # control: the same setup opens a position when not paused
    out = paper.tick(object(), "NIFTY", {})
    assert out["event"] == "entry"

    tenant.set_paused(True)
    out = paper.tick(object(), "NIFTY", {})
    assert out.get("reason") == "paused by you" and "position" not in out

    # an already-open position is still managed while paused
    monkeypatch.setattr(paper, "update_price_trail", lambda *a, **k: True)
    pos = {"dir": "LONG", "entry": 24000.0, "entry_time": "t0", "peak": 24000.0, "stop": 23950.0}
    state = {"NIFTY": {"position": pos}}
    out = paper.tick(object(), "NIFTY", state)
    assert out["event"] == "exit"
    assert state["NIFTY"]["position"] is None
    assert len(_journal_rows(tmp_path / "j.jsonl")) == 1


def test_commodities_paused_blocks_entry_but_exits_still_run(tmp_path, monkeypatch):
    from commodities import lanes
    from commodities.instruments import BY_KEY
    from index_ai import notify
    from index_ai.strategies.futures.engine import LONG, TrendRead

    frame = _two_session_frame()
    price = float(frame["close"].iloc[-1])
    monkeypatch.setattr(lanes, "STATE_PATH", tmp_path / "s.json")
    monkeypatch.setattr(lanes, "JOURNAL_PATH", tmp_path / "j.jsonl")
    monkeypatch.setattr(lanes, "_fetch", lambda client, spec, sid, interval: frame)
    monkeypatch.setattr(lanes, "atr_scaled_spec", lambda spec, sid, client: spec)
    monkeypatch.setattr(
        lanes, "trend_read", lambda *a, **k: TrendRead(LONG, price, 1, 1, 1, price - 10, "forced")
    )
    monkeypatch.setattr(lanes, "entry_trigger", lambda *a, **k: (True, "forced"))
    monkeypatch.setattr(lanes, "entries_open", lambda *a, **k: True)
    monkeypatch.setattr(lanes, "past_squareoff", lambda *a, **k: False)
    monkeypatch.setattr(notify, "send", lambda *a, **k: None)  # nothing real is ever sent
    spec, s = BY_KEY["GOLDM"], lanes.commodity_settings()

    tenant.set_paused(False)  # control
    ev = lanes.tick(object(), spec, 1, s, {}, 0)
    assert ev["event"] == "entry"

    tenant.set_paused(True)
    ev = lanes.tick(object(), spec, 1, s, {}, 0)
    assert ev.get("reason") == "paused by you" and "position" not in ev

    monkeypatch.setattr(lanes, "_manage", lambda *a, **k: "stop")
    pos = {
        "instrument": "GOLDM",
        "dir": "LONG",
        "entry": price,
        "entry_time": "t0",
        "day": "2026-10-14",
        "peak": price,
        "stop": price - 20,
    }
    state = {"GOLDM": {"position": pos}}
    ev = lanes.tick(object(), spec, 1, s, state, 1)
    assert ev["event"] == "exit"
    assert state["GOLDM"]["position"] is None
    assert len(_journal_rows(tmp_path / "j.jsonl")) == 1
