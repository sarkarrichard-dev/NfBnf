"""Live reader for the OI-flow bias: the direction rule the strategy lab found best for credit selling.

``strategies.oi_signals.read`` compares today's FIRST recorded option-chain snapshot with the newest
one and lets four things vote (support/resistance walls moving, put-vs-call writing near spot, the
put/call OI ratio, max pain late on expiry day). Two or more votes the same way make the bias
BULLISH or BEARISH. In the lab (real recorded chain, real Dhan charges, 19 sessions) selling a credit
spread in that direction beat selling it on the CPR / EMA trend by a wide margin, so the live sell
lane can take its direction from it (see ``sell_strategy.evaluate_sell_signal``).

Cheap enough for every scan: the session's first snapshot is read once and cached; each call then
reads only the newest snapshot (two indexed lookups on ``chain``). Never raises, returns None when
there is not enough recorded data yet -- the caller then keeps its normal rule.

``SELL_OI_FLOW`` (process environment / settings): ``paper`` (default) uses it only while the app is
NOT in LIVE mode, so a tuning change never reaches real money by default; ``on`` uses it in every
mode; ``off`` never.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta
from typing import Any

from index_ai import market_log
from index_ai.strategies import oi_signals

STALE_AFTER = timedelta(minutes=10)  # the newest recorded snapshot must be this fresh

# (instrument, session) -> (first snapshot rows, expiry); a session's first snapshot never changes
_FIRST: dict[tuple[str, str], tuple[list[dict[str, Any]], str]] = {}

_COLS = "ts, expiry, spot, strike, opt_type, oi, ltp, bid, ask, iv"


def mode() -> str:
    raw = os.getenv("SELL_OI_FLOW", "paper").strip().lower()
    return raw if raw in {"paper", "on", "off"} else "paper"


def active(trading_mode: str) -> bool:
    """Should the live sell lane use the OI-flow direction in this trading mode?"""
    m = mode()
    if m == "off":
        return False
    return m == "on" or str(trading_mode).upper() != "LIVE"


def buy_agrees(trading_mode: str, action: str, flow: dict[str, Any] | None) -> bool:
    """BUY_OI_AGREES=paper|on|off (default paper): keep a buy only when the OI-flow bias
    points the same way. Same paper/live meaning as SELL_OI_FLOW; no read means no buy."""
    m = os.getenv("BUY_OI_AGREES", "paper").strip().lower()
    if m == "off" or (m != "on" and str(trading_mode).upper() == "LIVE"):
        return True
    want = {"BUY_CALL": "BULLISH", "BUY_PUT": "BEARISH"}.get(str(action).upper())
    return bool(flow) and str(flow.get("bias", "")).upper() == want


def _rows_at(db, instrument: str, session: str, expiry: str, ts: str) -> list[dict[str, Any]]:
    cur = db.execute(
        f"SELECT {_COLS} FROM chain WHERE session=? AND instrument=? AND expiry=? AND ts=? "
        "ORDER BY strike",
        (session, instrument, expiry, ts),
    )
    return [dict(r) for r in cur.fetchall()]


def _first_snapshot(db, instrument: str, session: str) -> tuple[list[dict[str, Any]], str] | None:
    """The session's first snapshot of the nearest tradable expiry. (Each scan records the nearest
    AND the next expiry as separate snapshots, so everything here is per expiry.)"""
    key = (instrument, session)
    if key in _FIRST:
        return _FIRST[key]
    row = db.execute(
        "SELECT MIN(expiry) FROM chain WHERE session=? AND instrument=? AND expiry>=?",
        (session, instrument, session),
    ).fetchone()
    if not row or not row[0]:  # nothing tradable recorded yet: look again next scan
        return None
    expiry = row[0]
    first_ts = db.execute(
        "SELECT MIN(ts) FROM chain WHERE session=? AND instrument=? AND expiry=?",
        (session, instrument, expiry),
    ).fetchone()[0]
    out = (_rows_at(db, instrument, session, expiry, first_ts), expiry)
    _FIRST[key] = out
    return out


def current(
    instrument_key: str, session: str, now: datetime | None = None
) -> dict[str, Any] | None:
    """The OI-flow read (``bias``, ``score``, ``votes``, ``why``, ``at``) for today, or None."""
    try:
        instrument = instrument_key.strip().upper()
        with market_log.connect() as db:
            first = _first_snapshot(db, instrument, session)
            if first is None:
                return None
            first_rows, expiry = first
            latest = db.execute(
                "SELECT MAX(ts) FROM chain WHERE session=? AND instrument=? AND expiry=?",
                (session, instrument, expiry),
            ).fetchone()
            if not latest or not latest[0] or latest[0] <= first_rows[0]["ts"]:
                return None  # need a second snapshot to see any change
            when = datetime.fromisoformat(latest[0])
            clock = now or datetime.now(when.tzinfo)
            if clock - when > STALE_AFTER:
                return None
            now_rows = _rows_at(db, instrument, session, expiry, latest[0])
        if not now_rows:
            return None
        out = oi_signals.read(first_rows, now_rows, session)
        out["at"] = latest[0]
        return out
    except Exception:  # noqa: BLE001 - advisory input: any trouble means "no read", never a crash
        return None
