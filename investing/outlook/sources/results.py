"""Quarterly results from Yahoo Finance (via yfinance) reduced to growth rates.

``pip install yfinance`` on the machine that runs the heartbeat. The parsing is split from
the download so it can be tested on a plain DataFrame."""

from __future__ import annotations

import math

from investing.outlook.models import ResultMetrics


def _bad(x) -> bool:
    return x is None or (isinstance(x, float) and math.isnan(x))


def _growth(now, then) -> float | None:
    try:
        if _bad(now) or _bad(then) or then == 0:
            return None
        return float(now) / float(then) - 1 if then > 0 else None
    except (TypeError, ValueError):
        return None


def metrics_from_income_stmt(symbol: str, stmt) -> ResultMetrics | None:
    """``stmt``: yfinance ``quarterly_income_stmt`` (rows = line items, columns = quarter-ends, newest first)."""
    if stmt is None or getattr(stmt, "empty", True) or stmt.shape[1] < 2:
        return None

    def row(*names):
        for n in names:
            if n in stmt.index:
                return stmt.loc[n]
        return None

    rev, ni, op = row("Total Revenue", "Operating Revenue"), row("Net Income"), row("Operating Income")
    if rev is None:
        return None
    cols = list(stmt.columns)
    yoy = 4 if len(cols) > 4 else None
    margin = None
    if op is not None and yoy:
        m_now = _ratio(op.iloc[0], rev.iloc[0])
        m_then = _ratio(op.iloc[yoy], rev.iloc[yoy])
        margin = None if m_now is None or m_then is None else (m_now - m_then) * 100
    return ResultMetrics(
        symbol=symbol,
        period=str(cols[0])[:10],
        rev_yoy=_growth(rev.iloc[0], rev.iloc[yoy]) if yoy else None,
        rev_qoq=_growth(rev.iloc[0], rev.iloc[1]),
        profit_yoy=_growth(ni.iloc[0], ni.iloc[yoy]) if ni is not None and yoy else None,
        profit_qoq=_growth(ni.iloc[0], ni.iloc[1]) if ni is not None else None,
        margin_change_pp=margin,
    )


def _ratio(a, b) -> float | None:
    try:
        return None if _bad(a) or _bad(b) or not b else float(a) / float(b)
    except (TypeError, ValueError):
        return None


class YfinanceResults:
    def fetch(self, symbol: str) -> ResultMetrics | None:
        try:
            import yfinance as yf
        except ImportError as exc:  # pragma: no cover - the user's machine
            raise RuntimeError("yfinance is not installed — run: pip install yfinance") from exc
        return metrics_from_income_stmt(symbol, yf.Ticker(f"{symbol}.NS").quarterly_income_stmt)
