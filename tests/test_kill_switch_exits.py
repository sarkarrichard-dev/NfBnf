"""A tripped live kill switch stops new entries, not the management of positions already open
(2026-10-24). Before this, the 15:10 square-off lived only inside the normal scan cycle, which the
switch skips: an open trade would not have been squared off, and the broker auto-closes only INTRADAY
legs while a short spread leg is MARGIN."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from index_ai import scanner


def _world(monkeypatch, *, mode="LIVE", square_off=False, switch_active=True):
    calls: list[str] = []

    async def stale(client, cfg):
        calls.append("stale")

    async def square(client, cfg):
        calls.append("square_off")

    async def trails(client, cfg, **k):
        calls.append("trails")

    async def scan(client, cfg, key, **k):
        calls.append("scan")

    async def fake_sleep(_s):
        scanner._state.running = False  # one pass only

    cfg = SimpleNamespace(
        dhan=SimpleNamespace(ready=True, access_token="t"), risk=SimpleNamespace(trading_mode=mode)
    )
    monkeypatch.setattr(scanner, "settings", lambda: cfg)
    monkeypatch.setattr(scanner, "market_status", lambda: {"message": "open", "now_ist": "10:00"})
    monkeypatch.setattr(scanner, "is_market_open", lambda: True)
    monkeypatch.setattr(scanner, "is_square_off_window", lambda: square_off)
    monkeypatch.setattr(
        scanner, "kill_switch_state", lambda risk: {"active": switch_active, "reasons": ["3 losing trades"]}
    )
    monkeypatch.setattr(scanner, "DhanClient", lambda d: object())
    monkeypatch.setattr(scanner, "_close_stale_session_positions", stale)
    monkeypatch.setattr(scanner, "_square_off_open", square)
    monkeypatch.setattr(scanner, "_check_trails", trails)
    monkeypatch.setattr(scanner, "_scan_index", scan)
    monkeypatch.setattr(scanner.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr("index_ai.dhan_orders.sync_open_live_trades", lambda client: calls.append("sync") or 0)
    scanner._state.running = True
    scanner._state.auth_blocked = False
    asyncio.run(scanner._run_loop())
    return calls


def test_with_the_switch_tripped_the_main_loop_still_squares_off_at_1510(monkeypatch) -> None:
    calls = _world(monkeypatch, square_off=True)
    assert "square_off" in calls  # the whole point: an open trade must not survive 15:10
    assert "scan" not in calls  # and nothing new is entered


def test_with_the_switch_tripped_live_orders_are_synced_and_old_positions_cleaned(monkeypatch) -> None:
    calls = _world(monkeypatch)
    assert calls == ["sync", "stale"]  # no square-off before 15:10, no entries ever


def test_paper_mode_does_not_sync_live_orders(monkeypatch) -> None:
    calls = _world(monkeypatch, mode="PAPER", square_off=True)
    assert "sync" not in calls and "square_off" in calls


def test_a_failure_in_these_exits_does_not_kill_the_loop(monkeypatch) -> None:
    async def boom(client, cfg):
        raise RuntimeError("Dhan down")

    monkeypatch.setattr(scanner, "_exits_while_entries_are_off", boom)
    # _world re-patches the other names; this one stays patched because it is not touched there
    calls = _world(monkeypatch, square_off=True)
    assert calls == []  # the error was swallowed and logged; the loop reached its sleep and stopped cleanly


def test_switch_clear_runs_the_normal_cycle_not_this_path(monkeypatch) -> None:
    stages: list[str] = []

    async def fake_run_stage(health, name, factory, **kw):
        stages.append(name)

    def must_not_run(*a, **k):
        raise AssertionError("the kill-switch path must not run when the switch is clear")

    monkeypatch.setattr(scanner, "_exits_while_entries_are_off", must_not_run)
    monkeypatch.setattr(scanner, "run_stage", fake_run_stage)
    monkeypatch.setattr(scanner, "is_trading_entries_allowed", lambda: True)
    monkeypatch.setattr(scanner, "_own_scan_loop", lambda: False)
    monkeypatch.setattr(scanner, "configured_index_keys", lambda: ["NIFTY"])
    _world(monkeypatch, switch_active=False)
    assert "trails" in stages and "stale_positions" in stages and "index_scans" in stages
