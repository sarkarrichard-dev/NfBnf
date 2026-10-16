"""Daily price summaries for the Terminal page — real Dhan data, cached, read-only.

One daily-candle fetch per stock (same ``/charts/historical`` call the futures
paper lane already uses for ATR), turned into last price, 1d/5d/1m change and a
60-day close series for sparklines. Results are cached on disk for ``TTL_SEC``
so repeated page polls never hammer Dhan; the fetch is injectable so tests and
other data sources can swap it.

Nothing here can place an order.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
TTL_SEC = 600
HISTORY_DAYS = 120
SERIES_POINTS = 60
INDEX_KEYS = ("NIFTY", "BANKNIFTY", "SENSEX")
MAX_SYMBOLS = 40

_lock = threading.Lock()

# fetch(symbol) -> ascending list of (YYYY-MM-DD, close)
Fetch = Callable[[str], list[tuple[str, float]]]


def cache_path() -> Path:
    from index_ai.config import MEMORY_DIR

    return MEMORY_DIR / "linkmap" / "prices_cache.json"


def _load_cache() -> dict:
    try:
        return json.loads(cache_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_cache(cache: dict) -> None:
    p = cache_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(cache), encoding="utf-8")
    tmp.replace(p)


def _pct(last: float, then: float | None) -> float | None:
    if not then:
        return None
    return round((last / then - 1) * 100, 2)


def summarize(bars: list[tuple[str, float]]) -> dict:
    """Last close, changes over 1 day / 5 days / ~1 month, and a sparkline series."""
    closes = [c for _, c in bars if c and c > 0]
    if len(closes) < 2:
        return {"error": "not enough price history"}
    last = closes[-1]
    return {
        "last": round(last, 2),
        "as_of": bars[-1][0],
        "chg_1d": _pct(last, closes[-2]),
        "chg_5d": _pct(last, closes[-6]) if len(closes) > 5 else None,
        "chg_1m": _pct(last, closes[-22]) if len(closes) > 21 else None,
        "series": [round(c, 2) for c in closes[-SERIES_POINTS:]],
    }


def _bars_from_frame(frame) -> list[tuple[str, float]]:
    """Dhan daily candles -> (IST date, close), one per day, ascending."""
    out: dict[str, float] = {}
    for ts, close in zip(frame["datetime"], frame["close"], strict=False):
        day = (ts + timedelta(hours=5, minutes=30)).strftime("%Y-%m-%d")
        out[day] = float(close)
    return sorted(out.items())


def dhan_fetch(symbol: str) -> list[tuple[str, float]]:
    """Daily closes for an NSE cash stock or one of NIFTY / BANKNIFTY / SENSEX."""
    from index_ai.config import settings
    from index_ai.dhan import DhanClient, chart_response_to_frame
    from index_ai.instruments import IndexInstrument, get_instrument

    client = DhanClient(settings().dhan)
    now = datetime.now(IST)
    if symbol in INDEX_KEYS:
        inst = get_instrument(symbol)
    else:
        from investing import universe

        meta = universe.load_or_fetch_universe().get(symbol)
        if not meta:
            raise LookupError("not in the F&O stock universe (no Dhan security id)")
        inst = IndexInstrument(
            key=symbol,
            label=symbol,
            underlying_security_id=int(meta["security_id"]),
            underlying_segment="NSE_EQ",
            instrument_type="EQUITY",
            option_segment="NSE_FNO",
            strike_step=1,
            lot_size=1,
            trail_activation_points=0.0,
            trail_distance_points=0.0,
            initial_stop_points=0.0,
        )
    raw = client.historical_daily(
        inst,
        from_date=(now - timedelta(days=HISTORY_DAYS)).strftime("%Y-%m-%d"),
        to_date=now.strftime("%Y-%m-%d"),
    )
    return _bars_from_frame(chart_response_to_frame(raw))


def get_prices(
    symbols: list[str],
    *,
    fetch: Fetch | None = None,
    budget_sec: float = 20.0,
    clock: Callable[[], float] = time.time,
) -> dict:
    """``{"prices": {sym: summary|{"error"}}, "pending": [...]}`` — pending ones didn't fit the time budget."""
    fetch = fetch or dhan_fetch
    wanted = list(dict.fromkeys(s.strip().upper() for s in symbols if s.strip()))[:MAX_SYMBOLS]
    started = clock()
    prices: dict[str, dict] = {}
    pending: list[str] = []
    with _lock:
        cache = _load_cache()
        dirty = False
        for sym in wanted:
            hit = cache.get(sym)
            if hit and clock() - hit.get("t", 0) < TTL_SEC:
                prices[sym] = hit["data"]
                continue
            if clock() - started > budget_sec:
                pending.append(sym)
                continue
            try:
                data = summarize(fetch(sym))
            except Exception as exc:  # noqa: BLE001 - one bad symbol must not sink the page
                data = {"error": str(exc)[:160] or exc.__class__.__name__}
            prices[sym] = data
            # errors are cached too, briefly, so a missing symbol isn't re-fetched every poll
            cache[sym] = {"t": clock() if "error" not in data else clock() - TTL_SEC + 60, "data": data}
            dirty = True
        if dirty:
            _save_cache(cache)
    return {"prices": prices, "pending": pending}


def availability() -> str | None:
    """None if Dhan is usable, else a short human reason."""
    try:
        from index_ai.config import settings

        if not settings().dhan.ready:
            return "Dhan credentials are not set — prices need the Dhan login (Settings tab)."
    except Exception as exc:  # noqa: BLE001 - any config failure just means "unavailable"
        return f"Dhan is not configured: {exc}"
    return None
