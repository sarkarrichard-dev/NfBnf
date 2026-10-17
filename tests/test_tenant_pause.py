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
