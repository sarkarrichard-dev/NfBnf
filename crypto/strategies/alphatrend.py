"""AlphaTrend -- a line-by-line port of the "AlphaTrend" Pine indicator by KivancOzbilgic that the
owner supplied (2026-10-06). Mozilla Public License 2.0 (https://mozilla.org/MPL/2.0/): this file
is a derivative of that work and stays under MPL 2.0 -- keep this notice and publish this file's
source if it is ever distributed. Commercial use is allowed under MPL 2.0.

Faithful points: ATR is a plain SMA of the true range (not Wilder's); the trend line flips on
MFI(hlc3) >= 50 (or RSI(close) >= 50 when ``novolume``); the line only ever ratchets within a
state; BUY = AlphaTrend crosses over its own value two bars ago (SELL = under), and a signal is
only "plotted" when it alternates with the previous one (the script's O1 > K2 / O2 > K1 test,
where a missing "bars since" is NaN and makes the comparison false -- so the very first buy and
sell never plot).
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def _rma(x: pd.Series, n: int) -> pd.Series:
    return x.ewm(alpha=1.0 / n, adjust=False, min_periods=n).mean()


def mfi(hlc3: pd.Series, volume: pd.Series, n: int) -> pd.Series:
    """ta.mfi as Pine defines it: sum(volume * src where src rose) / sum(... where it fell)."""
    ch = hlc3.diff()
    upper = (volume * np.where(ch <= 0, 0.0, hlc3)).rolling(n).sum()
    lower = (volume * np.where(ch >= 0, 0.0, hlc3)).rolling(n).sum()
    return 100.0 - 100.0 / (1.0 + upper / lower)


def rsi(src: pd.Series, n: int) -> pd.Series:
    ch = src.diff()
    up, dn = _rma(ch.clip(lower=0), n), _rma((-ch).clip(lower=0), n)
    return 100.0 - 100.0 / (1.0 + up / dn)


def alphatrend(
    df: pd.DataFrame, coeff: float = 1.0, ap: int = 14, novolume: bool = False
) -> pd.DataFrame:
    """Returns df-aligned columns: at (the blue line), at2 (the red line, 2 bars back),
    buy, sell (plotted, alternating signals) -- signals are known at the bar's CLOSE."""
    h, lo, c = df["high"].astype(float), df["low"].astype(float), df["close"].astype(float)
    pc = c.shift(1)
    tr = pd.concat([h - lo, (h - pc).abs(), (lo - pc).abs()], axis=1).max(axis=1)
    tr.iloc[0] = h.iloc[0] - lo.iloc[0]
    atr = tr.rolling(ap).mean()
    up_t, down_t = lo - atr * coeff, h + atr * coeff
    hlc3 = (h + lo + c) / 3.0
    flow = rsi(c, ap) if novolume else mfi(hlc3, df["volume"].astype(float), ap)
    bull = (flow >= 50).to_numpy()
    n = len(df)
    at = np.zeros(n)
    ut, dt = up_t.to_numpy(), down_t.to_numpy()
    for i in range(n):
        prev = at[i - 1] if i else 0.0  # nz(AlphaTrend[1])
        if np.isnan(ut[i]) or np.isnan(flow.iloc[i]):
            at[i] = prev  # indicators not warmed up yet
        elif bull[i]:
            at[i] = prev if ut[i] < prev else ut[i]
        else:
            at[i] = prev if dt[i] > prev else dt[i]
    a = pd.Series(at, index=df.index)
    a2 = a.shift(2)
    buy_raw = ((a > a2) & (a.shift(1) <= a.shift(3))).fillna(False).to_numpy()
    sell_raw = ((a < a2) & (a.shift(1) >= a.shift(3))).fillna(False).to_numpy()

    def barssince(x: np.ndarray) -> np.ndarray:
        out, last = np.full(len(x), np.nan), None
        for i, v in enumerate(x):
            if v:
                last = i
            out[i] = np.nan if last is None else i - last
        return out

    k1, k2 = barssince(buy_raw), barssince(sell_raw)
    o1 = np.concatenate([[np.nan], k1[:-1]])  # barssince(buy[1]) == barssince(buy) one bar earlier
    o2 = np.concatenate([[np.nan], k2[:-1]])
    with np.errstate(invalid="ignore"):  # NaN comparisons are False, as in Pine
        buy = buy_raw & (o1 > k2)
        sell = sell_raw & (o2 > k1)
    return pd.DataFrame({"at": a, "at2": a2, "buy": buy, "sell": sell}, index=df.index)


if __name__ == "__main__":  # self-check: swings give alternating BUY/SELL (the first of each is suppressed)
    rng = np.random.default_rng(1)
    px = 100 + 40 * np.sin(np.linspace(0, 6 * np.pi, 600))  # three full swings
    px = px + rng.normal(0, 0.8, len(px))
    d = pd.DataFrame(
        {"high": px + 1, "low": px - 1, "close": px, "volume": rng.uniform(900, 1100, len(px))}
    )
    r = alphatrend(d)
    assert r["buy"].any() and r["sell"].any(), (r["buy"].sum(), r["sell"].sum())
    sig = [("B" if b else "S") for b, s in zip(r["buy"], r["sell"]) if b or s]
    assert all(x != y for x, y in zip(sig, sig[1:])), sig  # alternates
    print("alphatrend self-check ok", "".join(sig))
