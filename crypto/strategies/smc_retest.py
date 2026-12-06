"""SMC swing break, then a limit order at the broken level -- the 4h crypto candidate that survived the
2026-10-14 realistic-execution re-test (research/realistic_replay.py, RESULTS.md): +$13.95/trade net over
91 trades on 7 coins, both halves of the history positive, positive for every swing size 10-40.

Rules (identical to the replay): the LuxAlgo-port SMC (crypto/strategies/smc.py) prints a SWING break of
structure; we arm a resting limit at the broken level, stop at the opposite swing extreme, target 2R, valid
for ``arm_bars`` bars. Stop-first inside a bar. Entry and a target fill are limit orders (maker fee, no
slippage); a stop or timeout is a market order (taker + slippage) -- the lane reads ``limit_entry`` /
``maker_exit`` off the events to cost the trade that way.

Decisions are made on CLOSED 4h candles, bar by bar, from state saved between scans: the whole window is
replayed through SMC each time a new bar closes (SMC is incremental and cheap), but only bars newer than
``last_ts`` may act. PAPER ONLY -- see lanes._PAPER_ONLY. The licence on smc.py (CC BY-NC-SA) is personal
research only, not for the subscription product.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import pandas as pd

from crypto.strategies.smc import SMC

NAME = "smc_retest_4h"

# A gap in scanning (server off, network down) leaves the saved cursor ``last_ts`` many bars behind. The missed
# bars are still replayed -- to keep the structure and to manage an open position -- but an entry may only be
# FILLED on one of the newest bars: a limit fill from days ago is not a trade we could have taken.
# 2026-10-26: after a 10-day outage this replayed old signals as live, re-entered the same stale fill on every scan
# and journalled about 40 phantom losing trades (plus two phantom positions that were still open).
MAX_CATCHUP_BARS = 1  # normal running only ever sees one new bar per scan, so the newest bar is all it needs


@dataclass(frozen=True)
class SmcRetestConfig:
    swing: int = 20
    internal: int = 5
    rr: float = 2.0
    max_risk: float = 0.08  # skip a setup whose stop is further than 8% from the entry
    arm_bars: int = 20  # a break stays armed this many bars
    max_hold_bars: int = 100
    min_bars: int = 120


def _hit(pos: dict[str, Any], lo: float, h: float, c: float):
    """(price, reason, maker) for the first exit this bar's range triggers, stop first."""
    d, stop, tgt = (1 if pos["side"] == "long" else -1), pos["stop"], pos["target"]
    if (d > 0 and lo <= stop) or (d < 0 and h >= stop):
        return stop, "stop at the opposite swing extreme", False
    if (d > 0 and h >= tgt) or (d < 0 and lo <= tgt):
        return tgt, f"{pos['rr']:g}R target (limit)", True
    if pos["bars"] >= pos["max_hold_bars"]:
        return c, f"{pos['max_hold_bars']} bars without a result", False
    return None


def step(
    symbol: str,
    candles: pd.DataFrame,
    *,
    state: dict[str, Any] | None,
    cfg: SmcRetestConfig,
    live_price: float | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    st = {"position": None, "armed": None, "last_ts": None, **(state or {})}
    ev: dict[str, Any] = {"strategy": NAME, "asset": symbol, "event": "none"}
    n = len(candles)
    if n < cfg.min_bars:
        ev.update(event="wait", reason=f"need {cfg.min_bars} bars, have {n}")
        return st, ev
    ts = [str(x) for x in candles["datetime"]]
    pos = st["position"]

    if (
        st["last_ts"] is not None and ts[-1] <= st["last_ts"]
    ):  # no new closed bar: live-price check only
        if pos and live_price:
            d = 1 if pos["side"] == "long" else -1
            if (d > 0 and live_price <= pos["stop"]) or (d < 0 and live_price >= pos["stop"]):
                px, why, maker = pos["stop"], "stop at the opposite swing extreme", False
            elif (d > 0 and live_price >= pos["target"]) or (d < 0 and live_price <= pos["target"]):
                px, why, maker = pos["target"], f"{pos['rr']:g}R target (limit)", True
            else:
                ev.update(event="hold", side=pos["side"])
                return st, ev
            st["position"] = None
            ev.update(
                event="exit",
                side=pos["side"],
                price=px,
                reason=why,
                maker_exit=maker,
                ts=datetime.now(timezone.utc).isoformat(),
            )
            return st, ev
        ev.update(event="hold" if pos else "wait", reason="waiting for the next 4h close")
        return st, ev

    o, h, lo, c, v = (
        candles[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close", "volume")
    )
    smc, last, armed = SMC(cfg.swing, cfg.internal), st["last_ts"], st["armed"]
    for t in range(n):
        act = last is not None and ts[t] > last
        can_enter = act and t >= n - MAX_CATCHUP_BARS  # only the newest bars may fill an entry
        if act and pos:
            r = _hit(pos, lo[t], h[t], c[t])
            if r:
                st.update(position=None, armed=None)
                ev.update(
                    event="exit",
                    side=pos["side"],
                    price=float(r[0]),
                    reason=r[1],
                    maker_exit=r[2],
                    ts=ts[t],
                )
                return st, ev
            pos["bars"] += 1
        if act and pos is None and armed:
            armed["left"] -= 1
            if armed["left"] < 0:
                armed = None
            else:
                d, level, stop = armed["d"], armed["level"], armed["stop"]
                if (d > 0 and lo[t] <= level) or (d < 0 and h[t] >= level):
                    e = min(o[t], level) if d > 0 else max(o[t], level)
                    risk = (e - stop) if d > 0 else (stop - e)
                    armed = None  # touched: used up whether or not we may take it
                    if can_enter and 0 < risk / e <= cfg.max_risk:
                        side = "long" if d > 0 else "short"
                        st["position"] = {
                            "side": side,
                            "entry_price": float(e),
                            "stop": float(stop),
                            "target": float(e + d * cfg.rr * risk),
                            "rr": cfg.rr,
                            "bars": 0,
                            "max_hold_bars": cfg.max_hold_bars,
                        }
                        st["armed"] = None
                        # last_ts goes to the bar BEFORE the fill: the next scan re-reads THIS bar and manages it
                        # (the replay checks stop/target on the fill bar too) -- and never the older, unprocessed
                        # bars, which would be checked against a stop that did not exist yet
                        st["last_ts"] = max(last, ts[t - 1]) if t > 0 else last
                        ev.update(
                            event="enter",
                            side=side,
                            price=float(e),
                            ts=ts[t],
                            limit_entry=True,
                            reason=f"swing break retested at {level:.6g}, stop {stop:.6g}, target {cfg.rr:g}R",
                        )
                        return st, ev
        evs = smc.step(o[t], h[t], lo[t], c[t], v[t])
        if act and pos is None:
            for e in evs:
                if e.internal:
                    continue
                stop = smc.sl.cur if e.direction > 0 else smc.sh.cur
                if stop is not None:
                    armed = {
                        "d": e.direction,
                        "level": float(e.level),
                        "stop": float(stop),
                        "left": cfg.arm_bars,
                    }
    st["armed"], st["last_ts"] = armed, ts[-1]
    if last is None:
        ev.update(event="wait", reason="tracking from this bar on (no trades from past candles)")
    else:
        ev.update(
            event="hold" if st["position"] else "wait",
            reason="armed, waiting for the retest" if armed else "no swing break armed",
        )
    return st, ev


if (
    __name__ == "__main__"
):  # self-check, no network: a trend with a pullback produces a break, a retest fill and an exit
    import numpy as np

    rng = np.random.default_rng(3)
    close = 100 + np.cumsum(rng.normal(0.15, 1.2, 900))
    df = pd.DataFrame(
        {
            "datetime": pd.date_range("2026-01-01", periods=900, freq="4h", tz="UTC"),
            "open": close - 0.1,
            "high": close + 0.8,
            "low": close - 0.8,
            "close": close,
            "volume": 10.0,
        }
    )
    cfg, state, seen = SmcRetestConfig(), None, set()
    for i in range(300, 900):
        state, e = step("BTCUSD", df.iloc[: i + 1], state=state, cfg=cfg)
        seen.add(e["event"])
    assert {"enter", "exit"} <= seen, seen
    assert step("X", df.head(10), state=None, cfg=cfg)[1]["event"] == "wait"
    print("crypto.strategies.smc_retest self-check ok", sorted(seen))
