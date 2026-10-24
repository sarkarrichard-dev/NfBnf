"""Review fixes H1-H3 (2026-10-24): the /api/outcome closing bug, handlers that blocked the
event loop on broker/network/heavy work, and the API with no login of its own.

None of this touches live trading behaviour: the order code, locks and risk gates are untouched.
"""

from __future__ import annotations

import ast
import asyncio
import pathlib
import time
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from index_ai import scanner
from index_ai.learning import connect, record_trade
from index_ai.server import _is_local_host, app

client = TestClient(app)
ROOT = pathlib.Path(__file__).resolve().parent.parent


def _open_trade(**overrides) -> str:
    option = {
        "transaction_type": "BUY",
        "option_type": "CALL",
        "strike": 24000,
        "ltp": 100.0,
        "security_id": 1,
        "segment": "NSE_FNO",
        "quantity": 75,
    }
    kwargs = dict(
        mode="PAPER",
        instrument="NIFTY",
        action="BUY_CALL",
        confidence=0.7,
        option=option,
        signal={"price": 24000.0},
        status="PAPER_RECORDED",
    )
    kwargs.update(overrides)
    return record_trade(**kwargs)


def _pnl(trade_id: str):
    with connect() as db:
        return db.execute("SELECT pnl FROM trades WHERE id = ?", (trade_id,)).fetchone()["pnl"]


def _cfg(ready: bool):
    return SimpleNamespace(
        dhan=SimpleNamespace(ready=ready), risk=SimpleNamespace(trading_mode="LIVE")
    )


# --------------------------------------------------------------------------------------
# H1: a failed broker close must never be recorded as "closed at Rs 0"
# --------------------------------------------------------------------------------------


def test_outcome_leaves_a_live_trade_open_when_the_broker_close_fails(monkeypatch) -> None:
    trade_id = _open_trade(mode="LIVE", status="LIVE_TRADED")
    monkeypatch.setattr("index_ai.server.settings", lambda: _cfg(True))
    monkeypatch.setattr("index_ai.server.DhanClient", lambda *a, **k: None)

    def boom(*a, **k):
        raise RuntimeError("Dhan is down")

    monkeypatch.setattr("index_ai.exit.close_open_trade", boom)

    r = client.post("/api/outcome", json={"trade_id": trade_id})

    assert r.status_code == 502
    assert "left open" in r.json()["detail"]
    assert _pnl(trade_id) is None  # still open, nothing recorded


def test_outcome_refuses_to_close_a_live_trade_when_the_broker_is_not_connected(
    monkeypatch,
) -> None:
    trade_id = _open_trade(mode="LIVE", status="LIVE_TRADED")
    monkeypatch.setattr("index_ai.server.settings", lambda: _cfg(False))

    r = client.post("/api/outcome", json={"trade_id": trade_id})

    assert r.status_code == 409
    assert _pnl(trade_id) is None


def test_outcome_still_records_an_explicit_pnl_for_a_live_trade(monkeypatch) -> None:
    """Closing it by hand on Dhan and telling the journal the real result must keep working."""
    trade_id = _open_trade(mode="LIVE", status="LIVE_TRADED")
    monkeypatch.setattr("index_ai.server.settings", lambda: _cfg(False))

    r = client.post("/api/outcome", json={"trade_id": trade_id, "pnl": -500.0})

    assert r.status_code == 200
    assert _pnl(trade_id) == -500.0


def test_outcome_paper_trade_without_a_broker_keeps_its_old_behaviour(monkeypatch) -> None:
    trade_id = _open_trade()
    monkeypatch.setattr("index_ai.server.settings", lambda: _cfg(False))

    r = client.post("/api/outcome", json={"trade_id": trade_id})

    assert r.status_code == 200
    assert _pnl(trade_id) == 0.0


# --------------------------------------------------------------------------------------
# H2: nothing slow may run directly on the event loop
# --------------------------------------------------------------------------------------

# Calls that reach the broker, the network, a model fit, or a destructive journal write.
BLOCKING = {
    "preview_scan", "scan_trade_cleanup", "run_trade_cleanup", "fetch_public_ip",
    "generate_consent", "save_token_from_user_input", "check_dhan_health", "verify_access_token",
    "renew_access_token", "generate_access_token_via_totp", "reconcile_env_with_jwt",
    "run_dhan_intraday_backtest", "sync_candle_cache", "cache_status", "update_learning",
    "analyze_oi_outcomes", "sync_hf_dataset", "update_hf_learning", "upload_dataset_to_hub",
    "score_setup_hf", "train_outcome_model", "purge_test_learning_data", "close_open_trade",
    "record_trade_outcome", "expiry_list", "option_chain", "index_ltp",
    "auto_refresh_dhan_token", "sync_all_configured", "fetch_supertrend_snapshot",
}  # fmt: skip
HANDLER_FILES = ["index_ai/server.py", "index_ai/tenant_api.py", "crypto/api.py"]


def _blocking_calls(source: str) -> list[tuple[str, int, str]]:
    """Calls to BLOCKING names made directly in an async function's own body.

    A call inside a nested def/lambda (the `_run` closures handed to asyncio.to_thread) is fine, and
    so is a function *passed* to to_thread (that is a name, not a call).
    """
    tree = ast.parse(source)
    found: list[tuple[str, int, str]] = []
    for fn in ast.walk(tree):
        if not isinstance(fn, ast.AsyncFunctionDef) or fn.name == "lifespan":
            continue  # lifespan's own startup work runs before the first request is served
        nested = [
            (d.lineno, d.end_lineno)
            for d in ast.walk(fn)
            if d is not fn and isinstance(d, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda))
        ]
        for n in ast.walk(fn):
            if not isinstance(n, ast.Call) or any(a <= n.lineno <= b for a, b in nested):
                continue
            leaf = n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", "")
            if leaf in BLOCKING:
                found.append((fn.name, n.lineno, leaf))
    return found


def test_the_guard_itself_catches_a_blocking_call() -> None:
    bad = "async def h():\n    return check_dhan_health(cfg)\n"
    ok = "async def h():\n    return await asyncio.to_thread(check_dhan_health, cfg)\n"
    nested = "async def h():\n    def _run():\n        return check_dhan_health(cfg)\n    return await asyncio.to_thread(_run)\n"
    assert _blocking_calls(bad) == [("h", 2, "check_dhan_health")]
    assert _blocking_calls(ok) == []
    assert _blocking_calls(nested) == []


@pytest.mark.parametrize("rel", HANDLER_FILES)
def test_no_async_handler_calls_blocking_work_directly(rel: str) -> None:
    src = (ROOT / rel).read_text(encoding="utf-8")
    assert _blocking_calls(src) == [], (
        f"{rel}: wrap these in `await asyncio.to_thread(...)` (CLAUDE.md: never block the event loop)"
    )


async def _loop_stall_during(method: str, path: str, **kw):
    """Run one request and report the longest the event loop went without getting a turn.

    A heartbeat task wakes every 20ms; if a handler blocks the loop, the heartbeat is late by
    about as long as the handler blocked."""
    stall = 0.0

    async def heartbeat() -> None:
        nonlocal stall
        while True:
            t = time.monotonic()
            await asyncio.sleep(0.02)
            stall = max(stall, time.monotonic() - t - 0.02)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as c:
        beat = asyncio.create_task(heartbeat())
        await asyncio.sleep(0.1)
        response = await c.request(method, path, **kw)
        await asyncio.sleep(0.05)  # let a late heartbeat record how late it was
        beat.cancel()
    return stall, response


def test_a_slow_cleanup_scan_does_not_freeze_other_requests(monkeypatch) -> None:
    def slow_scan():
        time.sleep(0.8)
        return {"ok": True}

    monkeypatch.setattr("index_ai.trade_cleanup.scan_trade_cleanup", slow_scan)
    stall, response = asyncio.run(_loop_stall_during("GET", "/api/trades/cleanup/preview"))
    assert response.json() == {"ok": True}
    assert stall < 0.3  # run directly on the loop, this stalls it for the full 0.8s


def test_the_manual_trail_check_runs_off_the_loop_under_the_scanners_lock(monkeypatch) -> None:
    held: list[bool] = []

    def slow_open_trades(_mode):
        held.append(scanner._trail_lock.locked())  # taken before the worker thread starts
        time.sleep(0.8)
        return []

    monkeypatch.setattr("index_ai.server.settings", lambda: _cfg(True))
    monkeypatch.setattr("index_ai.server.DhanClient", lambda *a, **k: None)
    monkeypatch.setattr("index_ai.server.kill_switch_state", lambda _risk: {})
    monkeypatch.setattr("index_ai.learning.open_trades_for_mode", slow_open_trades)

    stall, response = asyncio.run(
        _loop_stall_during("POST", "/api/trades/check-trails", json={})
    )

    assert response.status_code == 200 and response.json()["checks"] == []
    assert held == [True]  # same lock as the scanner's own trail checks: one closer at a time
    assert stall < 0.3


def test_login_handlers_still_queue_the_scanner_on_the_event_loop(monkeypatch) -> None:
    """queue_bootstrap_scanner() silently does nothing without a running loop, so moving the
    network calls to worker threads must leave that one call on the loop."""
    seen: list[bool] = []

    def fake_queue() -> None:
        try:
            asyncio.get_running_loop()
            seen.append(True)
        except RuntimeError:
            seen.append(False)

    monkeypatch.setattr("index_ai.server.queue_bootstrap_scanner", fake_queue)
    monkeypatch.setattr(
        "index_ai.server.save_token_from_user_input", lambda *a, **k: {"saved": True}
    )
    monkeypatch.setattr("index_ai.server.clear_auth_block", lambda: None)
    monkeypatch.setattr("index_ai.server.check_dhan_health", lambda *a, **k: {"ok": True})
    monkeypatch.setattr("index_ai.server.reconcile_env_with_jwt", lambda: None)
    monkeypatch.setattr("index_ai.server.jwt_token_status", lambda *_a, **_k: {})

    assert client.post("/api/auth/health", json={"token_id": "abc"}).status_code == 200
    assert client.post("/api/auth/consume-consent", json={"token_id": "abc"}).status_code == 200
    assert seen == [True, True]


# --------------------------------------------------------------------------------------
# H3: without a dashboard password, only this machine may change anything
# --------------------------------------------------------------------------------------

REMOTE = {"host": "pc.tail1234.ts.net"}


def test_host_header_classification() -> None:
    for host in ("localhost", "localhost:8000", "127.0.0.1:8000", "[::1]:8000", "testserver"):
        assert _is_local_host(host), host
    for host in ("pc.tail1234.ts.net", "example.com:8000", "192.168.1.5:8000", ""):
        assert not _is_local_host(host), host


def test_remote_caller_cannot_change_anything_without_a_password(monkeypatch) -> None:
    monkeypatch.setattr("index_ai.server._DASHBOARD_PW", "")
    r = client.post("/api/settings/lots", json={}, headers=REMOTE)
    assert r.status_code == 403
    assert "DASHBOARD_PASSWORD" in r.json()["detail"]


def test_remote_caller_can_still_look_without_a_password(monkeypatch) -> None:
    monkeypatch.setattr("index_ai.server._DASHBOARD_PW", "")
    assert client.get("/api/health", headers=REMOTE).status_code == 200


def test_this_machine_is_unaffected_without_a_password(monkeypatch) -> None:
    monkeypatch.setattr("index_ai.server._DASHBOARD_PW", "")
    r = client.post("/api/settings/lots", json={})  # reaches the handler: junk body -> its own 400
    assert r.status_code == 400


def test_a_tailscale_proxied_request_counts_as_remote_even_with_a_local_host(monkeypatch) -> None:
    monkeypatch.setattr("index_ai.server._DASHBOARD_PW", "")
    r = client.post(
        "/api/settings/lots", json={}, headers={"Tailscale-User-Login": "tester@example.com"}
    )
    assert r.status_code == 403


def test_with_a_password_set_this_guard_steps_aside(monkeypatch) -> None:
    monkeypatch.setattr("index_ai.server._DASHBOARD_PW", "x" * 12)
    r = client.post("/api/settings/lots", json={}, headers=REMOTE)
    assert (
        r.status_code == 400
    )  # not 403: the Basic gate (registered at import) is what protects then


def test_admin_secret_check_survives_non_ascii_input(monkeypatch) -> None:
    monkeypatch.setenv("ADMIN_API_SECRET", "s3cr3t")
    r = client.post(
        "/api/trading/mode", json={"mode": "PAPER"}, headers={"X-Admin-Secret": "sécret".encode("latin-1")}
    )
    assert r.status_code == 403  # a clean refusal, never a 500
