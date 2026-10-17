"""
Live paper-trading for the directional futures strategy.

Runs inside the scanner loop. Each tick pulls recent 5m + 15m spot candles, runs
the same engine as the backtest, and journals paper LONG/SHORT positions. State
in memory/futures_paper.json, closed trades in memory/futures_journal.jsonl.
Deliberately separate from the options executor / journal, which are option-legs
shaped.

Two universes, each behind its own toggle:
  * ENABLE_FUTURES_PAPER       — the 3 indices (FUTURES_PAPER_INSTRUMENTS)
  * ENABLE_STOCK_FUTURES_PAPER — the 20-name NSE stock-futures universe
For a stock the "spot" is the cash-equity candle (near-month basis is small and
decays to zero by expiry); point-based stops scale to the stock's daily ATR.
The backtest verdict on this signal is negative for both — this lane is forward
paper only, never wired to live orders.
"""

from __future__ import annotations

import json
import os
import threading
import time
from datetime import timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd

from index_ai import tenant
from index_ai.config import MEMORY_DIR, TENANT_DIR, settings
from index_ai.dhan import DhanClient, chart_response_to_frame
from index_ai.instruments import get_instrument
from index_ai.market_clock import now_ist, now_ist_iso
from index_ai.candle_cache import to_ist_session_frame
from index_ai.charges import futures_round_trip_rupees, futures_slippage_rupees
from index_ai.strategies.futures.config import FuturesConfig, config_for, with_overrides
from index_ai.strategies.futures.engine import FLAT, LONG, entry_trigger, trend_read
from index_ai.strategies.futures.price_trail import PriceTrailLevels, update_price_trail
from index_ai.strategies.futures.stock_config import daily_atr, stock_config
from index_ai.strategies.futures.stock_universe import STOCK_FUTURES_UNIVERSE, load_universe_meta

IST = ZoneInfo("Asia/Kolkata")
STATE_PATH = TENANT_DIR / "futures_paper.json"
JOURNAL_PATH = TENANT_DIR / "futures_journal.jsonl"
_ATR_PATH = MEMORY_DIR / "stock_atr.json"

# per-run caches, all fail-open
_STOCK_META: dict[str, dict[str, int]] = {}
_ATR_TODAY: dict[str, float] = {}
_FRAME_CACHE: dict[tuple[str, str], tuple[float, pd.DataFrame]] = {}
_FRAME_TTL_S = 240.0  # a 5m bar closes every 5 min — don't re-pull faster than that

# Guards read-modify-write on futures_paper.json — the periodic scan and a
# manual Close click can otherwise race: both read the same state, both write
# their own copy, and whichever save lands last silently discards the other's.
_STATE_LOCK = threading.Lock()


def _stock_meta() -> dict[str, dict[str, int]]:
    global _STOCK_META
    if not _STOCK_META:
        try:
            _STOCK_META = load_universe_meta()
        except Exception:
            _STOCK_META = {}
    return _STOCK_META


def _is_stock(key: str) -> bool:
    return key.upper() in STOCK_FUTURES_UNIVERSE


def stock_paper_enabled() -> bool:
    return os.getenv("ENABLE_STOCK_FUTURES_PAPER", "true").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def enabled() -> bool:
    return os.getenv("ENABLE_FUTURES_PAPER", "true").strip().lower() in {"1", "true", "yes", "on"}


def instruments() -> list[str]:
    """The configured indices (if ENABLE_FUTURES_PAPER) plus the stock universe
    (if ENABLE_STOCK_FUTURES_PAPER). FUTURES_PAPER_INSTRUMENTS defaults empty, so
    the default lane is the 20 stocks; add "NIFTY,BANKNIFTY" there for indices."""
    from index_ai.instruments import index_paused

    out: list[str] = []
    if enabled():
        raw = os.getenv("FUTURES_PAPER_INSTRUMENTS", "")
        out += [
            x.strip().upper() for x in raw.split(",") if x.strip() and not index_paused(x.strip())
        ]
    if stock_paper_enabled():
        out += [s for s in STOCK_FUTURES_UNIVERSE if s in _stock_meta()]
    return out


def _stock_instrument(key: str):
    """Hand-built IndexInstrument for an NSE cash-equity security (candle fetch
    reads only security_id / segment / instrument_type)."""
    from index_ai.instruments import IndexInstrument

    m = _stock_meta()[key.upper()]
    return IndexInstrument(
        key=key.upper(),
        label=key.upper(),
        underlying_security_id=int(m["security_id"]),
        underlying_segment="NSE_EQ",
        instrument_type="EQUITY",
        option_segment="NSE_FNO",
        strike_step=1,
        lot_size=int(m["lot_size"]),
        trail_activation_points=0.0,
        trail_distance_points=0.0,
        initial_stop_points=0.0,
    )


def _load_atr_cache() -> dict[str, Any]:
    try:
        return json.loads(_ATR_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def warm_stock_atr(client: DhanClient) -> None:
    """Populate _ATR_TODAY for every stock — one daily-candle fetch per name per
    IST day, cached on disk. Fail-open: a missing ATR falls back in _cfg."""
    if not stock_paper_enabled():
        return
    today = now_ist().date().isoformat()
    cache = _load_atr_cache()
    changed = False
    for sym in (s for s in STOCK_FUTURES_UNIVERSE if s in _stock_meta()):
        row = cache.get(sym) or {}
        if row.get("date") == today and row.get("atr"):
            _ATR_TODAY[sym] = float(row["atr"])
            continue
        try:
            now = now_ist()
            raw = client.historical_daily(
                _stock_instrument(sym),
                from_date=(now - timedelta(days=120)).strftime("%Y-%m-%d"),
                to_date=now.strftime("%Y-%m-%d"),
            )
            atr = daily_atr(chart_response_to_frame(raw))
            if atr > 0:
                _ATR_TODAY[sym] = atr
                cache[sym] = {"atr": round(atr, 2), "date": today}
                changed = True
        except Exception:
            continue
    if changed:
        try:
            MEMORY_DIR.mkdir(parents=True, exist_ok=True)
            _ATR_PATH.write_text(json.dumps(cache, indent=2), encoding="utf-8")
        except OSError:
            pass


def _cfg(key: str) -> FuturesConfig:
    if _is_stock(key):
        m = _stock_meta().get(key.upper(), {})
        atr = _ATR_TODAY.get(key.upper()) or 15.0  # fallback if the daily fetch failed
        cfg = stock_config(key, int(m.get("lot_size") or 1), atr)
    else:
        cfg = config_for(key)
    ov: dict[str, Any] = {}
    for field in cfg.__dataclass_fields__:
        env = os.getenv(f"FUT_{field.upper()}")
        if env is None:
            continue
        cur = getattr(cfg, field)
        try:
            ov[field] = (
                type(cur)(env) if not isinstance(cur, bool) else env.lower() in {"1", "true", "yes"}
            )
        except Exception:
            pass
    return with_overrides(cfg, **ov) if ov else cfg


def _load_state() -> dict[str, Any]:
    if STATE_PATH.is_file():
        try:
            return json.loads(STATE_PATH.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def _save_state(state: dict[str, Any]) -> None:
    TENANT_DIR.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(json.dumps(state, indent=2, default=str), encoding="utf-8")


def _journal(trade: dict[str, Any]) -> None:
    TENANT_DIR.mkdir(parents=True, exist_ok=True)
    with JOURNAL_PATH.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(trade, default=str) + "\n")


def _fetch(client: DhanClient, key: str, interval: str, days: int = 6) -> pd.DataFrame:
    # a 5m bar closes every 5 min — with a 20-stock universe, don't re-pull the
    # same window every scan cycle. 6 calendar days, not 2: tick() needs the
    # last TWO real trading sessions, and a 2-day window silently finds only
    # one (net "need_two_sessions" on every instrument, no error logged) the
    # first trading day after a market holiday or a holiday next to a weekend
    # — confirmed live 2026-09-15, the day after the 2026-09-14 NSE holiday.
    ck = (key.upper(), interval)
    hit = _FRAME_CACHE.get(ck)
    if hit and time.monotonic() - hit[0] < _FRAME_TTL_S:
        return hit[1]

    inst = _stock_instrument(key) if _is_stock(key) else get_instrument(key)
    now = now_ist()
    start = now - timedelta(days=days)
    raw = client.intraday_history(
        inst,
        from_date=start.strftime("%Y-%m-%d 09:15:00"),
        to_date=now.strftime("%Y-%m-%d %H:%M:%S"),
        interval=interval,
    )
    frame = to_ist_session_frame(chart_response_to_frame(raw))
    _FRAME_CACHE[ck] = (time.monotonic(), frame)
    return frame


def _sessions(df: pd.DataFrame) -> dict[Any, pd.DataFrame]:
    if df.empty:
        return {}
    df = df.copy()
    df["_d"] = pd.to_datetime(df["datetime"]).dt.date
    return {d: g.drop(columns="_d").reset_index(drop=True) for d, g in df.groupby("_d")}


def _close(
    pos: dict[str, Any], px: float, reason: str, cfg: FuturesConfig, state: dict[str, Any]
) -> dict[str, Any]:
    d = 1 if pos["dir"] == "LONG" else -1
    pts = (px - pos["entry"]) * d
    gross = pts * cfg.lot_size
    cost = futures_round_trip_rupees(pos["entry"], cfg.lot_size, cfg.key) + futures_slippage_rupees(
        cfg.lot_size, cfg.key
    )
    trade = {
        "instrument": cfg.key,
        "mode": "PAPER",
        "direction": pos["dir"],
        "lot_size": cfg.lot_size,
        "entry_time": pos["entry_time"],
        "entry": round(pos["entry"], 2),
        "exit_time": now_ist_iso(),
        "exit": round(px, 2),
        "exit_reason": reason,
        "points": round(pts, 2),
        "gross_rupees": round(gross, 2),
        "friction_rupees": round(cost, 2),
        "net_rupees": round(gross - cost, 2),
        "lane": "futures",
        "brain": pos.get("brain"),
        "peak_price": round(pos.get("peak", pos["entry"]), 2),
        "trail_armed": pos.get("armed", False),
        "profit_armed": pos.get("profit_armed", False),
        "trail_stop_at_exit": round(pos["stop"], 2) if pos.get("stop") is not None else None,
    }
    _journal(trade)
    state.setdefault(cfg.key, {})["position"] = None
    state[cfg.key]["last_exit_at"] = trade["exit_time"]
    return trade


def _brain_check(trade_like: dict[str, Any], today5, prev5, prev_day_ohlc) -> dict[str, Any]:
    """Regime + learned win-probability gate. Falls open on any failure so a broken
    brain can never stop the lane."""
    try:
        from index_ai.brain.gate import check
        from index_ai.brain.regime import classify
        from index_ai.strategies.strategy import previous_day_cpr

        pivot, bc, tc = previous_day_cpr(prev_day_ohlc)
        width_pct = (tc - bc) / max(pivot, 1.0) * 100.0
        read = classify(today5, prev5, cpr_width_pct=width_pct) if prev5 is not None else None
        return check(trade_like, lane="futures", regime=read)
    except Exception as exc:
        return {"allowed": True, "reason": f"brain unavailable: {exc}", "win_probability": None}


def tick(client: DhanClient, key: str, state: dict[str, Any]) -> dict[str, Any]:
    cfg = _cfg(key)
    out: dict[str, Any] = {"instrument": key, "event": "none"}
    try:
        s5 = _fetch(client, key, "5")
        s15 = _fetch(client, key, "15")
    except Exception as exc:
        return {"instrument": key, "event": "fetch_error", "error": str(exc)}
    if s5.empty or s15.empty:
        return {"instrument": key, "event": "no_data"}

    d5, d15 = _sessions(s5), _sessions(s15)
    days = sorted(set(d5) & set(d15))
    if len(days) < 2:
        return {"instrument": key, "event": "need_two_sessions"}
    today, prev = days[-1], days[-2]
    today5, today15, prev15 = d5[today], d15[today], d15[prev]

    price = float(today5["close"].iloc[-1])
    ts = now_ist()
    inst_state = state.setdefault(key, {"position": None})
    pos = inst_state.get("position")

    full15 = pd.concat([prev15, today15], ignore_index=True)
    tr = trend_read(full15, prev15, cfg)

    # manage open position
    if pos:
        d = 1 if pos["dir"] == "LONG" else -1
        levels = PriceTrailLevels(
            trail_activate_pts=cfg.trail_activate_pts,
            trail_pts=cfg.trail_pts,
            profit_trigger_pts=cfg.profit_trigger_pts,
            profit_trail_pts=cfg.profit_trail_pts,
        )
        if update_price_trail(pos, price, levels):
            out.update(event="exit", trade=_close(pos, pos["stop"], "stop", cfg, state))
            return out
        if ts.time() >= cfg.square_off:
            out.update(event="exit", trade=_close(pos, price, "square_off", cfg, state))
            return out
        if tr.direction not in (d, FLAT):
            out.update(event="exit", trade=_close(pos, price, "trend_flip", cfg, state))
            return out
        inst_state["position"] = pos
        out["event"] = "hold"
        return out

    # look for an entry
    if tenant.paused():  # "pause my trading": nothing new, open positions were handled above
        out["reason"] = "paused by you"
        return out
    if tr.direction == FLAT or not (cfg.entry_start <= ts.time() <= cfg.entry_window_end):
        out["reason"] = "flat" if tr.direction == FLAT else "outside window"
        return out
    fired, why = entry_trigger(today5, tr.direction, cfg)
    if not fired:
        out["reason"] = why
        return out
    d = tr.direction
    pos = {
        "dir": "LONG" if d == LONG else "SHORT",
        "entry": price,
        "entry_time": now_ist_iso(),
        "peak": price,
        "stop": price - d * cfg.initial_stop_pts,
        "armed": False,
        "trend_reason": tr.reason,
    }
    if _is_stock(key):
        verdict = {
            "allowed": True,
            "reason": "stock — no index-brain gate",
            "win_probability": None,
        }
    else:
        verdict = _brain_check(
            {
                **pos,
                "instrument": key,
                "lane": "futures",
                "direction": pos["dir"],
                "entry_spot": price,
            },
            today5,
            d5.get(prev),
            prev15,
        )
    if not verdict["allowed"]:
        out["reason"] = f"brain: {verdict['reason']}"
        return out
    pos["brain"] = verdict
    inst_state["position"] = pos
    out["event"] = "entry"
    out["position"] = pos
    out["brain"] = verdict
    return out


def scan_futures_paper(client: DhanClient) -> list[dict[str, Any]]:
    if not (enabled() or stock_paper_enabled()):
        return []
    warm_stock_atr(client)
    with _STATE_LOCK:
        state = _load_state()
        events = [tick(client, key, state) for key in instruments()]
        _save_state(state)
    return events


def close_position_manual(key: str, client: DhanClient) -> dict[str, Any]:
    """The dashboard's manual "Close" button — force-exit one open futures
    position right now, at the current mark, instead of waiting for the
    strategy's own stop / profit-trail / EOD square-off exit.

    Reuses the exact same ``_close()`` math the automatic paths use, so a
    manual close can never compute P&L differently than an automatic one.
    Runs under the same ``_STATE_LOCK`` the scan holds, so this can never
    interleave with an in-progress scan cycle.
    """
    with _STATE_LOCK:
        state = _load_state()
        pos = (state.get(key) or {}).get("position")
        if not pos:
            return {"ok": False, "error": f"no open position for {key}"}
        mark = _mark_price(client, key)
        if mark is None:
            return {"ok": False, "error": f"couldn't fetch a live price for {key} — try again"}
        cfg = _cfg(key)
        trade = _close(pos, mark, "manual close", cfg, state)
        _save_state(state)
        return {"ok": True, "trade": trade}


def close_all_positions_manual(client: DhanClient) -> dict[str, Any]:
    """The dashboard's "Close all" button — force-exit every open futures
    position now, each at its own current mark. Same machinery as the single
    Close button, run once per open key; a key that fails (no live price)
    doesn't stop the rest — the caller sees which closed and which didn't."""
    state = _load_state()
    keys = [k for k, v in state.items() if isinstance(v, dict) and v.get("position")]
    results = {k: close_position_manual(k, client) for k in keys}
    failed = {k: r.get("error") for k, r in results.items() if not r.get("ok")}
    return {
        "ok": not failed,
        "attempted": len(keys),
        "closed": [k for k, r in results.items() if r.get("ok")],
        "failed": failed,
    }


def _recent_trades(limit: int = 50) -> list[dict[str, Any]]:
    if not JOURNAL_PATH.is_file():
        return []
    lines = JOURNAL_PATH.read_text(encoding="utf-8").splitlines()
    return [json.loads(x) for x in lines[-limit:] if x.strip()][::-1]


def _mark_price(client: DhanClient, key: str) -> float | None:
    """Last 5m close for one instrument — reuses the same cached fetch the scan
    loop uses, so this costs nothing extra on top of the running lane."""
    try:
        frame = _fetch(client, key, "5")
        return float(frame["close"].iloc[-1]) if not frame.empty else None
    except Exception:
        return None


def futures_paper_status() -> dict[str, Any]:
    state = _load_state()
    trades = _recent_trades(200)
    today = now_ist().date().isoformat()
    todays = [t for t in trades if str(t.get("exit_time", ""))[:10] == today]

    client = DhanClient(settings().dhan)
    open_positions: dict[str, Any] = {}
    open_unrealized = 0.0
    for k, v in state.items():
        pos = v.get("position") if isinstance(v, dict) else None
        if not pos:
            continue
        pos = dict(pos)
        mark = _mark_price(client, k)
        if mark is not None:
            d = 1 if pos.get("dir") == "LONG" else -1
            points = (mark - float(pos["entry"])) * d
            pnl = points * _cfg(k).lot_size
            pos["mark"] = round(mark, 2)
            pos["unrealized_rupees"] = round(pnl, 2)
            pos["unrealized_pct"] = (
                round(points / float(pos["entry"]) * 100.0, 3) if pos.get("entry") else None
            )
            open_unrealized += pnl
        else:  # no live mark — show the position but not a fake ₹0 P&L
            pos["mark"] = None
            pos["unrealized_rupees"] = None
            pos["unrealized_pct"] = None
        open_positions[k] = pos

    return {
        "enabled": enabled() or stock_paper_enabled(),
        "instruments": instruments(),
        "open_positions": open_positions,
        "today": {
            "closed": len(todays),
            "net_rupees": round(sum(float(t["net_rupees"]) for t in todays), 2),
            "wins": sum(1 for t in todays if float(t["net_rupees"]) > 0),
            "open_unrealized_rupees": round(open_unrealized, 2),
        },
        "all_time": {
            "closed": len(trades),
            "net_rupees": round(sum(float(t["net_rupees"]) for t in trades), 2),
        },
        "recent_trades": trades[:30],
        "generated_at_ist": now_ist_iso(),
    }
