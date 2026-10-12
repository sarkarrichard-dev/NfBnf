"""The scanner's own fast clock for the index scans (2026-10-11)."""

from __future__ import annotations


def _scan_loop_world(monkeypatch, *, own_loop=True, market_open=True):
    """Run exactly one iteration of the scanner's own index-scan loop with everything stubbed."""
    import asyncio
    from types import SimpleNamespace

    from index_ai import scanner

    scanned, sleeps = [], []

    async def fake_scan(client, cfg, key, *, allow_entries=True):
        scanned.append((key, allow_entries))

    async def fake_sleep(s):
        sleeps.append(s)
        scanner._state.running = False  # stop after the first pass

    cfg = SimpleNamespace(dhan=SimpleNamespace(ready=True), risk=SimpleNamespace())
    monkeypatch.setenv("INDEX_SCAN_OWN_LOOP", "true" if own_loop else "false")
    monkeypatch.setattr(scanner, "settings", lambda: cfg)
    monkeypatch.setattr(scanner, "is_market_open", lambda: market_open)
    monkeypatch.setattr(scanner, "is_square_off_window", lambda: False)
    monkeypatch.setattr(scanner, "kill_switch_state", lambda risk: {"active": False})
    monkeypatch.setattr(scanner, "is_trading_entries_allowed", lambda: True)
    monkeypatch.setattr(scanner, "configured_index_keys", lambda: ["NIFTY", "BANKNIFTY"])
    monkeypatch.setattr(scanner, "DhanClient", lambda d: object())
    monkeypatch.setattr(scanner, "_scan_index", fake_scan)
    monkeypatch.setattr(scanner.asyncio, "sleep", fake_sleep)
    scanner._state.running = True
    scanner._state.auth_blocked = False
    asyncio.run(scanner._index_scan_loop())
    return scanned, sleeps


def test_index_scans_run_on_their_own_fast_clock(monkeypatch):
    from index_ai import scanner

    scanned, sleeps = _scan_loop_world(monkeypatch)
    assert scanned == [("NIFTY", True), ("BANKNIFTY", True)]
    assert sleeps == [float(scanner.INDEX_SCAN_INTERVAL_SECONDS)] and scanner.INDEX_SCAN_INTERVAL_SECONDS <= 30


def test_own_loop_stands_down_when_the_market_is_shut_or_it_is_switched_off(monkeypatch):
    scanned, _ = _scan_loop_world(monkeypatch, market_open=False)
    assert scanned == []
    scanned, sleeps = _scan_loop_world(monkeypatch, own_loop=False)
    assert scanned == [] and sleeps == []  # returns at once: the combined loop owns the scans again


def test_dhan_data_calls_fail_fast_but_order_calls_keep_the_long_wait():
    from index_ai import dhan

    assert dhan._timeout_for("/charts/intraday") == 12
    assert dhan._timeout_for("/optionchain") == 12
    assert dhan._timeout_for("/orders") == 25 and dhan._timeout_for("/orders/123") == 25


def test_error_counter_sorts_errors_by_kind(monkeypatch):
    from index_ai import scanner

    scanner._errors_today.update(day="", counts={})
    scanner._log("rate_limited", error="Dhan rate limit (HTTP 429)")
    scanner._log("stage_error", stage="x", error="[Errno 11001] getaddrinfo failed")
    scanner._log("stage_error", stage="y", error="TimeoutError")
    h = scanner._data_health()
    assert h["errors_today"] == {"rate limit": 1, "internet/DNS": 1, "timeout": 1}
    assert h["scan_every_s"] in (scanner.INDEX_SCAN_INTERVAL_SECONDS, scanner.SCAN_INTERVAL_SECONDS)


def test_open_position_prices_come_in_one_request_per_exchange_not_one_per_trade():
    from index_ai.mtm import _build_ltp_cache

    calls = []

    class Client:
        def ltp(self, segment, ids):
            calls.append((segment, list(ids)))
            return {"data": {segment: {str(i): {"last_price": 100.0 + i % 7} for i in ids}}}

    def spread(a, b, seg):
        return {
            "pnl": None,
            "option": {"legs": [{"security_id": a, "segment": seg}, {"security_id": b, "segment": seg}]},
        }

    trades = [spread(101, 102, "NSE_FNO"), spread(103, 104, "NSE_FNO"), spread(105, 106, "BSE_FNO"), spread(107, 108, "NSE_FNO")]
    cache = _build_ltp_cache(Client(), trades)
    assert len(calls) == 2 and {c[0] for c in calls} == {"NSE_FNO", "BSE_FNO"}  # 8 legs, 2 requests
    assert len(cache) == 8


def test_trail_check_passes_the_shared_price_cache_to_the_mtm_step():
    import inspect

    from index_ai import scanner

    src = inspect.getsource(scanner._check_trails_locked)
    assert "_build_ltp_cache" in src and src.count("ltp_cache=ltp_cache") == 2
