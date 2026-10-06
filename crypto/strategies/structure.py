"""Market structure from plain swing pivots: swing high/low, BOS and CHoCH.

Written from the textbook definitions, not from any vendor script:
  * a swing high at bar i is a high that is the highest of the ``n`` bars on each side;
    it can only be KNOWN at bar i+n (that delay is built in -- no look-ahead);
  * a close beyond the latest swing high is a bullish break; beyond the latest swing
    low, a bearish one;
  * the break is a BOS ("break of structure") when it goes WITH the current trend and a
    CHoCH ("change of character") when it goes AGAINST it. The first break has no prior
    trend and counts as a BOS.
Each swing level can be broken once. Closed candles only.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd


@dataclass(frozen=True)
class Break:
    bar: int  # index of the bar whose CLOSE made the break (act on the next open)
    direction: int  # +1 bullish, -1 bearish
    kind: str  # "BOS" | "CHoCH"
    level: float  # the swing level that was broken


def find_breaks(df: pd.DataFrame, n: int = 5) -> list[Break]:
    high, low, close = df["high"].to_numpy(), df["low"].to_numpy(), df["close"].to_numpy()
    sh = sl = None  # latest confirmed swing high / low level
    sh_open = sl_open = False  # still unbroken?
    trend = 0
    out: list[Break] = []
    for t in range(len(df)):
        i = t - n  # the pivot candidate, confirmed only now that n bars have closed after it
        if i >= n:
            if high[i] == high[i - n : t + 1].max():
                sh, sh_open = float(high[i]), True
            if low[i] == low[i - n : t + 1].min():
                sl, sl_open = float(low[i]), True
        if sh_open and close[t] > sh:
            out.append(Break(t, 1, "CHoCH" if trend < 0 else "BOS", sh))
            sh_open, trend = False, 1
        elif sl_open and close[t] < sl:
            out.append(Break(t, -1, "CHoCH" if trend > 0 else "BOS", sl))
            sl_open, trend = False, -1
    return out


if __name__ == "__main__":  # self-check: no look-ahead, BOS vs CHoCH
    import numpy as np

    # up-move, a pullback that makes a swing high, a break above it (BOS), then a collapse
    px = [10, 11, 12, 13, 14, 15, 14, 13, 12, 13, 14, 15, 16, 17, 16, 14, 12, 10, 8, 6, 5]
    d = pd.DataFrame({"high": np.array(px) + 0.4, "low": np.array(px) - 0.4, "close": px})
    ev = find_breaks(d, n=2)
    assert ev and ev[0].kind == "BOS" and ev[0].direction == 1, ev
    assert any(e.kind == "CHoCH" and e.direction == -1 for e in ev), ev
    # a swing high at bar i may only be used from bar i+n: no break can fire earlier
    for e in ev:
        assert e.bar >= 2 + 2, e
    print("structure self-check ok", ev)
