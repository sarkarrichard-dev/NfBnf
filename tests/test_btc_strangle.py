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


class _Leg:
    def __init__(self, symbol, strike):
        self.symbol, self.strike, self.contract_value = symbol, strike, 0.001


def _entry_world(monkeypatch, call_strike, put_strike):
    """Spot 85,000; nearest-expiry ATM straddle costs 1,000 -> target distance 1,800."""
    monkeypatch.setenv("CRYPTO_BTC_STRANGLE_ENABLED", "true")
    s = bs.crypto_settings()
    near, target = NOW + timedelta(hours=10), NOW + timedelta(days=1, hours=10)
    monkeypatch.setattr(bs.delta_options, "upcoming_settlements", lambda c, now: [near, target])

    def leg(client, settlement, *, is_call, target_strike):
        if settlement == near:
            return _Leg("C-NEAR" if is_call else "P-NEAR", 85000.0)
        return _Leg("C-FAR", call_strike) if is_call else _Leg("P-FAR", put_strike)

    monkeypatch.setattr(bs.delta_options, "leg_on_expiry", leg)
    monkeypatch.setattr(
        bs, "_leg_price", lambda sym, c: {"BTCUSD": 85000.0, "C-NEAR": 500.0, "P-NEAR": 500.0}.get(sym, 120.0)
    )
    return s


def test_entry_sells_the_second_expiry_at_1_8x_the_straddle(monkeypatch):
    s = _entry_world(monkeypatch, 86800.0, 83200.0)
    got = bs._try_entry(s, None, NOW)["position"]
    assert (got["call_symbol"], got["put_symbol"]) == ("C-FAR", "P-FAR")
    assert got["range_usd"] == 1000.0 and got["settlement"].startswith("2026-10-05")


def test_entry_refuses_strikes_far_from_the_target(monkeypatch):
    s = _entry_world(monkeypatch, 90000.0, 83200.0)  # call 3,200 away from the 86,800 target
    out = bs._try_entry(s, None, NOW)
    assert out["event"]["event"] == "wait" and "too far" in out["event"]["reason"]


def test_scan_skips_entry_outside_the_window_and_once_per_night(monkeypatch):
    state: dict = {}
    monkeypatch.setattr(bs.journal, "load_state", lambda: state)
    monkeypatch.setattr(bs.journal, "save_state", lambda st: None)
    s = _entry_world(monkeypatch, 86800.0, 83200.0)
    ist = bs.IST
    noon = datetime(2026, 10, 3, 12, 0, tzinfo=ist)
    assert bs._scan(s, None, now=noon)[0]["reason"].startswith("outside entry window")
    night = datetime(2026, 10, 3, 23, 0, tzinfo=ist)  # inside 22:45-23:30 IST
    monkeypatch.setattr(bs.notify, "crypto_strangle_opened", lambda p: None)
    assert bs._scan(s, None, now=night)[0]["event"] == "enter"
    assert bs._scan(s, None, now=night + timedelta(minutes=5))[-1]["reason"] == "already entered today"


def test_leg_stop_raises_an_alert_once(monkeypatch):
    state = {"btc_us_skip_strangle:BTCUSD:2026-10-03": {"position": _pos()}}
    monkeypatch.setattr(bs.journal, "load_state", lambda: state)
    monkeypatch.setattr(bs.journal, "save_state", lambda st: None)
    sent = []
    monkeypatch.setattr(bs.notify, "crypto_strangle_leg_stopped", lambda p, leg, loss: sent.append((leg, loss)))
    monkeypatch.setenv("CRYPTO_BTC_STRANGLE_ENABLED", "true")
    _marks(monkeypatch, 700.0, 150.0)
    ev = bs._scan(bs.crypto_settings(), None, now=NOW)
    assert sent == [("call", pytest.approx(5.0))] and any(e["event"] == "leg_stop" for e in ev)
    bs._scan(bs.crypto_settings(), None, now=NOW + timedelta(minutes=1))
    assert len(sent) == 1  # already stopped: no second alert


def _manual_world(monkeypatch, key, pos):
    from crypto import lanes

    state = {key: {"position": pos}}
    saved, rows, alerts = [], [], []
    monkeypatch.setattr(lanes.journal, "load_state", lambda: state)
    monkeypatch.setattr(lanes.journal, "save_state", lambda st: saved.append(1))
    monkeypatch.setattr(lanes.journal, "journal", lambda row: rows.append(row))
    monkeypatch.setattr(lanes.notify, "crypto_strangle_closed", lambda r: alerts.append(r))
    monkeypatch.setattr(lanes.notify, "crypto_straddle_closed", lambda r: alerts.append(r))
    monkeypatch.setattr(bs, "_already_journalled", lambda eid: False)
    monkeypatch.setattr(lanes, "DeltaClient", lambda s: None)
    return lanes, state, saved, rows, alerts


def test_manual_close_strangle_keeps_a_stopped_legs_fill(monkeypatch):
    key = "btc_us_skip_strangle:BTCUSD:2026-10-03"
    pos = _pos(call_exit=665.0, call_exit_reason="stop_loss", call_exit_time=NOW.isoformat())
    lanes, state, saved, rows, alerts = _manual_world(monkeypatch, key, pos)
    _marks(monkeypatch, 999.0, 100.0)  # the call's live price must be ignored: it is already out
    out = lanes.close_position_manual(key, client=object())
    assert out["ok"] and state[key]["position"] is None and saved and alerts
    row = rows[0]
    assert (row["call_exit"], row["put_exit"], row["exit_reason"]) == (665.0, 100.0, "manual close")
    assert row["call_exit_reason"] == "stop_loss" and row["put_exit_reason"] == "manual_close"


def test_manual_close_straddle_and_dead_quote(monkeypatch):
    from crypto import btc_straddle

    key = "btc_daily_straddle:BTCUSD"
    pos = {
        "call_symbol": "C-X", "put_symbol": "P-X", "strike": 85000.0, "call_entry": 300.0,
        "put_entry": 250.0, "size": 10, "contract_value": 0.001, "entry_spot": 85000.0,
        "entry_time": NOW.isoformat(), "opened_at": NOW.isoformat(), "day": "2026-10-03",
        "settlement": (NOW + timedelta(hours=20)).isoformat(),
    }
    lanes, state, saved, rows, alerts = _manual_world(monkeypatch, key, pos)
    monkeypatch.setattr(btc_straddle, "_already_journalled", lambda eid: False)
    monkeypatch.setattr(btc_straddle, "_leg_price", lambda sym, c: None)
    out = lanes.close_position_manual(key, client=object())
    assert not out["ok"] and "no live quote" in out["error"] and state[key]["position"] is pos
    monkeypatch.setattr(btc_straddle, "_leg_price", lambda sym, c: 100.0)
    out = lanes.close_position_manual(key, client=object())
    assert out["ok"] and rows[0]["exit_reason"] == "manual close" and state[key]["position"] is None


def test_option_fee_is_capped_by_the_premium():
    from crypto.charges import GST_ON_FEE, OPTION_FEE_CAP, option_fee_usd

    # $850 of BTC notional, a leg worth only $2.86: the cap, not the notional rate, applies
    assert option_fee_usd(850.0, 2.86) == pytest.approx(2.86 * OPTION_FEE_CAP * (1 + GST_ON_FEE))
    # a pricey leg: the notional rate (0.03%) is the smaller number
    assert option_fee_usd(850.0, 400.0) == pytest.approx(850.0 * 0.0003 * (1 + GST_ON_FEE))


def test_ip_not_whitelisted_logs_one_clean_line_not_a_traceback(monkeypatch, caplog):
    from crypto import lanes
    from crypto.delta.client import DeltaError

    class Client:
        def wallet(self):
            raise DeltaError("401", code="ip_not_whitelisted_for_api_key", context={"client_ip": "1.2.3.4"})

    lanes._ip_warned.clear()
    with caplog.at_level("WARNING"):
        assert lanes._live_wallet_usd(Client()) == 0.0
        assert lanes._live_wallet_usd(Client()) == 0.0  # second call inside the hour: silent
    msgs = [r.getMessage() for r in caplog.records if "refused" in r.getMessage()]
    assert len(msgs) == 1 and "1.2.3.4" in msgs[0] and not caplog.records[0].exc_info
