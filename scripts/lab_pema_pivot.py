"""Research: do the PEMA ribbon and prior-day pivots help the OI-flow sells and the OI-agrees buys?

Runs the existing strategy lab (``index_ai.strategy_lab``) on the recorded option chains with extra
candidates registered at run time -- nothing in the lab, the scanner or any live setting is changed.
Each candidate keeps the baseline's own entry (OI-flow bias for sells, ``live_buy_oi_agrees`` for
buys) and adds a PEMA / pivot condition:

  agree   take the trade only when the feature points the same way
  veto    take the trade unless the feature points the opposite way

Features are point-in-time: only 5m bars fully closed by the snapshot, and the previous
trading day's high/low/close for the pivots (both from the 1m candle cache).

  python -m scripts.lab_pema_pivot            # all three indices, every recorded session
  python -m scripts.lab_pema_pivot NIFTY      # one index
"""

from __future__ import annotations

import json
import sys
from datetime import date, timedelta
from typing import Any, Callable

import numpy as np
import pandas as pd

from index_ai import candle_cache, market_log
from index_ai import strategy_lab as L
from index_ai.strategies import oi_signals

PEMA_FLAVOURS = {  # name -> (fast, mid, slow, slope lookback in bars)
    "pemaA": (13, 21, 34, 1),  # AK Roxx Pro's ribbon (crypto, paper)
    "pemaB": (21, 34, 55, 8),  # the PivotBoss ribbon the 2026-09 index backtest used
}
IST = "Asia/Kolkata"


# ------------------------------------------------------------------ features (pure, tested)


def bars_5m(m1: pd.DataFrame) -> pd.DataFrame:
    """5-minute bars (09:15-aligned, IST wall clock) from 1-minute candles spanning several days."""
    if m1.empty:
        return pd.DataFrame(columns=["open", "high", "low", "close", "end"])
    work = m1.set_index("datetime")
    parts = []
    for _day, g in work.groupby(work.index.date):
        parts.append(
            g.resample("5min", origin="start_day", offset="15min")
            .agg({"open": "first", "high": "max", "low": "min", "close": "last"})
            .dropna()
        )
    bars = pd.concat(parts)
    bars["end"] = (bars.index + pd.Timedelta(minutes=5)).tz_localize(IST)
    return bars


def pema_dir_series(bars: pd.DataFrame, fast: int, mid: int, slow: int, lookback: int) -> np.ndarray:
    """+1 / -1 / 0 per bar: ribbon of three EMAs of typical price stacked AND all sloping the same way
    over ``lookback`` bars (the AK Roxx definition). Causal: bar i uses only bars up to i."""
    hlc3 = (bars["high"] + bars["low"] + bars["close"]) / 3.0
    f, m, s = (hlc3.ewm(span=n, adjust=False).mean() for n in (fast, mid, slow))
    rising = (f > f.shift(lookback)) & (m > m.shift(lookback)) & (s > s.shift(lookback))
    falling = (f < f.shift(lookback)) & (m < m.shift(lookback)) & (s < s.shift(lookback))
    bull = (f > m) & (m > s) & rising
    bear = (f < m) & (m < s) & falling
    out = np.where(bull, 1, np.where(bear, -1, 0))
    out[: slow + lookback] = 0  # not warmed up
    return out


def pivot_levels(prev_day: pd.DataFrame) -> dict[str, float] | None:
    """Classic pivot (PP) and central pivot range (BC, TC) from the previous session's H/L/C."""
    if prev_day.empty:
        return None
    hi, lo, cl = float(prev_day["high"].max()), float(prev_day["low"].min()), float(prev_day["close"].iloc[-1])
    pp = (hi + lo + cl) / 3.0
    bc = (hi + lo) / 2.0
    tc = 2.0 * pp - bc
    return {"pp": pp, "bc": min(bc, tc), "tc": max(bc, tc)}


def pivot_dir(spot: float, lv: dict[str, float] | None) -> int:
    """+1 above the CPR and the pivot, -1 below both, 0 inside the CPR (or no levels)."""
    if not lv or spot <= 0:
        return 0
    if spot > lv["tc"] and spot > lv["pp"]:
        return 1
    if spot < lv["bc"] and spot < lv["pp"]:
        return -1
    return 0


def end_seconds(bars: pd.DataFrame) -> np.ndarray:
    """Bar-close times as epoch seconds (unit-safe: pandas may hold us or ns internally)."""
    return np.array([t.timestamp() for t in bars["end"]], dtype=float)


def value_at(bars_end: np.ndarray, series: np.ndarray, ts: str) -> int:
    """The series value of the last bar fully closed by ``ts`` (no peeking at the bar in progress)."""
    i = int(np.searchsorted(bars_end, pd.Timestamp(ts).timestamp(), side="right")) - 1
    return int(series[i]) if i >= 0 else 0


# ------------------------------------------------------------------ candidates


def _base_sell(sig: dict[str, Any]) -> int:
    return L._bias(sig)


def _base_buy(sig: dict[str, Any]) -> int:
    return L._live_buy_oi_agrees(sig)


def keep_if_agree(base: Callable, feats: tuple[str, ...]) -> Callable:
    return lambda sig: (lambda d: d if d and all(sig.get(f) == d for f in feats) else 0)(base(sig))


def keep_unless_opposed(base: Callable, feats: tuple[str, ...]) -> Callable:
    return lambda sig: (lambda d: d if d and all(sig.get(f) != -d for f in feats) else 0)(base(sig))


def standalone(a: str, b: str) -> Callable:
    return lambda sig: sig.get(a, 0) if sig.get(a, 0) and sig.get(a) == sig.get(b) else 0


def build_candidates() -> dict[str, tuple[str, Callable, str]]:
    c: dict[str, tuple[str, Callable, str]] = {}
    feats = {"pivot": ("pivot",), **{k: (k,) for k in PEMA_FLAVOURS},
             **{f"{k}+pivot": (k, "pivot") for k in PEMA_FLAVOURS}}  # fmt: skip
    for label, fs in feats.items():
        c[f"x_sell_{label}_agree"] = ("sell", keep_if_agree(_base_sell, fs), f"OI-flow sell, only when {label} agrees")
        c[f"x_sell_{label}_veto"] = ("sell", keep_unless_opposed(_base_sell, fs), f"OI-flow sell, skipped when {label} opposes")
        c[f"x_buy_{label}_agree"] = ("buy", keep_if_agree(_base_buy, fs), f"OI-agrees buy, only when {label} agrees")
    for k in PEMA_FLAVOURS:  # the original idea: PEMA + pivots as a strategy of its own
        c[f"x_alone_sell_{k}+pivot"] = ("sell", standalone(k, "pivot"), f"{k} and pivots agree -> credit spread")
        c[f"x_alone_buy_{k}+pivot"] = ("buy", standalone(k, "pivot"), f"{k} and pivots agree -> buy ATM")
    return c


BASELINES = ["oi_bias_spread", "live_buy_oi_agrees"]


# ------------------------------------------------------------------ run


def attach_features(instrument: str, session: str, sigs: list[dict[str, Any] | None], snaps: list) -> None:
    day = date.fromisoformat(session)
    m1 = candle_cache.load_cached_range(instrument, "1", from_date=day - timedelta(days=9), to_date=day)
    bars = bars_5m(m1)
    prev = m1[pd.to_datetime(m1["datetime"]).dt.date < day]
    prev_day = prev[pd.to_datetime(prev["datetime"]).dt.date == pd.to_datetime(prev["datetime"]).dt.date.max()] if len(prev) else prev
    lv = pivot_levels(prev_day)
    ends = end_seconds(bars) if len(bars) else np.array([], dtype=float)
    series = {k: pema_dir_series(bars, *p) for k, p in PEMA_FLAVOURS.items()} if len(bars) else {}
    for sig, (_ts, snap) in zip(sigs, snaps):
        if not sig:
            continue
        for k in PEMA_FLAVOURS:
            sig[k] = value_at(ends, series[k], sig["ts"]) if k in series else 0
        sig["pivot"] = pivot_dir(float(snap[0]["spot"] or 0), lv)
        lb = sig["live_buy"]
        memo: dict[str, int] = {}
        sig["live_buy"] = lambda params, lb=lb, memo=memo: memo.setdefault("v", lb(params))


def main(instruments: list[str]) -> dict[str, Any]:
    cand = build_candidates()
    L.CANDIDATES.update(cand)
    names = BASELINES + list(cand)
    with market_log.connect() as db:
        sessions = [r[0] for r in db.execute("SELECT DISTINCT session FROM chain ORDER BY 1")]
    trades: list[dict[str, Any]] = []
    feat_at_entry: list[dict[str, Any]] = []
    for inst in instruments:
        for session in sessions:
            snaps = oi_signals.load_session(inst, session)
            if len(snaps) < 2:
                continue
            sigs = L.signals(inst, session, snaps)
            attach_features(inst, session, sigs, snaps)
            by_ts = {s["ts"]: s for s in sigs if s}
            for name in names:
                got = L.run_session(name, inst, session, snaps, sigs)
                trades += got
                if name in BASELINES:  # the feature state at each baseline entry, for the bucket view
                    for t in got:
                        s = by_ts.get(t["entered"], {})
                        feat_at_entry.append({**{k: s.get(k, 0) for k in (*PEMA_FLAVOURS, "pivot")},
                                              "strategy": name, "instrument": inst, "session": session,
                                              "direction": t["direction"], "net": t["net"]})  # fmt: skip
            print(f"{inst} {session} done", file=sys.stderr, flush=True)
    return {"sessions": sessions, "trades": trades, "entries": feat_at_entry}


if __name__ == "__main__":
    out = main([a.upper() for a in sys.argv[1:]] or ["NIFTY", "BANKNIFTY", "SENSEX"])
    print(json.dumps(out, default=str))
