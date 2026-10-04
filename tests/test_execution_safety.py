from __future__ import annotations

from index_ai.config import settings
from index_ai.execution_safety import (
    validate_action_matches_option,
    validate_credit_economics,
    validate_entry_quotes,
    validate_execution_plan,
    validate_live_exit_allowed,
    validate_open_position,
    validate_strategy_coherence,
)
from index_ai.instruments import get_instrument
from index_ai.learning import connect, record_trade


def _bear_call_option() -> dict:
    return {
        "instrument": "NIFTY",
        "structure": "BEAR_CALL_SPREAD",
        "transaction_type": "SELL",
        "option_type": "SPREAD",
        "quantity": 65,
        "security_id": 1,
        "segment": "NSE_FNO",
        "legs": [
            {
                "transaction_type": "SELL",
                "option_type": "CALL",
                "strike": 23500,
                "security_id": 101,
                "segment": "NSE_FNO",
                "quantity": 65,
            },
            {
                "transaction_type": "BUY",
                "option_type": "CALL",
                "strike": 23600,
                "security_id": 102,
                "segment": "NSE_FNO",
                "quantity": 65,
            },
        ],
    }


def test_blocks_conflict_strategy_mode() -> None:
    check = validate_strategy_coherence(
        {"strategy_mode": "conflict", "ema_aligned": "bull"},
        "SELL_BEAR_CALL_SPREAD",
    )
    assert not check.ok
    assert check.code == "strategy_conflict"


def test_blocks_ema_mismatch_on_bear_call() -> None:
    check = validate_strategy_coherence(
        {"strategy_mode": "cpr_trend", "ema_aligned": "bull"},
        "SELL_BEAR_CALL_SPREAD",
    )
    assert not check.ok
    assert check.code == "ema_mismatch"


def test_structure_mismatch_wrong_legs() -> None:
    opt = _bear_call_option()
    opt["structure"] = "BULL_PUT_SPREAD"
    check = validate_action_matches_option("SELL_BEAR_CALL_SPREAD", opt)
    assert not check.ok


def test_credit_economics_blocks_thin_credit() -> None:
    check = validate_credit_economics(
        {"net_credit_points": 2.0, "max_loss_points": 100.0},
        "SELL_BEAR_CALL_SPREAD",
    )
    assert not check.ok
    assert check.code == "credit_economics"


def test_entry_quotes_require_positive_ltp() -> None:
    check = validate_entry_quotes({"ltp": 0})
    assert not check.ok
    assert check.code == "quote_unavailable"


def test_live_exit_blocked_without_traded_status() -> None:
    from unittest.mock import MagicMock

    cfg = MagicMock()
    cfg.risk.trading_mode = "LIVE"
    cfg.risk.allow_live_trading = True
    cfg.dhan.ready = True
    trade = {
        "mode": "LIVE",
        "status": "LIVE_SENT",
        "pnl": None,
        "instrument": "NIFTY",
    }
    check = validate_live_exit_allowed(trade, cfg)
    assert not check.ok
    assert check.code == "live_not_filled"


def test_duplicate_open_position_detected() -> None:
    tid = record_trade(
        mode="PAPER",
        instrument="NIFTY",
        action="BUY_CALL",
        confidence=0.6,
        option={
            "instrument": "NIFTY",
            "security_id": 999,
            "segment": "NSE_FNO",
            "quantity": 65,
            "transaction_type": "BUY",
            "option_type": "CALL",
            "strike": 24000,
        },
        signal={"action": "BUY_CALL", "price": 24000},
        status="PAPER_RECORDED",
    )
    try:
        check = validate_open_position("NIFTY", "PAPER")
        assert not check.ok
        assert check.code == "duplicate_open"

        # per-lane slot: an open BUY blocks another BUY but not a SELL
        assert not validate_open_position("NIFTY", "PAPER", action="BUY_PUT").ok
        assert validate_open_position("NIFTY", "PAPER", action="SELL_BEAR_CALL_SPREAD").ok
        # a different instrument is always free
        assert validate_open_position("BANKNIFTY", "PAPER", action="BUY_CALL").ok
        # unknown action must fail safe — block on any open position, not skip
        assert not validate_open_position("NIFTY", "PAPER", action="WEIRD_ACTION").ok
    finally:
        with connect() as db:
            db.execute("DELETE FROM trades WHERE id = ?", (tid,))


def test_buy_liquidity_gate() -> None:
    from index_ai.execution_safety import validate_buy_liquidity

    liquid = {
        "option_type": "CALL",
        "oi": 500_000,
        "volume": 40_000,
        "chain_bias": "call_heavy",
        "total_call_oi": 5_000_000,
        "total_put_oi": 4_000_000,
    }
    assert validate_buy_liquidity(liquid, "BUY_CALL").ok
    # sell actions are never gated here
    assert validate_buy_liquidity({}, "SELL_BEAR_CALL_SPREAD").ok
    # contra OI: buying calls into a put-heavy book
    contra = {**liquid, "chain_bias": "put_heavy"}
    assert validate_buy_liquidity(contra, "BUY_CALL").code == "oi_contra"
    # dead strike: chain has OI elsewhere but this leg has none
    dead = {**liquid, "oi": 0, "volume": 0}
    assert validate_buy_liquidity(dead, "BUY_CALL").code == "dead_strike"
    # empty snapshot (no chain OI at all) must not block
    assert validate_buy_liquidity({"option_type": "CALL"}, "BUY_CALL").ok
    # malformed chain totals must not throw — return ok, not an exception
    assert validate_buy_liquidity(
        {"option_type": "CALL", "oi": [1], "total_call_oi": "x,y", "chain_bias": "balanced"},
        "BUY_CALL",
    ).ok


def test_sell_lane_floor_can_reach_the_gate() -> None:
    """A plain credit setup must be able to emit below the old 0.58 base so the
    0.45 sell gate actually binds (review finding #1)."""
    from index_ai.strategies.sell_strategy import _credit_confidence

    class _R:
        width_class = "NARROW"
        day_bias = "SIDEWAYS"
        virgin_cpr = False

    plain = _credit_confidence(_R(), ema_cross=False, strategy_mode="", volume_ratio=1.0)
    assert plain <= 0.50
    # mode-specific setups still floor higher
    assert (
        _credit_confidence(_R(), ema_cross=False, strategy_mode="cpr_trend", volume_ratio=1.0)
        >= 0.58
    )


def test_full_plan_validation_passes_clean_credit(monkeypatch) -> None:
    monkeypatch.setenv("TRADING_MODE", "PAPER")
    monkeypatch.setattr(
        "index_ai.market_clock.is_trading_entries_allowed",
        lambda when=None: True,
    )
    cfg = settings()
    inst = get_instrument("NIFTY")
    signal = {
        "action": "SELL_BEAR_CALL_SPREAD",
        "confidence": 0.62,
        "strategy_mode": "ema_cross",
        "ema_aligned": "bear",
        "ema_cross": "DOWN",
        "price": 23400,
    }
    opt = _bear_call_option()
    check = validate_execution_plan(
        app_settings=cfg,
        instrument=inst,
        signal=signal,
        option=opt,
        min_confidence=0.58,
    )
    assert check.ok, check.reason


def test_iron_condor_is_never_allowed_on_india() -> None:
    check = validate_action_matches_option("SELL_IRON_CONDOR", {"structure": "IRON_CONDOR", "legs": [{}] * 4})
    assert not check.ok and check.code == "non_directional"
