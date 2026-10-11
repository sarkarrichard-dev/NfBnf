from __future__ import annotations

import pytest

from index_ai import sell_shadow as ss


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(ss, "STORE", tmp_path / "shadow.json")
    monkeypatch.setattr(ss, "_loaded", False)
    ss._live.clear()
    monkeypatch.setenv("SELL_SHADOW_STOP", "true")
    monkeypatch.setenv("SELL_SHADOW_STOP_MULTS", "1.5")


def test_the_wider_stop_survives_a_dip_the_live_stop_would_not_and_fires_once():
    assert ss.open_shadow("t1", "NIFTY", "SELL_BULL_PUT_SPREAD", 22500.0, {"legs": []}, "2026-10-08T10:00:00")
    assert ss.on_tick("NIFTY", 22520.0) == []  # best 22520 -> stop 22460
    assert ss.on_tick("NIFTY", 22470.0) == []  # the live 40-pt stop (22480) would have fired here
    hit = ss.on_tick("NIFTY", 22455.0)
    assert len(hit) == 1 and hit[0]["stop"] == 22460.0 and hit[0]["exit_index"] == 22455.0
    assert ss.on_tick("NIFTY", 22400.0) == []  # claimed exactly once


def test_bear_call_shadow_follows_a_falling_market():
    ss.open_shadow("t2", "BANKNIFTY", "SELL_BEAR_CALL_SPREAD", 55000.0, {}, "x")
    assert ss.on_tick("BANKNIFTY", 54800.0) == []  # best 54800 -> stop 54950 (100 * 1.5)
    assert len(ss.on_tick("BANKNIFTY", 54951.0)) == 1


def test_off_switch_and_wrong_actions_open_nothing(monkeypatch):
    assert not ss.open_shadow("t3", "NIFTY", "BUY_CALL", 22500.0, {}, "x")
    monkeypatch.setenv("SELL_SHADOW_STOP", "false")
    assert not ss.open_shadow("t4", "NIFTY", "SELL_BULL_PUT_SPREAD", 22500.0, {}, "x")


def test_report_pairs_the_shadow_with_the_real_trade():
    ss.open_shadow("t5", "NIFTY", "SELL_BULL_PUT_SPREAD", 22500.0, {}, "2026-10-08T10:00:00")
    ss.close_shadow("t5@1.5", 800.0, "wider stop hit", "z")
    r = ss.report([{"id": "t5", "pnl": -300.0, "status": "CLOSED"}])["mults"]["1.5"]
    assert r["trades"] == 1 and r["shadow_gross"] == 800.0 and r["real_gross"] == -300.0 and r["diff"] == 1100.0
    assert ss.open_shadows() == []


def test_the_tick_feed_hands_a_crossed_shadow_to_the_pricer(monkeypatch):
    import asyncio

    from index_ai import scanner
    from index_ai.instruments import get_instrument

    seen = []

    async def fake_price(rows, reason):
        seen.append((rows[0]["trade_id"], reason))

    monkeypatch.setattr(scanner, "_price_and_close_shadows", fake_price)
    ss.open_shadow("t6", "NIFTY", "SELL_BULL_PUT_SPREAD", 22500.0, {}, "2026-10-08T10:00:00")
    sid = get_instrument("NIFTY").underlying_security_id

    async def run():
        scanner.on_index_tick({"security_id": sid, "ltp": 22500.0})
        scanner.on_index_tick({"security_id": sid, "ltp": 22430.0})  # 70 pts down: past the 60-pt wide stop
        await asyncio.sleep(0.05)

    asyncio.run(run())
    assert seen == [("t6", "wider stop hit")]


def test_default_runs_three_shadows_per_trade_including_hold_to_close(monkeypatch):
    monkeypatch.delenv("SELL_SHADOW_STOP_MULTS", raising=False)
    monkeypatch.delenv("SELL_SHADOW_STOP_MULT", raising=False)
    ss.open_shadow("t7", "NIFTY", "SELL_BULL_PUT_SPREAD", 22500.0, {}, "2026-10-08T10:00:00")
    assert sorted(r["mult"] for r in ss.open_shadows()) == [1.5, 3.0, 10.0]
    # a 200-pt drop crosses the 1.5x (60) and 3x (120) stops but not the 10x (400) one
    hits = ss.on_tick("NIFTY", 22300.0)
    assert sorted(r["mult"] for r in hits) == [1.5, 3.0]

