from __future__ import annotations

from typing import Any

from index_ai.config import RiskSettings
from index_ai.instruments import IndexInstrument, get_instrument
from index_ai.risk_policy import MAX_LOSS_PER_TRADE_RUPEES_PER_LOT, max_loss_per_trade
from index_ai.strategies.strategy_params import StrategyParams, get_strategy_params


def _direction_for_action(action: str, transaction_type: str) -> int:
    """+1 = index up helps the position, -1 = index down helps."""
    action = action.upper()
    tx = transaction_type.upper()
    if action == "BUY_CALL":
        return 1 if tx == "BUY" else -1
    if action == "BUY_PUT":
        return -1 if tx == "BUY" else 1
    if action == "SELL_BULL_PUT_SPREAD":
        return 1 if tx == "SELL" else -1
    if action == "SELL_BEAR_CALL_SPREAD":
        return -1 if tx == "SELL" else 1
    if action == "SELL_IRON_CONDOR":
        return 0
    if action == "SELL_ATM_PUT":
        return 1 if tx == "SELL" else -1
    if action == "SELL_ATM_CALL":
        return -1 if tx == "SELL" else 1
    return 1


def init_trail_meta(
    *,
    entry_index_price: float,
    action: str,
    transaction_type: str,
    instrument: IndexInstrument,
    supertrend_direction: int = 0,
    supertrend_stop: float = 0.0,
) -> dict[str, Any]:
    """
    Two-phase trail:
    - Before activation: wide initial stop only (avoids 1-pt noise exits).
    - After activation: trail `trail_distance_points` behind favorable extreme.
    """
    direction = _direction_for_action(action, transaction_type)
    activation = instrument.trail_activation_points
    distance = instrument.trail_distance_points
    initial = instrument.initial_stop_points

    if direction > 0:
        initial_stop = entry_index_price - initial
    else:
        initial_stop = entry_index_price + initial

    from index_ai.profit_trail import attach_profit_trail_meta

    meta = {
        "entry_index_price": entry_index_price,
        "anchor_index_price": entry_index_price,
        "stop_index_price": initial_stop,
        "trail_armed": False,
        "trail_activation_points": activation,
        "trail_distance_points": distance,
        "initial_stop_points": initial,
        "direction": direction,
        "instrument": instrument.key,
        "supertrend_direction": int(supertrend_direction),
        "supertrend_stop": float(supertrend_stop or 0),
    }
    return attach_profit_trail_meta(meta)


def check_supertrend_exit(
    meta: dict[str, Any],
    current_index_price: float,
    fresh: dict[str, Any] | None,
    params: StrategyParams | None = None,
) -> tuple[bool, str | None]:
    cfg = params or get_strategy_params()
    if not cfg.exit_on_supertrend_flip:
        return False, None
    entry_dir = int(meta.get("supertrend_direction") or 0)
    if entry_dir == 0:
        return False, None

    snap = fresh if fresh and fresh.get("ready") else None
    if snap:
        if int(snap["direction"]) != entry_dir:
            return True, "Supertrend flipped against position."
        stop = float(snap["stop"])
    else:
        stop = float(meta.get("supertrend_stop") or 0)
        if stop <= 0:
            return False, None

    if entry_dir == 1 and current_index_price < stop:
        return True, f"Price {current_index_price:g} below Supertrend stop {stop:g}."
    if entry_dir == -1 and current_index_price > stop:
        return True, f"Price {current_index_price:g} above Supertrend stop {stop:g}."
    return False, None


def update_trail(meta: dict[str, Any], current_index_price: float) -> dict[str, Any]:
    direction = int(meta.get("direction") or 1)
    entry = float(meta.get("entry_index_price") or current_index_price)
    initial = float(meta.get("initial_stop_points") or 100.0)
    if direction == 0:
        move = abs(current_index_price - entry)
        hit = move >= initial
        return {
            **meta,
            "trail_armed": False,
            "anchor_index_price": entry,
            "stop_index_price": entry,
            "last_index_price": current_index_price,
            "favorable_move": round(move, 2),
            "hit": hit,
        }

    # `or 25.0` read the buy trail's activation of 0 ("trail from the first
    # point", Richard 2026-09-24) as 25, so the stop sat still for the first
    # 25 favourable points. Only a missing value falls back now.
    _act = meta.get("trail_activation_points")
    activation = 25.0 if _act is None else float(_act)
    distance = float(meta.get("trail_distance_points") or 40.0)
    initial = float(meta.get("initial_stop_points") or 100.0)
    entry = float(meta.get("entry_index_price") or current_index_price)
    armed = bool(meta.get("trail_armed"))
    anchor = float(meta.get("anchor_index_price") or entry)

    favorable_move = (current_index_price - entry) * direction

    if not armed:
        if favorable_move >= activation:
            armed = True
            anchor = current_index_price
        else:
            if direction > 0:
                stop = entry - initial
                hit = current_index_price <= stop
            else:
                stop = entry + initial
                hit = current_index_price >= stop
            return {
                **meta,
                "trail_armed": False,
                "anchor_index_price": anchor,
                "stop_index_price": stop,
                "last_index_price": current_index_price,
                "favorable_move": round(favorable_move, 2),
                "hit": hit,
            }

    if direction > 0:
        if current_index_price > anchor:
            anchor = current_index_price
        stop = anchor - distance
        hit = current_index_price <= stop
    else:
        if current_index_price < anchor:
            anchor = current_index_price
        stop = anchor + distance
        hit = current_index_price >= stop

    return {
        **meta,
        "trail_armed": True,
        "anchor_index_price": anchor,
        "stop_index_price": stop,
        "last_index_price": current_index_price,
        "favorable_move": round(favorable_move, 2),
        "hit": hit,
    }


def _is_long_premium(action: str, transaction_type: str) -> bool:
    return action.upper() in ("BUY_CALL", "BUY_PUT") and transaction_type.upper() == "BUY"


def trade_loss_limit(trade: dict[str, Any]) -> tuple[int, float]:
    """(lots, rupee loss limit) for one open trade: Rs 3,000 per lot x the lots it was opened with."""
    option = trade.get("option") or {}
    inst = get_instrument(str(trade.get("instrument") or option.get("instrument") or "NIFTY"))
    qty = int(option.get("quantity") or 0)
    lots = max(1, round(qty / inst.lot_size)) if qty > 0 and inst.lot_size else 1
    return lots, max_loss_per_trade(lots)


def max_loss_exit(trade: dict[str, Any]) -> str | None:
    """Rupee hard stop for any open trade: once its mark-to-market loss reaches
    max_loss_per_trade_rupees per lot (x the trade's own lots) the trade must exit. Returns the exit
    reason, or None. No mark-to-market yet (price fetch failed) means no verdict this check; the
    index trails and the end-of-day close still apply."""
    mtm = (trade.get("option") or {}).get("mtm_pnl")
    if mtm is None:
        return None
    lots, limit = trade_loss_limit(trade)
    if float(mtm) <= -limit:
        return (
            f"Max loss per trade: \u20b9{float(mtm):,.0f} reached the \u20b9{limit:,.0f} limit "
            f"(\u20b9{MAX_LOSS_PER_TRADE_RUPEES_PER_LOT:,.0f} per lot x {lots})."
        )
    return None


def evaluate_open_trade(
    trade: dict[str, Any],
    current_index_price: float,
    risk: RiskSettings,
    *,
    fresh_supertrend: dict[str, Any] | None = None,
) -> dict[str, Any]:
    from index_ai.strategies.credit_spread import evaluate_credit_open_trade, is_credit_option

    option = trade.get("option") or {}
    if is_credit_option(option):
        return evaluate_credit_open_trade(
            trade,
            current_index_price,
            risk,
            fresh_supertrend=fresh_supertrend,
        )

    signal = trade.get("signal") or {}
    action = str(trade.get("action") or signal.get("action") or "")
    tx = str(option.get("transaction_type") or "BUY")
    entry = float(signal.get("price") or current_index_price)
    instrument_key = str(trade.get("instrument") or option.get("instrument") or "NIFTY")
    instrument = get_instrument(instrument_key)

    meta = option.get("trail_meta")
    if not meta or "trail_armed" not in meta:
        meta = init_trail_meta(
            entry_index_price=entry,
            action=action,
            transaction_type=tx,
            instrument=instrument,
        )
    updated = update_trail(meta, current_index_price)
    if fresh_supertrend and fresh_supertrend.get("ready"):
        updated = {
            **updated,
            "supertrend_stop": float(fresh_supertrend["stop"]),
            "supertrend_direction": int(fresh_supertrend["direction"]),
        }

    st_hit, st_reason = check_supertrend_exit(updated, current_index_price, fresh_supertrend)
    if _is_long_premium(action, tx):
        # Buys are decided by Richard's 1:1 index trail and the 15:10 close
        # only (2026-09-28): on 2026-09-25 the Supertrend backstop closed both
        # buys 2 and 4 minutes after entry, before the 25/55-pt trail could act.
        st_hit, st_reason = False, None
    trail_hit = bool(updated.get("hit"))
    mtm = option.get("mtm_pnl")
    profit_hit = False
    profit_reason: str | None = None

    if mtm is not None:
        # D-05: the rupee profit-giveback trail stays as profit protection
        # beside the 1:1 index trail.
        from index_ai.profit_trail import evaluate_profit_trail

        updated, profit_hit, profit_reason = evaluate_profit_trail(updated, float(mtm))

    loss_msg = max_loss_exit(trade)
    should_exit = trail_hit or st_hit or profit_hit or loss_msg is not None

    armed = updated.get("trail_armed")
    if loss_msg:
        exit_msg = loss_msg
    elif profit_hit and profit_reason:
        exit_msg = profit_reason
    elif st_hit and st_reason:
        exit_msg = st_reason
    elif armed:
        dist = instrument.trail_distance_points
        exit_msg = (
            f"Trailing stop armed — {dist:g} index pts behind peak at {current_index_price:g}"
        )
    else:
        init_pts = instrument.initial_stop_points
        exit_msg = f"Initial stop ({init_pts:g} index pts) hit at {current_index_price:g}"

    return {
        "trade_id": trade.get("id"),
        "instrument": trade.get("instrument"),
        "action": action,
        "transaction_type": tx,
        "current_index_price": current_index_price,
        "trail": updated,
        "should_exit": should_exit,
        "exit_reason": exit_msg if should_exit else None,
        "supertrend_exit": st_hit,
        "profit_trail_exit": profit_hit,
        "max_loss_exit": loss_msg is not None,
    }
