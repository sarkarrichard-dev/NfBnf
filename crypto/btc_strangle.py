"""BTC "US-session-skip" short strangle — paper only.

From the YouTube video logged 2026-09-29 (transcript reviewed 2026-10-03). BTC
swings hardest in the first hours after the US open, so the video skips that
window and sells premium afterwards:

  * Enter once a night, after 22:45 IST (the 18:00-22:30 IST US-open stretch is
    skipped). Sell the call and the put at equal distance from spot.
  * Distance = ``btc_strangle_range_mult`` (1.8) x the ATM straddle price on the
    NEAREST expiry — the market's own guess at the one-day range.
  * Trade the SECOND-nearest expiry (the nearest one has already lost most of
    its premium by then, so skipping it sells a fatter premium).
  * Each leg has its OWN stop at ``btc_strangle_sl_mult`` (2.0) x that leg's
    entry premium; one side stopping does not close the other. There is no
    take-profit — whatever is left is closed just before that expiry settles.

A new strangle opens every night and each is held ~42 hours, so positions
overlap exactly like the video's daily trades. Each one lives in its own state
slot, ``btc_us_skip_strangle:BTCUSD:<entry day>``, in the shared
``crypto_state.json`` / ``crypto_journal.jsonl`` (so it appears in the
per-(strategy, instrument) scorecard like every other lane).

**Paper only, no live path.** ``crypto/executor.py`` only places single-leg perp
orders; nothing here can reach an exchange. Legs are two naked short options
(unhedged), unlike this project's usual 2-leg-hedged rule — tested anyway at
Richard's request.

ponytail: fills are read from ``mark_price`` (no bid/ask crossing and no
slippage modelled — the video's own backtest charged 5%, so real results will
look worse), stops are checked once per ~60s scan (a fast move can overshoot
the 2x level), and fees reuse the straddle lane's convention (taker rate on
each leg's underlying notional, opening and closing, i.e. 4x one leg).
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from crypto import journal
from crypto.btc_straddle import _already_journalled, _fx_rate, _leg_price, legs_view, option_fees
from crypto.config import crypto_settings
from crypto.delta import options as delta_options
from crypto.delta.client import DeltaClient
from crypto.session import IST, in_ny_window
from index_ai import notify, tenant

logger = logging.getLogger(__name__)

STRATEGY = "btc_us_skip_strangle"
ASSET = "BTCUSD"
_LEGS = ("call", "put")
_STRIKE_TOLERANCE = 0.25  # of the target distance; nearest listed strike must be this close


def enabled() -> bool:
    return crypto_settings().btc_strangle_enabled


def _key(day: str) -> str:
    return f"{STRATEGY}:{ASSET}:{day}"


def is_strangle_position(pos: dict[str, Any]) -> bool:
    return pos.get("strategy") == STRATEGY


def _btc_qty(pos: dict[str, Any]) -> float:
    """BTC of underlying per leg: contracts x BTC per contract."""
    return float(pos["size"]) * float(pos["contract_value"])


def _credit(pos: dict[str, Any]) -> float:
    return (float(pos["call_entry"]) + float(pos["put_entry"])) * _btc_qty(pos)


def unrealized(pos: dict[str, Any], client: DeltaClient) -> dict[str, Any]:
    """Live P&L for one open strangle in the shape the dashboard's positions
    endpoint expects. A leg already stopped is priced at its stop fill, the
    other at its live mark; a dead quote gives None, never a fake 0."""
    debit_per_btc = 0.0
    live: dict[str, float | None] = {}
    now_px: dict[str, float] = {}
    for leg in _LEGS:
        px = pos.get(f"{leg}_exit")
        if px is None:
            px = live[leg] = _leg_price(pos[f"{leg}_symbol"], client)
        if px is not None:
            debit_per_btc += float(px)
            now_px[leg] = float(px)
    legs = legs_view(pos, live)
    entry_price = round(float(pos["call_entry"]) + float(pos["put_entry"]), 2)
    if any(leg["mark"] is None for leg in legs):
        return {
            "mark": None,
            "unrealized_usd": None,
            "unrealized_inr": None,
            "unrealized_pct": None,
            "entry_price": entry_price,
            "legs": legs,
        }
    credit = _credit(pos)
    gross = credit - debit_per_btc * _btc_qty(pos)
    cost = option_fees(pos, now_px["call"], now_px["put"])
    upnl = gross - cost
    return {
        "mark": round(debit_per_btc, 2),
        "unrealized_usd": round(upnl, 2),
        "unrealized_inr": round(upnl * _fx_rate(), 0),
        "unrealized_pct": round(upnl / credit * 100.0, 2) if credit else None,
        "unrealized_gross_usd": round(gross, 2),
        "accrued_cost_usd": round(cost, 2),
        "entry_price": entry_price,
        "legs": legs,
    }


def scan_btc_strangle_paper(client: DeltaClient | None = None) -> list[dict[str, Any]]:
    """Called on the same ~60s cadence as the other crypto scans. Never raises."""
    s = crypto_settings()
    # switched off = no NEW entries, but open strangles keep their stops/deadline
    if not s.btc_strangle_enabled and not any(
        k.startswith(f"{STRATEGY}:") for k in journal.load_state()
    ):
        return []
    own = client is None
    client = client or DeltaClient(s)
    try:
        # same shared-file lock every other writer of crypto_state.json holds
        from crypto.lanes import _STATE_LOCK

        with _STATE_LOCK:
            return _scan(s, client, now=datetime.now(timezone.utc))
    except Exception as exc:
        logger.warning("btc_strangle scan aborted", exc_info=True)
        return [{"event": "error", "strategy": STRATEGY, "asset": ASSET, "error": str(exc)}]
    finally:
        if own:
            client.close()


def _scan(s, client: DeltaClient, *, now: datetime) -> list[dict[str, Any]]:
    st = journal.load_state()
    events: list[dict[str, Any]] = []
    dirty = False
    today = now.astimezone(IST).date().isoformat()  # the window is IST, so is the night

    for key in [k for k in st if k.startswith(f"{STRATEGY}:")]:
        slot = dict(st.get(key) or {})
        pos = slot.get("position")
        if not pos:
            if key != _key(today):  # a finished night's empty slot — drop it
                st.pop(key, None)
                dirty = True
            continue
        had_exit = {leg: pos.get(f"{leg}_exit") is not None for leg in _LEGS}
        try:
            close = _manage_position(pos, client, now)  # mutates pos (marks, leg stops)
        except Exception:
            logger.warning("btc_strangle: managing %s failed", key, exc_info=True)
            continue  # one bad position must not block the others
        slot["position"] = pos if close is None else None
        st[key] = slot
        for leg in _LEGS:  # a leg that just hit its own stop (the other stays open)
            if not had_exit[leg] and pos.get(f"{leg}_exit_reason") == "stop_loss":
                loss = (float(pos[f"{leg}_exit"]) - float(pos[f"{leg}_entry"])) * _btc_qty(pos)
                logger.info("btc_strangle leg stopped | %s %s loss=$%.2f", key, leg, -loss)
                events.append({"strategy": STRATEGY, "asset": ASSET, "event": "leg_stop", "leg": leg, "loss_usd": round(-loss, 2)})
                journal.save_state(st)  # persist the stop before alerting about it
                notify.crypto_strangle_leg_stopped(pos, leg, loss)
        if close is None:
            dirty = True
            events.append({"strategy": STRATEGY, "asset": ASSET, "event": "hold", "key": key})
            continue
        row = _build_exit_row(pos, close)
        journal.save_state(st)  # persist the close before journalling it
        dirty = False
        if not _already_journalled(row["exit_id"]):
            journal.journal(row)
            notify.crypto_strangle_closed(row)
        events.append(
            {
                "strategy": STRATEGY,
                "asset": ASSET,
                "event": "exit",
                "reason": close["reason"],
                "pnl_usd": row["pnl_usd"],
            }
        )

    if dirty:  # persist leg stops before any entry attempt that could raise
        journal.save_state(st)
        dirty = False
    entered = False
    if not s.btc_strangle_enabled:
        pass
    elif tenant.paused():  # subscriber's pause (D-03): no new strangle; open legs were managed above
        events.append(
            {"strategy": STRATEGY, "asset": ASSET, "event": "wait", "reason": "paused by you"}
        )
    elif not in_ny_window(s.btc_strangle_entry_start, s.btc_strangle_entry_end, now):
        events.append(
            {
                "strategy": STRATEGY,
                "asset": ASSET,
                "event": "wait",
                "reason": f"outside entry window {s.btc_strangle_entry_start}"
                f"-{s.btc_strangle_entry_end} IST",
            }
        )
    elif _key(today) in st:
        events.append(
            {
                "strategy": STRATEGY,
                "asset": ASSET,
                "event": "wait",
                "reason": "already entered today",
            }
        )
    else:
        try:
            entry = _try_entry(s, client, now)
        except Exception as exc:
            logger.warning("btc_strangle: entry failed", exc_info=True)
            entry = _wait(f"entry error: {exc}")
        events.append(entry["event"])
        if entry.get("position") is not None:
            st[_key(today)] = {"position": entry["position"]}
            dirty = entered = True
    if dirty:
        journal.save_state(st)
    if entered:
        notify.crypto_strangle_opened(st[_key(today)]["position"])
    return events


def _manage_position(
    pos: dict[str, Any], client: DeltaClient, now: datetime
) -> dict[str, Any] | None:
    """Stop each still-open leg on its own; close what is left at the deadline.
    Returns a close dict only when the whole strangle is finished."""
    settlement = datetime.fromisoformat(pos["settlement"])
    deadline = datetime.fromisoformat(pos["exit_deadline"])
    marks = {leg: _leg_price(pos[f"{leg}_symbol"], client) for leg in _LEGS}
    for leg in _LEGS:
        if marks[leg] is not None:
            pos[f"last_{leg}_mark"] = marks[leg]

    for leg in _LEGS:
        m = marks[leg]
        if pos.get(f"{leg}_exit") is None and m is not None:
            if m >= float(pos[f"{leg}_entry"]) * float(pos["sl_mult"]):
                pos[f"{leg}_exit"] = m
                pos[f"{leg}_exit_reason"] = "stop_loss"
                pos[f"{leg}_exit_time"] = now.isoformat()

    if now >= deadline:
        reason = "expiry" if now >= settlement else "time_exit"
        for leg in _LEGS:
            if pos.get(f"{leg}_exit") is None:
                # a quote that died at the deadline falls back to the last mark
                # actually seen, never a fabricated "worthless" 0.0
                pos[f"{leg}_exit"] = (
                    marks[leg] if marks[leg] is not None else pos[f"last_{leg}_mark"]
                )
                pos[f"{leg}_exit_estimated"] = marks[leg] is None
                pos[f"{leg}_exit_reason"] = reason
                pos[f"{leg}_exit_time"] = now.isoformat()

    if any(pos.get(f"{leg}_exit") is None for leg in _LEGS):
        return None
    stopped = sum(pos[f"{leg}_exit_reason"] == "stop_loss" for leg in _LEGS)
    if stopped == 2:
        why = "stop_loss_both"
    elif stopped == 1:
        why = "stop_loss_one_leg"
    else:
        why = pos["call_exit_reason"]  # time_exit or expiry
    return {"reason": why, "exit_time": now.isoformat()}


def close_manual(pos: dict[str, Any], client: DeltaClient, now: datetime) -> dict[str, Any]:
    """Dashboard "Close": every still-open leg at its live price right now (a leg that
    already hit its stop keeps its stop fill). Raises ValueError if a quote is dead --
    a manual close never guesses a price. Mutates ``pos`` only once all quotes are in."""
    marks = {
        leg: _leg_price(pos[f"{leg}_symbol"], client)
        for leg in _LEGS
        if pos.get(f"{leg}_exit") is None
    }
    if any(m is None for m in marks.values()):
        raise ValueError("no live quote for the option legs -- try again in a moment")
    for leg, m in marks.items():
        pos[f"{leg}_exit"] = m
        pos[f"{leg}_exit_reason"] = "manual_close"
        pos[f"{leg}_exit_time"] = now.isoformat()
    return {"reason": "manual close", "exit_time": now.isoformat()}


def _wait(reason: str) -> dict[str, Any]:
    return {"event": {"strategy": STRATEGY, "asset": ASSET, "event": "wait", "reason": reason}}


def _try_entry(s, client: DeltaClient, now: datetime) -> dict[str, Any]:
    spot = _leg_price(ASSET, client)
    if not spot:
        return _wait("no BTC spot price")
    settlements = delta_options.upcoming_settlements(client, now=now)
    if len(settlements) < 2:
        return _wait("need two live BTC option expiries (skip the nearest, trade the next)")
    near, target = settlements[0], settlements[1]

    # the nearest expiry's ATM straddle price is the market's own one-day range
    atm_call = delta_options.leg_on_expiry(client, near, is_call=True, target_strike=spot)
    atm_put = (
        delta_options.leg_on_expiry(client, near, is_call=False, target_strike=atm_call.strike)
        if atm_call
        else None
    )
    if not atm_call or not atm_put:
        return _wait("no ATM options on the nearest expiry")
    atm_call_px, atm_put_px = (
        _leg_price(atm_call.symbol, client),
        _leg_price(atm_put.symbol, client),
    )
    if not atm_call_px or not atm_put_px:
        return _wait("no live quote for the ATM range legs")
    range_usd = atm_call_px + atm_put_px
    distance = s.btc_strangle_range_mult * range_usd

    call = delta_options.leg_on_expiry(client, target, is_call=True, target_strike=spot + distance)
    put = delta_options.leg_on_expiry(client, target, is_call=False, target_strike=spot - distance)
    if not call or not put or not (call.strike > spot > put.strike):
        return _wait("no listed strikes that far out on the second expiry")
    # the nearest listed strike can sit far from the target on a sparse ladder --
    # that would be a different trade from the video's 1.8x-range strangle
    if max(abs(call.strike - (spot + distance)), abs(put.strike - (spot - distance))) > (
        _STRIKE_TOLERANCE * distance
    ):
        return _wait("listed strikes too far from the 1.8x-range target on the second expiry")
    call_px, put_px = _leg_price(call.symbol, client), _leg_price(put.symbol, client)
    if not call_px or not put_px:
        return _wait("no live quote for the strangle legs")

    size = max(1, round(s.btc_strangle_size_btc / max(call.contract_value, 1e-9)))
    total_credit = (call_px + put_px) * size * call.contract_value
    deadline = target - timedelta(minutes=s.btc_strangle_exit_minutes_before)
    position = {
        "strategy": STRATEGY,
        "asset": ASSET,
        "side": "short",
        "call_symbol": call.symbol,
        "put_symbol": put.symbol,
        "call_strike": call.strike,
        "put_strike": put.strike,
        "call_entry": call_px,
        "put_entry": put_px,
        "last_call_mark": call_px,
        "last_put_mark": put_px,
        "call_exit": None,
        "put_exit": None,
        "size": size,
        "total_credit": total_credit,
        "sl_mult": s.btc_strangle_sl_mult,
        "range_usd": range_usd,
        "entry_time": now.isoformat(),
        "opened_at": now.isoformat(),
        "settlement": target.isoformat(),
        "exit_deadline": deadline.isoformat(),
        "day": now.astimezone(IST).date().isoformat(),
        "entry_spot": spot,
        "contract_value": call.contract_value,
    }
    return {
        "position": position,
        "event": {
            "strategy": STRATEGY,
            "asset": ASSET,
            "event": "enter",
            "side": "short_strangle",
            "reason": f"strangle sold: {call.symbol} + {put.symbol} "
            f"(±{distance:,.0f} from spot {spot:,.0f}), credit ${total_credit:.2f} "
            f"for {size} contract(s)",
        },
    }


def _build_exit_row(pos: dict[str, Any], close: dict[str, Any]) -> dict[str, Any]:
    call_exit, put_exit = float(pos["call_exit"]), float(pos["put_exit"])
    credit = _credit(pos)
    exit_debit = (call_exit + put_exit) * _btc_qty(pos)
    gross = credit - exit_debit
    fees = option_fees(pos, call_exit, put_exit)
    pnl = gross - fees
    fx = _fx_rate()
    return {
        "venue": "delta",
        "day": pos["day"],
        "strategy": STRATEGY,
        "asset": ASSET,
        "mode": "paper",
        "call_symbol": pos["call_symbol"],
        "put_symbol": pos["put_symbol"],
        "call_strike": pos["call_strike"],
        "put_strike": pos["put_strike"],
        "size": pos["size"],
        "entry_spot": pos.get("entry_spot"),
        "call_entry": pos["call_entry"],
        "put_entry": pos["put_entry"],
        "call_exit": call_exit,
        "put_exit": put_exit,
        "call_exit_reason": pos["call_exit_reason"],
        "put_exit_reason": pos["put_exit_reason"],
        "opened_at": pos["opened_at"],
        "entry_time": pos["entry_time"],
        "exit_time": close["exit_time"],
        "closed_at": datetime.now(timezone.utc).isoformat(),
        "total_credit_usd": round(credit, 4),
        "exit_debit_usd": round(exit_debit, 4),
        "gross_usd": round(gross, 4),
        "fees_usd": round(fees, 4),
        "pnl_usd": round(pnl, 4),
        "pnl_inr": round(pnl * fx, 2),
        "fx_usdinr": round(fx, 4),
        "exit_reason": close["reason"],
        "exit_estimated": bool(pos.get("call_exit_estimated") or pos.get("put_exit_estimated")),
        "exit_id": f"{STRATEGY}:{ASSET}:{pos['entry_time']}:{pos['opened_at']}",
    }
