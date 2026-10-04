"""BTC US-skip strangle: per-leg stops, deadline close, money maths (paper only)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from crypto import btc_strangle as bs

NOW = datetime(2026, 10, 3, 17, 30, tzinfo=timezone.utc)


def _pos(**kw):
    pos = {
        "strategy": bs.STRATEGY,
        "call_symbol": "C-BTC-90000-051026",
        "put_symbol": "P-BTC-80000-051026",
        "call_strike": 90000.0,
        "put_strike": 80000.0,
        "call_entry": 200.0,
        "put_entry": 150.0,
        "last_call_mark": 200.0,
        "last_put_mark": 150.0,
        "call_exit": None,
        "put_exit": None,
        "size": 10,
        "sl_mult": 2.0,
        "entry_time": "2026-10-03T17:15:00+00:00",
        "opened_at": "2026-10-03T17:15:00+00:00",
        "settlement": (NOW + timedelta(days=1, hours=23)).isoformat(),
        "exit_deadline": (NOW + timedelta(days=1, hours=22, minutes=58)).isoformat(),
        "day": "2026-10-03",
        "entry_spot": 85000.0,
        "contract_value": 0.001,
    }
    pos.update(kw)
    return pos


def _marks(monkeypatch, call, put):
    monkeypatch.setattr(bs, "_leg_price", lambda sym, client: call if sym.startswith("C-") else put)


def test_each_leg_stops_alone_at_twice_its_own_premium(monkeypatch):
    pos = _pos()
    _marks(monkeypatch, 400.0, 160.0)  # call doubled, put barely moved
    assert bs._manage_position(pos, None, NOW) is None  # put still open
    assert pos["call_exit"] == 400.0 and pos["call_exit_reason"] == "stop_loss"
    assert pos["put_exit"] is None


def test_both_legs_stopped_closes_with_stop_loss_both(monkeypatch):
    pos = _pos()
    _marks(monkeypatch, 450.0, 320.0)
    close = bs._manage_position(pos, None, NOW)
    assert close["reason"] == "stop_loss_both"


def test_deadline_closes_leftovers_at_last_mark_when_quote_dead(monkeypatch):
    pos = _pos(last_call_mark=40.0, last_put_mark=30.0)
    _marks(monkeypatch, None, None)
    close = bs._manage_position(pos, None, datetime.fromisoformat(pos["exit_deadline"]))
    assert close["reason"] == "time_exit"
    assert (pos["call_exit"], pos["put_exit"]) == (40.0, 30.0)  # never a fake 0


def test_exit_row_is_dollars_not_thousands():
    pos = _pos(
        call_exit=0.0,
        put_exit=0.0,
        call_exit_reason="time_exit",
        put_exit_reason="time_exit",
    )
    row = bs._build_exit_row(pos, {"reason": "time_exit", "exit_time": NOW.isoformat()})
    # (200+150) per BTC x 10 x 0.001 BTC = $3.50 credit kept, minus fees
    assert row["gross_usd"] == pytest.approx(3.5)
    assert 0 < row["pnl_usd"] < 3.5


def test_unrealized_prices_a_stopped_leg_at_its_stop(monkeypatch):
    _marks(monkeypatch, 100.0, 100.0)
    info = bs.unrealized(_pos(call_exit=400.0), None)
    # debit = 400 (stopped call) + 100 (put mark); credit 350 -> loss 150/BTC x 0.01
    assert info["unrealized_gross_usd"] == pytest.approx(-1.5)


def test_unrealized_none_when_quote_dead(monkeypatch):
    _marks(monkeypatch, None, 100.0)
    assert bs.unrealized(_pos(), None)["unrealized_usd"] is None


def test_open_position_shows_both_legs_with_stop_status(monkeypatch):
    _marks(monkeypatch, 100.0, 120.0)
    info = bs.unrealized(_pos(call_exit=400.0, call_exit_reason="stop_loss"), None)
    call, put = info["legs"]
    assert (call["status"], call["mark"], call["pnl_usd"]) == ("stopped", 400.0, -2.0)
    assert (put["status"], put["mark"], put["pnl_usd"]) == ("open", 120.0, 0.3)
    assert info["entry_price"] == 350.0


def test_open_strangle_is_not_pruned_as_a_removed_coin(monkeypatch):
    """CR-01: key 'btc_us_skip_strangle:BTCUSD:<day>' read as coin 'BTCUSD:<day>' made
    the perp scan close it as a removed coin and crash on the missing 'entry_price'."""
    from crypto import journal, lanes
    from crypto.config import crypto_settings

    st = {"btc_us_skip_strangle:BTCUSD:2026-10-03": {"position": _pos()}}
    monkeypatch.setattr(journal, "save_state", lambda s: None)
    lanes._prune_removed_coins(st, crypto_settings(), None, 83.0, NOW, [])
    assert st["btc_us_skip_strangle:BTCUSD:2026-10-03"]["position"]
    assert lanes._open_counts_by_coin(st) == {}


def test_malformed_entry_window_falls_back_to_the_lane_default(monkeypatch):
    from crypto.config import crypto_settings

    monkeypatch.setenv("CRYPTO_BTC_STRANGLE_ENTRY_START", "22.45")
    assert crypto_settings().btc_strangle_entry_start == "22:45"


def test_stale_mark_close_is_flagged(monkeypatch):
    pos = _pos(last_call_mark=40.0, last_put_mark=30.0)
    _marks(monkeypatch, None, None)
    close = bs._manage_position(pos, None, datetime.fromisoformat(pos["exit_deadline"]))
    assert bs._build_exit_row(pos, close)["exit_estimated"] is True
