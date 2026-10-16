"""CONSCIENCE — grade yesterday's hints against what the stocks then did.

Each heartbeat logs a hint (lean + label) per watched stock per day. ``evaluate`` looks at the
price ``horizon`` days later and reports how often a "lean positive" went up and a "lean negative"
went down. Until it has enough graded hints it says so instead of showing a hit rate."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta

from investing.outlook.store import Store

_log = logging.getLogger(__name__)
MIN_GRADED = 20
Bars = list[tuple[str, float]]


def log_hint(store: Store, day: str, symbol: str, lean: float, label: str) -> None:
    if label in ("lean positive", "lean negative"):  # only log calls actually made
        store.log_hint(day, symbol, lean, label)


def _close_on_or_after(bars: Bars, day: str) -> float | None:
    for d, c in bars:
        if d >= day:
            return c
    return None


def evaluate(store: Store, bars_for: Callable[[str], Bars], horizon_days: int = 5, today: date | None = None) -> dict:
    today = today or datetime.now(UTC).date()
    graded = {"lean positive": [0, 0], "lean negative": [0, 0]}  # [hits, n]
    pending = 0
    cache: dict[str, Bars] = {}
    for h in store.hints():
        start = date.fromisoformat(h["day"])
        end = start + timedelta(days=horizon_days)
        if end > today:
            pending += 1
            continue
        try:
            bars = cache.setdefault(h["symbol"], bars_for(h["symbol"]))
        except Exception as exc:  # noqa: BLE001 - no prices for this one; skip it
            _log.info("scoreboard: no prices for %s: %s", h["symbol"], exc)
            continue
        p0, p1 = _close_on_or_after(bars, start.isoformat()), _close_on_or_after(bars, end.isoformat())
        if not p0 or not p1:
            continue
        up = p1 > p0
        g = graded[h["label"]]
        g[1] += 1
        g[0] += int(up if h["label"] == "lean positive" else not up)
    n = sum(v[1] for v in graded.values())
    rows = {k: {"n": v[1], "hit_rate": round(v[0] / v[1], 3) if v[1] else None} for k, v in graded.items()}
    return {"horizon_days": horizon_days, "graded": n, "pending": pending, "by_label": rows,
            "verdict": "collecting" if n < MIN_GRADED else "ready",
            "note": f"needs {MIN_GRADED}+ graded hints before a hit rate means anything"}
