"""AlphaTrend flips on 4h candles, entered with a limit order at the signal bar's close -- the second candidate
from the 2026-10-14 realistic-execution re-test (research/realistic_replay.py, RESULTS.md). Positive only at
multiplier 3 and above (+$12.39/trade at 3; 1.5-2.5 lose), worst equity drop -$2,257, so it is the FRAGILE one:
it runs paper-only to be judged on forward data, not because the backtest settled it.

Rules (identical to the replay): a BUY/SELL flip known at the close of bar t-1 rests a limit at that close,
valid for 2 bars after the next one; an opposite flip while in a trade exits at the next open (market).
``stop_pct`` is a safety stop the replay did not have (20x leverage liquidates near -5%); 0 turns it off.
Decisions are made on CLOSED candles from state saved between scans, like smc_retest.py. PAPER ONLY.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import pandas as pd

from crypto.strategies.alphatrend import alphatrend

NAME = "alphatrend_4h"

# A gap in scanning (server off, network down) leaves the saved cursor ``last_ts`` many bars behind. The missed
# bars are still replayed -- to keep the structure and to manage an open position -- but an entry may only be
# FILLED on one of the newest bars: a limit fill from days ago is not a trade we could have taken.
# 2026-10-26: after a 10-day outage this replayed old signals as live, re-entered the same stale fill on every scan
# and journalled about 40 phantom losing trades (plus two phantom positions that were still open).
MAX_CATCHUP_BARS = 1  # normal running only ever sees one new bar per scan, so the newest bar is all it needs


@dataclass(frozen=True)
class AlphaTrendFlipConfig:
    coeff: float = 4.0  # 3 and 5 are positive too; 1.5-2.5 lose
    stop_pct: float = 4.0  # replay 2026-10-14: mult 4 + 4% stop +$39/trade over 65 trades, 6/7 coins
    pend_bars: int = 2
    min_bars: int = 120


def _stopped(pos: dict[str, Any], lo: float, h: float) -> bool:
    s = pos.get("stop")
    return bool(s) and ((pos["side"] == "long" and lo <= s) or (pos["side"] == "short" and h >= s))


def step(
    symbol: str,
    candles: pd.DataFrame,
    *,
    state: dict[str, Any] | None,
    cfg: AlphaTrendFlipConfig,
    live_price: float | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    st = {"position": None, "pend": None, "last_ts": None, **(state or {})}
    ev: dict[str, Any] = {"strategy": NAME, "asset": symbol, "event": "none"}
    n = len(candles)
    if n < cfg.min_bars:
        ev.update(event="wait", reason=f"need {cfg.min_bars} bars, have {n}")
        return st, ev
    ts = [str(x) for x in candles["datetime"]]
    pos = st["position"]

    if (
        st["last_ts"] is not None and ts[-1] <= st["last_ts"]
    ):  # no new closed bar: safety-stop check only
        if pos and live_price and pos.get("stop"):
            hit = (pos["side"] == "long" and live_price <= pos["stop"]) or (
                pos["side"] == "short" and live_price >= pos["stop"]
            )
            if hit:
                st["position"] = None
                ev.update(
                    event="exit",
                    side=pos["side"],
                    price=pos["stop"],
                    reason=f"{cfg.stop_pct:g}% safety stop",
                    ts=datetime.now(timezone.utc).isoformat(),
                )
                return st, ev
        ev.update(event="hold" if pos else "wait", reason="waiting for the next 4h close")
        return st, ev

    o, h, lo, c = (candles[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close"))
    sig = alphatrend(candles, coeff=cfg.coeff)
    buy, sell = sig["buy"].to_numpy(), sig["sell"].to_numpy()
    last, pend = st["last_ts"], st["pend"]
    for t in range(1, n):
        act = last is not None and ts[t] > last
        can_enter = act and t >= n - MAX_CATCHUP_BARS  # only the newest bars may fill an entry
        if act and pos and _stopped(pos, lo[t], h[t]):
            st.update(position=None)
            ev.update(
                event="exit",
                side=pos["side"],
                price=pos["stop"],
                reason=f"{cfg.stop_pct:g}% safety stop",
                ts=ts[t],
            )
            return st, ev
        if act and pend:
            pend["left"] -= 1
            if pend["left"] < 0:
                pend = None
        if act and pend and pos is None:
            d, lim = pend["d"], pend["limit"]
            if (d > 0 and lo[t] <= lim) or (d < 0 and h[t] >= lim):
                if not can_enter:
                    pend = None  # it filled while we were not scanning: not a trade we could have taken
                else:
                    e = min(o[t], lim) if d > 0 else max(o[t], lim)
                    side = "long" if d > 0 else "short"
                    stop = e * (1 - d * cfg.stop_pct / 100.0) if cfg.stop_pct else None
                    st["position"], st["pend"] = (
                        {"side": side, "entry_price": float(e), "stop": stop},
                        None,
                    )
                    # last_ts goes to the bar BEFORE the fill: the next scan re-reads this bar's own exit signal
                    # and never the older, unprocessed bars (checked against a stop that did not exist yet)
                    st["last_ts"] = max(last, ts[t - 1])
                    ev.update(
                        event="enter",
                        side=side,
                        price=float(e),
                        ts=ts[t],
                        limit_entry=True,
                        reason=f"AlphaTrend {'BUY' if d > 0 else 'SELL'} flip, limit at the signal close {lim:.6g}",
                    )
                    return st, ev
        d_sig = 1 if buy[t - 1] else -1 if sell[t - 1] else 0
        if act and d_sig:
            if pos and (1 if pos["side"] == "long" else -1) != d_sig:
                st["position"] = None
                ev.update(
                    event="exit",
                    side=pos["side"],
                    price=float(o[t]),
                    reason="opposite AlphaTrend flip, out at the open",
                    ts=ts[t],
                )
                return st, ev
            if pos is None:
                pend = {"d": d_sig, "limit": float(c[t - 1]), "left": cfg.pend_bars}
    st["pend"], st["last_ts"] = pend, ts[-1]
    if last is None:
        ev.update(event="wait", reason="tracking from this bar on (no trades from past candles)")
    else:
        ev.update(
            event="hold" if st["position"] else "wait",
            reason="limit resting for the flip" if pend else "no flip pending",
        )
    return st, ev


if __name__ == "__main__":  # self-check, no network
    import numpy as np

    rng = np.random.default_rng(5)
    close = 100 + np.cumsum(rng.normal(0.0, 1.8, 1200))
    df = pd.DataFrame(
        {
            "datetime": pd.date_range("2026-01-01", periods=1200, freq="4h", tz="UTC"),
            "open": close - 0.1,
            "high": close + 1.0,
            "low": close - 1.0,
            "close": close,
            "volume": 10.0,
        }
    )
    cfg, state, seen = AlphaTrendFlipConfig(coeff=1.0), None, set()
    for i in range(200, 1200):
        state, e = step("BTCUSD", df.iloc[: i + 1], state=state, cfg=cfg)
        seen.add(e["event"])
    assert {"enter", "exit"} <= seen, seen
    assert step("X", df.head(10), state=None, cfg=cfg)[1]["event"] == "wait"
    print("crypto.strategies.alphatrend_flip self-check ok", sorted(seen))
