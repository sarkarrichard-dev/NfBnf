"""BRAIN — spreads signals through the link map and adds them up per stock.

A signal on Tata Motors reaches its suppliers through the same links the Terminal draws; a
sector signal reaches the sector's members and the sectors wired to it; a driver signal reaches
every stock exposed to it. Older signals count for less (half-life below). The per-stock total is
squashed with tanh so a pile of weak headlines can't outvote one strong, direct result."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime

from investing.linkmap import graph as lm
from investing.outlook.models import Signal, parse_iso

HALF_LIFE_DAYS = {"news": 3.0, "result": 25.0}
# A headline about X says less about X's supplier than about X: partners count at most this much.
PARTNER_DAMPING = 0.7
SECTOR_MEMBER_WEIGHT = 0.7
SECTOR_SPILL_WEIGHT = 0.5
LEAN_THRESHOLD = 0.3


@dataclass
class Contribution:
    symbol: str
    kind: str  # own | partner | sector | driver | result
    value: float
    reason: str
    item_id: str
    via: str = ""


def decay(sig: Signal, now: datetime) -> float:
    age_days = max(0.0, (now - parse_iso(sig.ts)).total_seconds() / 86400)
    return 0.5 ** (age_days / HALF_LIFE_DAYS.get(sig.kind, 3.0))


def contributions(g: lm.Graph, signals: list[Signal], now: datetime) -> list[Contribution]:
    cache: dict[tuple[str, str], list[dict]] = {}

    def impact(kind: str, entity: str) -> list[dict]:
        key = (kind, entity)
        if key not in cache:
            try:
                cache[key] = (
                    lm.company_impact(g, entity)["impact"] if kind == "company"
                    else lm.sector_impact(g, entity)["impact"] if kind == "sector"
                    else lm.driver_impact(g, entity)["impact"]
                )
            except KeyError:
                cache[key] = []
        return cache[key]

    out: list[Contribution] = []
    for s in signals:
        w = s.direction * (s.magnitude / 3.0) * decay(s, now)
        if abs(w) < 0.01:
            continue
        if s.entity_kind == "company" and s.entity in g.nodes:
            out.append(Contribution(s.entity, "result" if s.kind == "result" else "own", w, s.reason, s.item_id))
            for r in impact("company", s.entity):
                out.append(Contribution(r["symbol"], "partner", w * r["score"] * PARTNER_DAMPING,
                                        f"{s.entity}: {s.reason}", s.item_id, r["via"]))
        elif s.entity_kind == "sector":
            for m in g.members(s.entity):
                out.append(Contribution(m, "sector", w * SECTOR_MEMBER_WEIGHT, f"{s.entity}: {s.reason}", s.item_id))
            for r in impact("sector", s.entity):
                out.append(Contribution(r["symbol"], "sector", w * r["score"] * SECTOR_SPILL_WEIGHT,
                                        f"{s.entity} → {r['sector']}: {s.reason}", s.item_id, r["via"]))
        elif s.entity_kind == "driver":
            label = g.drivers[s.entity].label if s.entity in g.drivers else s.entity
            for r in impact("driver", s.entity):
                out.append(Contribution(r["symbol"], "driver", w * r["score"], f"{label}: {s.reason}",
                                        s.item_id, r["via"]))
    return out


def lean_label(lean: float) -> str:
    return "lean positive" if lean >= LEAN_THRESHOLD else "lean negative" if lean <= -LEAN_THRESHOLD else "neutral"


def confidence(contribs: list[Contribution]) -> str:
    """How much independent evidence sits behind the lean."""
    items = {c.item_id for c in contribs}
    kinds = {c.kind for c in contribs}
    own = any(c.kind in ("own", "result") for c in contribs)
    if len(items) >= 4 and len(kinds) >= 2 and own:
        return "high"
    if len(items) >= 2 and (own or len(kinds) >= 2):
        return "medium"
    return "low"


def aggregate(contribs: list[Contribution]) -> dict[str, dict]:
    """``{symbol: {"lean": -1..1, "label", "confidence", "contributions": [...]}}``"""
    by: dict[str, list[Contribution]] = {}
    for c in contribs:
        by.setdefault(c.symbol, []).append(c)
    out = {}
    for sym, cs in by.items():
        lean = math.tanh(sum(c.value for c in cs))
        out[sym] = {
            "lean": round(lean, 3),
            "label": lean_label(lean),
            "confidence": confidence(cs),
            "contributions": sorted(cs, key=lambda c: abs(c.value), reverse=True),
        }
    return out
