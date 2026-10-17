"""Wider-stop PAPER test for the sell lane (2026-10-08).

For every PAPER credit spread the scanner places, a "shadow" copy is tracked with the index trail at
each multiple in ``SELL_SHADOW_STOP_MULTS`` (default "1.5,3,10": 10x is effectively "hold to the
15:10 close") times the live width (NIFTY 40 / BANKNIFTY 100 / SENSEX 130
points). The real trade is untouched and exits as always; the shadow rides the same index price on the
tick feed, and when its wider stop is hit (or at the 15:10 square-off) it is priced once from the live
option quotes. ``report()`` then lines the shadow's gross P&L up against the real trade's.

Paper only by construction: shadows are opened only when TRADING_MODE is PAPER, they never place or
change an order, and SELL_SHADOW_STOP=false switches the whole thing off.
"""

from __future__ import annotations

import os
import threading
from typing import Any

from index_ai.atomic_io import atomic_write_json
from index_ai.config import TENANT_DIR

STORE = TENANT_DIR / "sell_shadow.json"
_LOCK = threading.Lock()
_live: dict[str, list[dict[str, Any]]] = {}  # instrument -> open shadows (in memory, hot path)
_loaded = False
_DIRECTION = {"SELL_BULL_PUT_SPREAD": 1, "SELL_BEAR_CALL_SPREAD": -1}
# the ORIGINAL live widths, kept as the fixed reference of this experiment: the live sell stop
# became 1.5x of these on 2026-10-17, so the 1.5x shadow now equals the real stop
LIVE_TRAIL = {"NIFTY": 40.0, "BANKNIFTY": 100.0, "SENSEX": 130.0}


def enabled() -> bool:
    return os.getenv("SELL_SHADOW_STOP", "true").strip().lower() not in {"0", "false", "no", "off"}


def multipliers() -> list[float]:
    raw = os.getenv("SELL_SHADOW_STOP_MULTS") or os.getenv("SELL_SHADOW_STOP_MULT") or "1.5,3,10"
    out = []
    for part in raw.split(","):
        try:
            out.append(max(1.0, float(part)))
        except ValueError:
            continue
    return out or [1.5]


def _read() -> list[dict[str, Any]]:
    try:
        import json

        return json.loads(STORE.read_text(encoding="utf-8"))
    except Exception:
        return []


def _write(rows: list[dict[str, Any]]) -> None:
    atomic_write_json(STORE, rows)


def _ensure_loaded() -> None:
    global _loaded
    if _loaded:
        return
    with _LOCK:
        if _loaded:
            return
        for r in _read():
            if r.get("state") == "open":
                _live.setdefault(str(r["instrument"]), []).append(r)
        _loaded = True


def open_shadow(
    trade_id: str,
    instrument: str,
    action: str,
    entry_index: float,
    option: dict[str, Any],
    opened_at: str,
) -> bool:
    """Start tracking one shadow per multiple for a freshly placed PAPER credit spread. Never raises."""
    try:
        d = _DIRECTION.get(action.upper())
        dist = LIVE_TRAIL.get(instrument.upper())
        if not (enabled() and d and dist and entry_index > 0 and trade_id):
            return False
        _ensure_loaded()
        new = []
        for m in multipliers():
            new.append(
                {
                    "sid": f"{trade_id}@{m:g}",
                    "trade_id": trade_id,
                    "instrument": instrument.upper(),
                    "action": action.upper(),
                    "direction": d,
                    "entry_index": float(entry_index),
                    "mult": m,
                    "dist": round(dist * m, 2),
                    "best": float(entry_index),
                    "state": "open",
                    "opened_at": opened_at,
                    "option": option,
                }
            )
        with _LOCK:
            rows = _read()
            rows.extend(new)
            _write(rows)
            for row in new:
                _live.setdefault(row["instrument"], []).append(row)
        return True
    except Exception:
        return False


def on_tick(key: str, px: float) -> list[dict[str, Any]]:
    """Hot path (every index tick): move each shadow's best and report the ones whose wider stop was
    just crossed. Pure memory, no I/O."""
    if not _loaded:
        _ensure_loaded()
    hits = []
    for r in _live.get(key, ()):
        if r.get("state") != "open" or r.get("hit"):
            continue
        d = r["direction"]
        r["best"] = max(r["best"], px) if d > 0 else min(r["best"], px)
        stop = r["best"] - r["dist"] if d > 0 else r["best"] + r["dist"]
        if (d > 0 and px <= stop) or (d < 0 and px >= stop):
            r["hit"] = True  # claimed: the caller prices and closes it exactly once
            r["stop"] = round(stop, 2)
            r["exit_index"] = px
            hits.append(r)
    return hits


def open_shadows() -> list[dict[str, Any]]:
    _ensure_loaded()
    return [r for rows in _live.values() for r in rows if r.get("state") == "open"]


def close_shadow(sid: str, pnl_rupees: float | None, reason: str, closed_at: str) -> None:
    """Record the shadow's priced exit. ``pnl_rupees`` None = could not be priced (abandoned)."""
    try:
        with _LOCK:
            rows = _read()
            for r in rows:
                if r.get("sid") == sid and r.get("state") == "open":
                    r.update(
                        state="closed" if pnl_rupees is not None else "abandoned",
                        shadow_pnl=None if pnl_rupees is None else round(float(pnl_rupees), 2),
                        exit_reason=reason,
                        closed_at=closed_at,
                        exit_index=r.get("exit_index"),
                    )
                    r.pop("option", None)  # the legs are no longer needed once priced
            _write(rows)
            for k, lst in list(_live.items()):
                _live[k] = [x for x in lst if x.get("sid") != sid]
    except Exception:
        pass


def report(trades: list[dict[str, Any]]) -> dict[str, Any]:
    """Each shadow multiple vs the real trades, gross P&L on the trades both have closed."""
    by_id = {str(t.get("id")): t for t in trades}
    all_rows = _read()
    out: dict[str, Any] = {
        "enabled": enabled(),
        "open": len([r for r in all_rows if r.get("state") == "open"]),
        "mults": {},
    }
    for m in sorted({r.get("mult") for r in all_rows if r.get("mult")} | set(multipliers())):
        rows, sh, re_ = [], 0.0, 0.0
        for r in all_rows:
            t = by_id.get(str(r.get("trade_id")))
            if r.get("mult") != m or r.get("state") != "closed" or not t or t.get("pnl") is None:
                continue
            real, shadow = float(t["pnl"]), float(r["shadow_pnl"])
            sh += shadow
            re_ += real
            rows.append(
                {
                    "trade_id": r["trade_id"],
                    "instrument": r["instrument"],
                    "action": r["action"],
                    "opened_at": r["opened_at"],
                    "real": round(real, 2),
                    "shadow": round(shadow, 2),
                    "diff": round(shadow - real, 2),
                    "exit_reason": r.get("exit_reason"),
                }
            )
        n = len(rows)
        out["mults"][f"{m:g}"] = {
            "mult": m,
            "trades": n,
            "real_gross": round(re_, 2),
            "shadow_gross": round(sh, 2),
            "diff": round(sh - re_, 2),
            "rows": sorted(rows, key=lambda x: x["opened_at"], reverse=True)[:15],
        }
    n_max = max((v["trades"] for v in out["mults"].values()), default=0)
    out["note"] = (
        f"{n_max} paired trades so far; wait for about 40 before changing any stop"
        if n_max < 40
        else "enough pairs to judge"
    )
    return out


if __name__ == "__main__":  # self-check: bull-put shadow survives a dip the live stop would not
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory() as td:
        STORE = Path(td) / "s.json"  # noqa: F811
        os.environ["SELL_SHADOW_STOP_MULTS"] = "1.5"
        assert open_shadow("t1", "NIFTY", "SELL_BULL_PUT_SPREAD", 22500.0, {"legs": []}, "x")
        assert on_tick("NIFTY", 22520.0) == []  # best 22520, stop 22460
        assert on_tick("NIFTY", 22470.0) == []  # a live 40-pt stop (22480) would have fired here
        hit = on_tick("NIFTY", 22455.0)
        assert len(hit) == 1 and hit[0]["stop"] == 22460.0
        assert on_tick("NIFTY", 22400.0) == []  # claimed once
        close_shadow("t1@1.5", -321.0, "wide stop", "y")
        assert open_shadows() == []
    print("sell_shadow self-check ok")
