"""Check the seed graph against real prices: do linked stocks actually move together?

For every company link (SRC > DST) we compare *market-adjusted* daily returns
(stock minus the Nifty, so "everything rose with the market" doesn't count as a
link). For every driver effect we compare weekly returns of the driver's price
proxy (Brent, USDINR, ...) against the stock. Results land in
``memory/linkmap/validation.json`` and are overlaid on the dashboard.

Pure maths lives in :func:`evaluate`; price download is behind a provider so the
tests (and any other data source) can swap it. The default provider is yfinance
— install with ``pip install yfinance`` (not a core dependency).
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd

from investing.linkmap.graph import Graph

INDEX_TICKER = "^NSEI"
MIN_DAILY_OBS = 120
MIN_WEEKLY_OBS = 60

# provider(tickers, lookback_days) -> {ticker: close series indexed by date}
PriceProvider = Callable[[list[str], int], dict[str, pd.Series]]


def ticker_for(symbol: str) -> str:
    return f"{symbol}.NS"


def _verdict(corr_adj: float, t_adj: float, n: int, min_n: int) -> str:
    if n < min_n:
        return "INSUFFICIENT"
    if corr_adj >= 0.25 and t_adj >= 3:
        return "CONFIRMED"
    if corr_adj >= 0.12 and t_adj >= 2:
        return "MODERATE"
    if corr_adj <= -0.12 and t_adj <= -2:
        return "CONTRADICTED"
    return "NOT_SUPPORTED"


def evaluate(x: pd.Series, y: pd.Series, sign: int, *, min_n: int) -> dict:
    """How well does ``sign * y`` follow ``x``? Both are return series on a shared index."""
    df = pd.concat([x.rename("x"), y.rename("y")], axis=1).dropna()
    n = len(df)
    if n < 10 or df["x"].std() == 0 or df["y"].std() == 0:
        return {"n": n, "verdict": "INSUFFICIENT"}
    corr = float(df["x"].corr(df["y"]))
    corr_adj = corr * sign
    t = corr * math.sqrt((n - 2) / max(1e-9, 1 - corr**2))
    t_adj = t * sign
    # next-period relationship: does x today lead y tomorrow?
    lead = float(df["x"].corr(df["y"].shift(-1))) if n > 20 else float("nan")
    sd = float(df["x"].std())
    up = df[df["x"] > sd]
    dn = df[df["x"] < -sd]
    hit_up = float((up["y"] * sign > 0).mean()) if len(up) >= 5 else None
    hit_dn = float((dn["y"] * sign < 0).mean()) if len(dn) >= 5 else None
    # average move of y per +1% move in x (simple regression slope)
    beta = float(df["x"].cov(df["y"]) / df["x"].var())
    return {
        "n": n,
        "corr": round(corr_adj, 3),
        "t": round(t_adj, 2),
        "lead_corr": None if math.isnan(lead) else round(lead * sign, 3),
        "hit_when_src_up": None if hit_up is None else round(hit_up, 3),
        "hit_when_src_down": None if hit_dn is None else round(hit_dn, 3),
        "beta": round(beta * sign, 3),
        "verdict": _verdict(corr_adj, t_adj, n, min_n),
    }


def _returns(close: pd.Series) -> pd.Series:
    s = close.dropna()
    s.index = pd.to_datetime(s.index).tz_localize(None).normalize()
    return s.pct_change().dropna()


def _weekly(close: pd.Series) -> pd.Series:
    s = close.dropna()
    s.index = pd.to_datetime(s.index).tz_localize(None).normalize()
    return s.resample("W-FRI").last().pct_change().dropna()


def run(g: Graph, provider: PriceProvider, lookback_days: int = 1100) -> dict:
    need = {INDEX_TICKER}
    for n in g.nodes:
        need.add(ticker_for(n))
    for d in g.drivers.values():
        if d.proxy:
            need.add(d.proxy)
    prices = provider(sorted(need), lookback_days)
    index_ret = _returns(prices[INDEX_TICKER]) if INDEX_TICKER in prices else None
    index_wk = _weekly(prices[INDEX_TICKER]) if INDEX_TICKER in prices else None

    def excess_daily(sym: str) -> pd.Series | None:
        close = prices.get(ticker_for(sym))
        if close is None or index_ret is None:
            return None
        r = _returns(close)
        return r - index_ret.reindex(r.index)

    def excess_weekly(sym: str) -> pd.Series | None:
        close = prices.get(ticker_for(sym))
        if close is None or index_wk is None:
            return None
        r = _weekly(close)
        return r - index_wk.reindex(r.index)

    links: dict[str, dict] = {}
    missing: set[str] = set()
    for lk in g.links:
        x, y = excess_daily(lk.src), excess_daily(lk.dst)
        if x is None or y is None:
            missing.update(s for s, v in ((lk.src, x), (lk.dst, y)) if v is None)
            continue
        links[f"{lk.src}>{lk.dst}"] = evaluate(x, y, lk.sign, min_n=MIN_DAILY_OBS)

    effects: dict[str, dict] = {}
    for e in g.effects:
        d = g.drivers[e.driver]
        if not d.proxy or d.proxy not in prices:
            continue
        driver_wk = _weekly(prices[d.proxy])
        # for the Nifty itself, compare raw stock returns; otherwise market-adjusted
        if d.proxy == INDEX_TICKER:
            close = prices.get(ticker_for(e.symbol))
            y = _weekly(close) if close is not None else None
        else:
            y = excess_weekly(e.symbol)
        if y is None:
            missing.add(e.symbol)
            continue
        effects[f"{e.driver}>{e.symbol}"] = evaluate(driver_wk, y, e.sign, min_n=MIN_WEEKLY_OBS)

    return {
        "generated": datetime.now(UTC).isoformat(timespec="seconds"),
        "lookback_days": lookback_days,
        "method": "links: market-adjusted daily returns; drivers: weekly returns of the proxy",
        "links": links,
        "effects": effects,
        "missing_symbols": sorted(missing),
    }


# ---------------------------------------------------------------- storage


def validation_path() -> Path:
    from index_ai.config import MEMORY_DIR

    return MEMORY_DIR / "linkmap" / "validation.json"


def load_validation() -> dict | None:
    p = validation_path()
    if not p.is_file():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def save_validation(result: dict) -> Path:
    p = validation_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(result, indent=1), encoding="utf-8")
    tmp.replace(p)
    return p


# ---------------------------------------------------------------- default provider


def yfinance_provider(tickers: list[str], lookback_days: int) -> dict[str, pd.Series]:
    try:
        import yfinance as yf
    except ImportError as exc:  # pragma: no cover - depends on the user's machine
        raise RuntimeError("yfinance is not installed — run: pip install yfinance") from exc
    out: dict[str, pd.Series] = {}
    for i in range(0, len(tickers), 40):
        chunk = tickers[i : i + 40]
        df = yf.download(
            chunk,
            period=f"{max(lookback_days // 365 + 1, 1)}y",
            interval="1d",
            auto_adjust=True,
            progress=False,
            group_by="ticker",
            threads=True,
        )
        for t in chunk:
            try:
                col = df[t]["Close"] if len(chunk) > 1 else df["Close"]
            except KeyError:
                continue
            col = col.dropna()
            if len(col):
                out[t] = col
    return out
