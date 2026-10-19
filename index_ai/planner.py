from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from index_ai.brain.regime import TIGHTEN_SELL_STOP_KEY
from index_ai.candles import (
    latest_two_sessions,
    prepare_intraday_signal_frames,
    resample_ohlcv,
)
from index_ai.config import AppSettings, candle_interval_minutes
from index_ai.dhan import DhanClient, chart_response_to_frame
from index_ai.dhan_errors import classify_http_error
from index_ai.instruments import configured_index_keys, get_instrument
from index_ai import oi_flow_bias
from index_ai.options_oi import analyze_option_chain
from index_ai.options_expiry import pick_nearest_expiry
from index_ai.plan_builder import build_opportunity
from index_ai.strategies.candlestick_sr import intraday_candle_trend
from index_ai.strategies.pivot_points import classic_pivot_map
from index_ai.strategies.strategy_router import evaluate_dual_opportunities

INDEX_KEYS = configured_index_keys()

_BULLISH = {"BUY_CALL", "SELL_BULL_PUT_SPREAD", "SELL_ATM_PUT"}
_BEARISH = {"BUY_PUT", "SELL_BEAR_CALL_SPREAD", "SELL_ATM_CALL"}


def _pivot_target(
    previous_day, cpr_regime, action: str, spot: float
) -> tuple[float | None, str | None]:
    """Nearest prior-session pivot / CPR level in the trade's favour — a
    take-profit *reference*, recorded on the plan as option["pivot_target"] (it
    feeds the ML feature dist_pivot_target_pct). Never a stop; no exit rule
    reads it."""
    a = str(action or "").upper()
    if spot <= 0 or not (a in _BULLISH or a in _BEARISH):
        return None, None
    try:
        levels = {**classic_pivot_map(previous_day), "TC": cpr_regime.tc, "BC": cpr_regime.bc}
    except Exception:
        return None, None
    if a in _BULLISH:
        favour = [(v, k) for k, v in levels.items() if v > spot]
        pick = min(favour) if favour else None
    else:
        favour = [(v, k) for k, v in levels.items() if v < spot]
        pick = max(favour) if favour else None
    if not pick:
        return None, None
    v, k = pick
    return round(v, 2), f"{k} {v:,.0f}"


def _record_next_expiry(client, instrument, instrument_key, expiries, expiry, spot) -> None:
    """One extra option-chain call per index per minute, only when the market
    log would keep it. Spaced 3.1s after the first chain call -- Dhan allows
    about one option-chain request every 3s. Failures are ignored: this is
    data collection, never part of a trading decision."""
    import time as _time

    from index_ai.market_log import chain_due, in_background, record_chain_snapshot
    from index_ai.options_expiry import parse_expiry_date

    near = parse_expiry_date(expiry)
    later = sorted((d, e) for e in expiries if (d := parse_expiry_date(e)) and near and d > near)
    if not later or not chain_due(instrument_key, later[0][1]):
        return
    _time.sleep(3.1)
    try:
        nxt_chain = client.option_chain(instrument, later[0][1])
    except Exception:
        return
    if nxt_chain:
        in_background(record_chain_snapshot, instrument_key, later[0][1], spot, nxt_chain)


def _closes_5m(candles: Any) -> list[float]:
    try:
        from index_ai.candles import resample_ohlcv

        five = resample_ohlcv(candles, "5min")
        return [float(x) for x in five["close"].dropna().tolist()[-256:]]
    except Exception:
        return []


def plan_instrument(
    *,
    client: DhanClient,
    app_settings: AppSettings,
    instrument_key: str,
    lookback_days: int = 5,
    interval: str | None = None,
    record_next_expiry: bool = False,
) -> dict[str, Any]:
    """Dual-lane plan: candlestick buy + CPR sell (each with option chain + gates).

    ``record_next_expiry`` (scanner only): also save the following expiry's
    chain to the market log, for the lab's "switch expiry when the current
    premium is thin" test. Never used for trading here."""
    instrument = get_instrument(instrument_key)
    if instrument.underlying_security_id is None:
        return {
            "instrument": instrument.__dict__,
            "error": f"{instrument.label} security id is not configured in .env.",
        }

    iv = str(interval or candle_interval_minutes())
    now = datetime.now(ZoneInfo("Asia/Kolkata"))
    start = now - timedelta(days=lookback_days)
    data = client.intraday_history(
        instrument,
        from_date=start.strftime("%Y-%m-%d 09:15:00"),
        to_date=now.strftime("%Y-%m-%d %H:%M:%S"),
        interval=iv,
    )
    candles = chart_response_to_frame(data)
    from index_ai.strategies.strategy_params import get_strategy_params

    sp = get_strategy_params()
    ema_frame, previous = prepare_intraday_signal_frames(
        candles,
        min_ema_bars=sp.ema_slow_period + 2,
    )

    # Buy runs on the fast interval above; selling runs slower — 5m for the setup,
    # 15m for the trend and swing S&R — resampled from the same download so there
    # is no extra Dhan call. The 5m setup frame gets the same prev-day EMA warm-up
    # the buy frame does; the 15m frame keeps prev day for Supertrend warm-up.
    sell_today = sell_trend15 = None
    try:
        sell_today, _ = prepare_intraday_signal_frames(
            resample_ohlcv(candles, f"{sp.sell_setup_interval_min}min"),
            min_ema_bars=sp.ema_slow_period + 2,
        )
        sell_trend15 = resample_ohlcv(candles, f"{sp.sell_trend_interval_min}min")
    except (ValueError, KeyError):
        pass  # thin history — fall back to single-frame sell evaluation

    # Fetch the option chain BEFORE routing — the sell lane now takes its
    # direction from the OI walls + max pain (sell_strategy.evaluate_sell_signal).
    spot_now = float(ema_frame["close"].iloc[-1])
    oi_context: dict[str, Any] | None = None
    oi_fetch_error: str | None = None
    option = None
    expiry = None
    chain = None
    oi = None
    try:
        expiries = client.expiry_list(instrument)
        expiry = pick_nearest_expiry(expiries, now=now) if expiries else None
        if not expiries:
            oi_fetch_error = "Dhan returned no expiries for this index."
        elif not expiry:
            oi_fetch_error = "Could not parse a tradable expiry from Dhan."
        else:
            chain = client.option_chain(instrument, expiry)
            if not chain:
                oi_fetch_error = "Dhan option chain response was empty."
            else:
                oi = analyze_option_chain(chain, spot=spot_now, instrument=instrument)
                oi_context = oi.to_dict()
                from index_ai.market_log import in_background, record_chain_snapshot

                in_background(record_chain_snapshot, instrument_key, expiry, spot_now, chain)
                if record_next_expiry:
                    _record_next_expiry(
                        client, instrument, instrument_key, expiries, expiry, spot_now
                    )
    except Exception as exc:
        oi_fetch_error = str(classify_http_error(exc, f"{instrument_key} option chain"))

    oi_flow = None
    if oi_flow_bias.active(app_settings.risk.trading_mode):
        oi_flow = oi_flow_bias.current(instrument_key, now.strftime("%Y-%m-%d"))
    dual = evaluate_dual_opportunities(
        ema_frame,
        previous,
        allow_option_selling=app_settings.risk.allow_option_selling,
        allow_option_buying=app_settings.risk.allow_option_buying,
        sell_today=sell_today,
        sell_trend15=sell_trend15,
        oi=oi,
        oi_flow=oi_flow,
    )
    signal = dual.primary
    cpr_regime = dual.regime
    sell_regime = dual.sell_regime

    today_session, prev_session = latest_two_sessions(candles)
    regime_read: dict[str, Any] | None = None
    try:
        from index_ai.brain.regime import classify

        regime_read = classify(
            today_session, prev_session, cpr_width_pct=cpr_regime.width_pct
        ).to_dict()
    except Exception:
        regime_read = None
    try:
        intraday_trend = intraday_candle_trend(today_session, lookback=15)
    except Exception:
        intraday_trend = "RANGE"

    buy_opp = build_opportunity(
        app_settings=app_settings,
        instrument=instrument,
        signal=dual.buy,
        chain=chain,
        oi=oi,
        expiry=expiry,
        cpr_regime=cpr_regime,
        lane="buy",
    )
    sell_opp = build_opportunity(
        app_settings=app_settings,
        instrument=instrument,
        signal=dual.sell,
        chain=chain,
        oi=oi,
        expiry=expiry,
        cpr_regime=sell_regime,
        lane="sell",
    )

    open_range_pct = (regime_read or {}).get("open_range_pct")
    tighten_sell_stop = bool((regime_read or {}).get(TIGHTEN_SELL_STOP_KEY))
    for opp, opp_regime in ((buy_opp, cpr_regime), (sell_opp, sell_regime)):
        if not opp:
            continue
        sig = opp.get("signal")
        if isinstance(sig, dict):
            sig["intraday_trend"] = intraday_trend
            if open_range_pct is not None:
                sig["open_range_pct"] = open_range_pct
            sig[TIGHTEN_SELL_STOP_KEY] = tighten_sell_stop
        if not opp.get("option"):
            continue
        tgt, label = _pivot_target(
            previous,
            opp_regime,
            str((sig or {}).get("action") or ""),
            float((sig or {}).get("price") or 0),
        )
        if tgt is not None:
            opp["option"]["pivot_target"] = tgt
            opp["option"]["pivot_target_label"] = label

    opportunities: list[dict[str, Any]] = []
    for opp in (buy_opp, sell_opp):
        if opp and opp.get("plan", {}).get("allowed"):
            opportunities.append(opp)

    option = None
    capital = None
    plan: dict[str, Any] = {
        "allowed": False,
        "reason": "No option selected.",
        "mode": app_settings.risk.trading_mode,
    }
    for opp in (buy_opp, sell_opp):
        if not opp:
            continue
        if opp.get("signal", {}).get("action") == signal.action:
            plan = opp.get("plan") or plan
            option = opp.get("option")
            capital = opp.get("capital_required")
            break

    from index_ai.session_snapshot import spot_session_metrics

    spot_session = spot_session_metrics(
        today_session,
        signal=signal.to_dict(),
        regime=cpr_regime.to_dict(),
    )
    return {
        "instrument": instrument.__dict__,
        "instrument_key": instrument_key,
        "signal": signal.to_dict(),
        "buy_signal": dual.buy.to_dict(),
        "sell_signal": dual.sell.to_dict(),
        "buy_opportunity": buy_opp,
        "sell_opportunity": sell_opp,
        "opportunities": opportunities,
        "cpr_regime": cpr_regime.to_dict(),
        "regime_read": regime_read,
        "intraday_trend": intraday_trend,
        # last 256 five-minute closes of the index, for the trade brain's Chronos forecast (no extra broker call)
        "closes_5m": _closes_5m(candles),
        "oi": oi_context,
        "oi_fetch_error": oi_fetch_error,
        "expiry": expiry,
        "option": option,
        "capital_required": capital,
        "plan": plan if isinstance(plan, dict) else {},
        "candles_used": {
            "today_session": len(today_session),
            "ema_bars": len(ema_frame),
            "interval_minutes": iv,
            "sell_interval_minutes": sp.sell_setup_interval_min if sell_today is not None else iv,
            "trend_interval_minutes": sp.sell_trend_interval_min,
            "from": str(candles.iloc[0]["datetime"]) if not candles.empty else None,
            "to": str(candles.iloc[-1]["datetime"]) if not candles.empty else None,
        },
        "spot_session": spot_session,
    }
