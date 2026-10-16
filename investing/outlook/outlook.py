"""FLESH-facing composition — what the dashboard shows for a stock or a sector."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from investing.linkmap import graph as lm
from investing.outlook.brain import propagate
from investing.outlook.store import Store

WINDOW_DAYS = 14
TOP_REASONS = 8


def _agg(store: Store, g: lm.Graph, now: datetime) -> dict[str, dict]:
    since = (now - timedelta(days=WINDOW_DAYS)).isoformat(timespec="seconds")
    return propagate.aggregate(propagate.contributions(g, store.signals_since(since), now))


def _present(store: Store, entry: dict) -> dict:
    cs = entry["contributions"]
    items = store.items_by_ids({c.item_id for c in cs[:TOP_REASONS * 2]})
    reasons, seen = [], set()
    for c in cs:
        key = (c.item_id, c.kind)
        if key in seen:
            continue
        seen.add(key)
        it = items.get(c.item_id, {})
        reasons.append({
            "kind": c.kind, "value": round(c.value, 3), "reason": c.reason, "via": c.via,
            "title": it.get("title"), "url": it.get("url"), "source": it.get("source"),
            "published": it.get("published"),
        })
        if len(reasons) >= TOP_REASONS:
            break
    by_kind: dict[str, float] = {}
    for c in cs:
        by_kind[c.kind] = by_kind.get(c.kind, 0.0) + c.value
    return {"lean": entry["lean"], "label": entry["label"], "confidence": entry["confidence"],
            "by_kind": {k: round(v, 3) for k, v in by_kind.items()}, "reasons": reasons}


def stock_outlook(store: Store, g: lm.Graph, symbol: str, now: datetime | None = None) -> dict:
    symbol = symbol.upper()
    if symbol not in g.nodes:
        raise KeyError(symbol)
    now = now or datetime.now(UTC)
    entry = _agg(store, g, now).get(symbol)
    result = store.get_result(symbol)
    base = {"symbol": symbol, "name": g.nodes[symbol].name, "sector": g.nodes[symbol].sector,
            "result": None if result is None else {k: result[k] for k in ("period", "label", "score", "payload")}}
    if entry is None:
        return {**base, "lean": 0.0, "label": "no signals", "confidence": "none", "by_kind": {}, "reasons": []}
    return {**base, **_present(store, entry)}


def sector_outlook(store: Store, g: lm.Graph, sector: str, now: datetime | None = None) -> dict:
    members = g.members(sector)
    if not members:
        raise KeyError(sector)
    now = now or datetime.now(UTC)
    agg = _agg(store, g, now)
    rows = [{"symbol": m, "name": g.nodes[m].name, "lean": agg[m]["lean"], "label": agg[m]["label"],
             "confidence": agg[m]["confidence"]} for m in members if m in agg]
    rows.sort(key=lambda r: r["lean"], reverse=True)
    lean = sum(r["lean"] for r in rows) / len(members) if rows else 0.0
    return {"sector": sector, "lean": round(lean, 3), "label": propagate.lean_label(lean) if rows else "no signals",
            "covered": len(rows), "members": len(members), "stocks": rows}
