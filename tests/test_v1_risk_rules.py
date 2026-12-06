"""v1 risk rules (Richard, 2026-10-24):

* every open trade has a hard stop at Rs 3,000 per lot (buy lane and sell lane)
* the live kill switch trips on any 3 losing trades in a day, wins in between or not
* LIVE_INSTRUMENTS=NIFTY lets only NIFTY send real orders; other indices keep scanning and
  recording, and paper mode is never restricted

Live trading behaviour is otherwise untouched; the default (no LIVE_INSTRUMENTS) is exactly as before.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from index_ai.config import RiskSettings
from index_ai.execution_safety import validate_execution_plan
from index_ai.instruments import get_instrument
from index_ai.learning import (
    record_trade,
    record_trade_outcome,
    today_live_consecutive_loss_streak,
    today_live_losing_trades,
)
from index_ai.risk_policy import live_instruments, max_loss_per_trade
from index_ai.strategies.credit_spread import evaluate_credit_open_trade
from index_ai.trailing import evaluate_open_trade, max_loss_exit

LOT = get_instrument("NIFTY").lot_size


def _risk(**kw) -> RiskSettings:
    base = dict(
        trading_mode="PAPER",
        allow_live_trading=False,
        allow_option_buying=True,
        allow_option_selling=True,
        max_losing_trades_per_day=3,
        max_daily_loss_rupees=9000.0,
        trailing_stop_index_points=40.0,
        min_confidence=0.55,
        max_profit_cap_rupees=None,
    )
    base.update(kw)
    return RiskSettings(**base)


# ---------------------------------------------------------------- Rs 3,000 per lot hard stop


def _buy(mtm, lots=1):
    return {
        "id": "t1",
        "instrument": "NIFTY",
        "action": "BUY_CALL",
        "signal": {"price": 24000.0, "action": "BUY_CALL"},
        "option": {
            "transaction_type": "BUY",
            "ltp": 100.0,
            "quantity": LOT * lots,
            "mtm_pnl": mtm,
        },
    }


def test_the_limit_is_3000_per_lot_and_scales_with_lots() -> None:
    assert max_loss_per_trade(1) == 3000.0
    assert max_loss_per_trade(2) == 6000.0
    assert max_loss_per_trade(0) == 3000.0  # never zero


def test_max_loss_exit_triggers_at_the_limit_for_one_lot() -> None:
    assert max_loss_exit(_buy(-2999.0)) is None
    assert "Max loss per trade" in max_loss_exit(_buy(-3000.0))
    assert "Max loss per trade" in max_loss_exit(_buy(-4200.0))


def test_max_loss_exit_scales_with_the_trades_own_lots() -> None:
    assert max_loss_exit(_buy(-5999.0, lots=2)) is None
    assert max_loss_exit(_buy(-6000.0, lots=2)) is not None


def test_no_mark_to_market_means_no_verdict_not_a_crash() -> None:
    assert max_loss_exit(_buy(None)) is None
    assert max_loss_exit({"instrument": "NIFTY"}) is None


def test_a_buy_exits_on_the_rupee_stop_even_though_the_index_has_not_moved() -> None:
    out = evaluate_open_trade(_buy(-3100.0), 24000.0, _risk())
    assert out["should_exit"] is True
    assert out["max_loss_exit"] is True
    assert "Max loss per trade" in out["exit_reason"]


def test_a_buy_inside_the_limit_is_left_to_the_index_trail() -> None:
    out = evaluate_open_trade(_buy(-1000.0), 24000.0, _risk())
    assert out["should_exit"] is False
    assert out["max_loss_exit"] is False


def _credit(mtm):
    """A NIFTY bull put spread whose defined max loss (about Rs 4,000+) is bigger than the Rs 3,000 cap."""
    legs = [
        dict(transaction_type="SELL", option_type="PUT", strike=24000, ltp=100.0, security_id=1,
             segment="NSE_FNO", quantity=LOT),
        dict(transaction_type="BUY", option_type="PUT", strike=23900, ltp=60.0, security_id=2,
             segment="NSE_FNO", quantity=LOT),
    ]  # fmt: skip
    return {
        "id": "c1",
        "instrument": "NIFTY",
        "action": "SELL_BULL_PUT_SPREAD",
        "signal": {"price": 24100.0},
        "option": {
            "transaction_type": "SELL",
            "ltp": 40.0,
            "net_credit_points": 40.0,
            "max_loss_points": 60.0,
            "quantity": LOT,
            "legs": legs,
            "mtm_pnl": mtm,
        },
    }


def test_a_sell_spread_also_exits_at_the_rupee_cap_before_its_full_width() -> None:
    out = evaluate_credit_open_trade(_credit(-3100.0), 24100.0, _risk())
    assert out["should_exit"] is True
    assert "Max loss per trade" in out["exit_reason"]


def test_a_sell_spread_inside_the_cap_is_unchanged() -> None:
    out = evaluate_credit_open_trade(_credit(-1500.0), 24100.0, _risk())
    assert out["should_exit"] is False


# ---------------------------------------------------------------- 3 losing trades a day


def _closed(mode: str, status: str, pnl: float) -> None:
    tid = record_trade(
        mode=mode,
        instrument="NIFTY",
        action="BUY_CALL",
        confidence=0.7,
        option={"transaction_type": "BUY", "ltp": 100.0, "quantity": LOT},
        signal={"price": 24000.0},
        status=status,
    )
    record_trade_outcome(trade_id=tid, pnl=pnl, note="test")


def test_losing_trades_are_counted_even_with_wins_between_and_paper_is_ignored() -> None:
    for pnl in (-100.0, 50.0, -100.0, 50.0, -100.0):  # loss, win, loss, win, loss
        _closed("LIVE", "LIVE_TRADED", pnl)
    _closed("PAPER", "PAPER_RECORDED", -999.0)  # paper never counts toward the live kill switch
    assert today_live_losing_trades() == 3
    assert today_live_consecutive_loss_streak() == 1  # the old rule would NOT have tripped here


# ---------------------------------------------------------------- LIVE_INSTRUMENTS


def test_live_instruments_parsing(monkeypatch) -> None:
    monkeypatch.delenv("LIVE_INSTRUMENTS", raising=False)
    assert live_instruments() is None
    monkeypatch.setenv("LIVE_INSTRUMENTS", " , ")
    assert live_instruments() is None
    monkeypatch.setenv("LIVE_INSTRUMENTS", "nifty, BankNifty")
    assert live_instruments() == frozenset({"NIFTY", "BANKNIFTY"})


def _verdict(instrument_key: str, mode: str, monkeypatch):
    monkeypatch.setattr("index_ai.market_clock.is_entry_session_timestamp", lambda *_a, **_k: True)
    app_settings = SimpleNamespace(risk=_risk(trading_mode=mode, allow_live_trading=mode == "LIVE"))
    return validate_execution_plan(
        app_settings=app_settings,
        instrument=get_instrument(instrument_key),
        signal={"action": "BUY_CALL", "confidence": 0.9},
        option={"instrument": instrument_key, "transaction_type": "BUY"},
        min_confidence=0.5,
    )


def test_live_mode_blocks_an_index_that_is_not_in_the_list(monkeypatch) -> None:
    monkeypatch.setenv("LIVE_INSTRUMENTS", "NIFTY")
    for key in ("BANKNIFTY", "SENSEX"):
        v = _verdict(key, "LIVE", monkeypatch)
        assert v.ok is False and v.code == "instrument_not_live", key
        assert "LIVE_INSTRUMENTS" in v.reason


def test_live_mode_lets_the_listed_index_through_this_gate(monkeypatch) -> None:
    monkeypatch.setenv("LIVE_INSTRUMENTS", "NIFTY")
    assert _verdict("NIFTY", "LIVE", monkeypatch).code != "instrument_not_live"


@pytest.mark.parametrize("key", ["NIFTY", "BANKNIFTY", "SENSEX"])
def test_no_list_means_nothing_changes(monkeypatch, key) -> None:
    monkeypatch.delenv("LIVE_INSTRUMENTS", raising=False)
    assert _verdict(key, "LIVE", monkeypatch).code != "instrument_not_live"


def test_paper_mode_is_never_restricted(monkeypatch) -> None:
    monkeypatch.setenv("LIVE_INSTRUMENTS", "NIFTY")
    assert _verdict("BANKNIFTY", "PAPER", monkeypatch).code != "instrument_not_live"


# ---------------------------------------------------------------- how fast open trades are re-checked


def test_open_trades_are_rechecked_every_few_seconds_not_every_twenty() -> None:
    from index_ai import scanner

    assert 2 <= scanner.TRAIL_FAST_SECONDS <= 5  # 2 = Dhan's rate limit floor; 20 was too slow for a Rs 3,000 stop
