"""Smart Money Concepts -- a line-by-line port of the LuxAlgo "Smart Money Concepts" Pine
indicator the owner supplied (2026-10-06), minus all drawing. For the owner's own paper
research. LICENCE: the original is CC BY-NC-SA 4.0 (non-commercial, share-alike, (c) LuxAlgo):
this port must not ship in a paid/subscription product without LuxAlgo's permission or a
rewrite from scratch.

Faithful points (they differ from a textbook pivot): pivots come from "legs" -- a leg turns
bearish when high[size] is above every one of the next ``size`` highs (current bar included),
bullish when low[size] is below the next ``size`` lows -- so only the RIGHT side is checked;
swing size 50 and internal size 5 share the structure code; the break is a close crossing the
pivot once; the order block is the lowest-low / highest-high bar between the pivot and the
break (bars >= 2x ATR(200) range are swapped high<->low); blocks die when High/Low trades
through them (the indicator's default mitigation); trailing extremes drive premium/discount.
"""

from __future__ import annotations

from dataclasses import dataclass

BULLISH, BEARISH = 1, -1


@dataclass
class Pivot:
    cur: float | None = None
    last: float | None = None
    crossed: bool = False
    bar: int = 0


@dataclass
class OB:
    high: float
    low: float
    bar: int
    bias: int
    vol_ratio: float = 0.0  # the order-block candle's volume / the 20 bars before it (0 = no volume given)
    disp_ratio: float = 0.0  # average volume of the bars from the block to the break / the same baseline


@dataclass
class Event:
    bar: int
    kind: str  # "BOS" | "CHoCH"
    direction: int
    internal: bool
    level: float
    ob: OB | None = None


@dataclass
class _Leg:
    size: int
    leg: int = 0
    prev: int | None = None  # leg on the previous bar (None on the first bar)


class SMC:
    def __init__(self, swing: int = 50, internal: int = 5, eq_len: int = 3, eq_thr: float = 0.1):
        self.size = {"swing": swing, "internal": internal, "eq": eq_len}
        self.eq_thr = eq_thr
        self.legs = {k: _Leg(v) for k, v in self.size.items()}
        self.sh, self.sl = Pivot(), Pivot()  # swing high / low
        self.ih, self.il = Pivot(), Pivot()  # internal
        self.eh, self.el = Pivot(), Pivot()  # equal highs / lows
        self.swing_trend = 0
        self.internal_trend = 0
        self.top = self.bottom = None  # trailing extremes
        self.swing_obs: list[OB] = []
        self.internal_obs: list[OB] = []
        self.H: list[float] = []
        self.L: list[float] = []
        self.PH: list[float] = []
        self.PL: list[float] = []
        self.C: list[float] = []
        self.V: list[float] = []
        self.tr: list[float] = []
        self.atr: float | None = None
        self.eq_events: list[tuple[int, str]] = []
        # previous-bar pivot levels, for ta.crossover/crossunder against a moving level
        self._prev_lvl = {"sh": None, "sl": None, "ih": None, "il": None}

    # --- ATR(200) as ta.atr (RMA of true range; na until 200 bars) -----------------
    def _update_atr(self, t: int, h: float, lo: float) -> None:
        pc = self.C[t - 1] if t else None
        tr = h - lo if pc is None else max(h - lo, abs(h - pc), abs(lo - pc))
        self.tr.append(tr)
        n = 200
        if t == n - 1:
            self.atr = sum(self.tr) / n
        elif t >= n:
            self.atr = (self.atr * (n - 1) + tr) / n

    def _leg(self, name: str, t: int) -> tuple[bool, bool]:
        """(pivot_low_started, pivot_high_started) for this leg instance on bar t."""
        lg = self.legs[name]
        size = lg.size
        if t >= size:
            if self.H[t - size] > max(self.H[t - size + 1 : t + 1]):
                lg.leg = 0  # bearish leg
            elif self.L[t - size] < min(self.L[t - size + 1 : t + 1]):
                lg.leg = 1  # bullish leg
        change = None if lg.prev is None else lg.leg - lg.prev
        lg.prev = lg.leg
        return change == 1, change == -1

    def _equal(self, p: Pivot, lvl: float) -> bool:
        return (
            p.cur is not None and self.atr is not None and abs(p.cur - lvl) < self.eq_thr * self.atr
        )

    def _structure(self, name: str, t: int, *, equal: bool = False, internal: bool = False) -> None:
        pl, ph = self._leg(name, t)
        size = self.size[name]
        if pl:
            p = self.el if equal else self.il if internal else self.sl
            lvl = self.L[t - size]
            if equal and self._equal(p, lvl):
                self.eq_events.append((t, "EQL"))
            p.last, p.cur, p.crossed, p.bar = p.cur, lvl, False, t - size
            if not equal and not internal:
                self.bottom = p.cur
        elif ph:
            p = self.eh if equal else self.ih if internal else self.sh
            lvl = self.H[t - size]
            if equal and self._equal(p, lvl):
                self.eq_events.append((t, "EQH"))
            p.last, p.cur, p.crossed, p.bar = p.cur, lvl, False, t - size
            if not equal and not internal:
                self.top = p.cur

    def _store_ob(self, piv: Pivot, internal: bool, bias: int, t: int) -> OB | None:
        lo, hi = piv.bar, t  # slice(pivot.barIndex, bar_index): end exclusive
        if hi <= lo:
            return None
        if bias == BEARISH:
            seg = self.PH[lo:hi]
            idx = lo + seg.index(max(seg))
        else:
            seg = self.PL[lo:hi]
            idx = lo + seg.index(min(seg))
        base = self.V[max(0, idx - 20) : idx]
        mean = (sum(base) / len(base)) if base else 0.0
        move = self.V[idx:t]
        ob = OB(
            self.PH[idx],
            self.PL[idx],
            idx,
            bias,
            vol_ratio=(self.V[idx] / mean) if mean > 0 else 0.0,
            disp_ratio=((sum(move) / len(move)) / mean) if mean > 0 and move else 0.0,
        )
        lst = self.internal_obs if internal else self.swing_obs
        if len(lst) >= 100:
            lst.pop()
        lst.insert(0, ob)
        return ob

    def _display(self, t: int, internal: bool) -> list[Event]:
        out: list[Event] = []
        hp, lp = (self.ih, self.il) if internal else (self.sh, self.sl)
        trend = self.internal_trend if internal else self.swing_trend
        c = self.C[t]
        c1 = self.C[t - 1] if t else None
        key_h, key_l = ("ih", "il") if internal else ("sh", "sl")
        # bullish: crossover(close, high pivot) and not crossed and extraCondition
        extra = (self.ih.cur != self.sh.cur) if internal else True
        prev_h = self._prev_lvl[key_h]
        if (
            hp.cur is not None
            and c > hp.cur
            and c1 is not None
            and prev_h is not None
            and c1 <= prev_h
            and not hp.crossed
            and extra
        ):
            kind = "CHoCH" if trend == BEARISH else "BOS"
            hp.crossed = True
            trend = BULLISH
            out.append(
                Event(t, kind, BULLISH, internal, hp.cur, self._store_ob(hp, internal, BULLISH, t))
            )
        extra = (self.il.cur != self.sl.cur) if internal else True
        prev_l = self._prev_lvl[key_l]
        if (
            lp.cur is not None
            and c < lp.cur
            and c1 is not None
            and prev_l is not None
            and c1 >= prev_l
            and not lp.crossed
            and extra
        ):
            kind = "CHoCH" if trend == BULLISH else "BOS"
            lp.crossed = True
            trend = BEARISH
            out.append(
                Event(t, kind, BEARISH, internal, lp.cur, self._store_ob(lp, internal, BEARISH, t))
            )
        if internal:
            self.internal_trend = trend
        else:
            self.swing_trend = trend
        return out

    def _delete_obs(self, t: int) -> None:
        for lst in (self.internal_obs, self.swing_obs):
            lst[:] = [
                ob
                for ob in lst
                if not (
                    (ob.bias == BEARISH and self.H[t] > ob.high)
                    or (ob.bias == BULLISH and self.L[t] < ob.low)
                )
            ]

    def step(self, o: float, h: float, lo: float, c: float, v: float = 0.0) -> list[Event]:
        t = len(self.C)
        self.V.append(float(v))
        self.H.append(h)
        self.L.append(lo)
        self.C.append(c)
        self._update_atr(t, h, lo)
        hv = self.atr is not None and (h - lo) >= 2 * self.atr
        self.PH.append(lo if hv else h)
        self.PL.append(h if hv else lo)
        # updateTrailingExtremes
        self.top = h if self.top is None else max(h, self.top)
        self.bottom = lo if self.bottom is None else min(lo, self.bottom)
        self._structure("swing", t)
        self._structure("internal", t, internal=True)
        self._structure("eq", t, equal=True)
        ev = self._display(t, True) + self._display(t, False)
        self._delete_obs(t)
        self._prev_lvl = {
            "sh": self.sh.cur,
            "sl": self.sl.cur,
            "ih": self.ih.cur,
            "il": self.il.cur,
        }
        return ev

    # --- premium / discount zones from the trailing extremes -------------------------
    def zone(self, price: float) -> str | None:
        if self.top is None or self.bottom is None or self.top <= self.bottom:
            return None
        t, b = self.top, self.bottom
        if price >= 0.95 * t + 0.05 * b:
            return "premium"
        if price <= 0.95 * b + 0.05 * t:
            return "discount"
        return "equilibrium" if 0.525 * b + 0.475 * t <= price <= 0.525 * t + 0.475 * b else "other"


if (
    __name__ == "__main__"
):  # self-check: a V-shape produces CHoCHs and an order block; no look-ahead
    import numpy as np

    px = (
        list(np.linspace(100, 140, 30))
        + list(np.linspace(140, 90, 40))
        + list(np.linspace(90, 150, 40))
    )
    s = SMC(swing=5, internal=2, eq_len=2)
    evs = []
    for p in px:
        evs += s.step(p, p + 1, p - 1, p)
    kinds = {(e.kind, e.direction) for e in evs}
    assert ("CHoCH", 1) in kinds and any(d == -1 for _, d in kinds), kinds  # first break has no prior trend: BOS
    assert all(e.ob is None or e.ob.bar < e.bar for e in evs)
    print("smc self-check ok", len(evs), "events", sorted(kinds))
