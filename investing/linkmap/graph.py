"""Company/sector/driver influence graph — pure data, no I/O beyond the seed file.

Reads ``seed.txt`` (see the header there for the line format) and answers three
questions: if company X does well, who else is likely to move (and which way);
if a sector rallies, which stocks outside it follow or suffer; and if a macro
driver (crude, rupee, rates...) moves, which stocks are exposed.

Scores are *relative* link strengths in -1..+1, not forecasts of percent moves.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

SEED_PATH = Path(__file__).resolve().parent / "seed.txt"
# Links backed by a quoted filing/concall passage (written by ``extract.apply``).
# They override a seed link for the same pair, so a sourced link always wins.
SOURCED_PATH = Path(__file__).resolve().parent / "sourced.txt"

# Each extra hop is weaker than the one before it.
HOP_DECAY = 0.5
# A sector-to-sector link is a blanket statement about the whole sector, so it
# counts for less against any single stock than a named company link does.
SECTOR_EDGE_WEIGHT = 0.35
MAX_HOPS = 3


@dataclass(frozen=True)
class Node:
    symbol: str
    name: str
    sector: str


@dataclass(frozen=True)
class Link:
    src: str
    dst: str
    sign: int
    strength: int
    kind: str
    note: str


@dataclass(frozen=True)
class SectorLink:
    src: str
    dst: str
    sign: int
    strength: int
    note: str


@dataclass(frozen=True)
class Driver:
    id: str
    label: str
    proxy: str | None
    note: str


@dataclass(frozen=True)
class Effect:
    driver: str
    symbol: str
    sign: int
    strength: int
    note: str


@dataclass
class Graph:
    nodes: dict[str, Node] = field(default_factory=dict)
    links: list[Link] = field(default_factory=list)
    sector_links: list[SectorLink] = field(default_factory=list)
    drivers: dict[str, Driver] = field(default_factory=dict)
    effects: list[Effect] = field(default_factory=list)

    @property
    def sectors(self) -> list[str]:
        return sorted({n.sector for n in self.nodes.values()})

    def members(self, sector: str) -> list[str]:
        return sorted(s for s, n in self.nodes.items() if n.sector == sector)


def _sign(token: str) -> int:
    token = token.strip()
    if token in ("+", "+1"):
        return 1
    if token in ("-", "-1"):
        return -1
    raise ValueError(f"bad sign {token!r}")


def parse(text: str) -> Graph:
    g = Graph()
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        tag, _, rest = line.partition(" ")
        parts = [p.strip() for p in rest.split("|")]
        try:
            if tag == "N":
                sym, name, sector = parts
                g.nodes[sym] = Node(sym, name, sector)
            elif tag == "L":
                pair, sign, strength, kind, note = parts
                src, dst = (x.strip() for x in pair.split(">"))
                g.links.append(Link(src, dst, _sign(sign), int(strength), kind, note))
            elif tag == "SL":
                pair, sign, strength, note = parts
                src, dst = (x.strip() for x in pair.split(">"))
                g.sector_links.append(SectorLink(src, dst, _sign(sign), int(strength), note))
            elif tag == "D":
                did, label, proxy, note = parts
                g.drivers[did] = Driver(did, label, None if proxy in ("-", "") else proxy, note)
            elif tag == "E":
                pair, sign, strength, note = parts
                did, sym = (x.strip() for x in pair.split(">"))
                g.effects.append(Effect(did, sym, _sign(sign), int(strength), note))
            else:
                raise ValueError(f"unknown tag {tag!r}")
        except ValueError as exc:
            raise ValueError(f"seed.txt line {lineno}: {exc} — {line!r}") from exc
    return g


def check(g: Graph) -> list[str]:
    """Human-readable integrity problems; empty list means the seed is consistent."""
    problems: list[str] = []
    sectors = set(g.sectors)
    seen: set[tuple[str, str]] = set()
    for lk in g.links:
        for s in (lk.src, lk.dst):
            if s not in g.nodes:
                problems.append(f"link {lk.src}>{lk.dst}: unknown symbol {s}")
        if lk.src == lk.dst:
            problems.append(f"link {lk.src}>{lk.dst}: self link")
        if not 1 <= lk.strength <= 3:
            problems.append(f"link {lk.src}>{lk.dst}: strength {lk.strength} not in 1..3")
        if (lk.src, lk.dst) in seen:
            problems.append(f"link {lk.src}>{lk.dst}: duplicate")
        seen.add((lk.src, lk.dst))
    for sl in g.sector_links:
        for s in (sl.src, sl.dst):
            if s not in sectors:
                problems.append(f"sector link {sl.src}>{sl.dst}: unknown sector {s}")
        if not 1 <= sl.strength <= 3:
            problems.append(f"sector link {sl.src}>{sl.dst}: strength {sl.strength} not in 1..3")
    seen_e: set[tuple[str, str]] = set()
    for e in g.effects:
        if e.driver not in g.drivers:
            problems.append(f"effect {e.driver}>{e.symbol}: unknown driver")
        if e.symbol not in g.nodes:
            problems.append(f"effect {e.driver}>{e.symbol}: unknown symbol")
        if not 1 <= e.strength <= 3:
            problems.append(f"effect {e.driver}>{e.symbol}: strength {e.strength} not in 1..3")
        if (e.driver, e.symbol) in seen_e:
            problems.append(f"effect {e.driver}>{e.symbol}: duplicate")
        seen_e.add((e.driver, e.symbol))
    return problems


def merge_sourced(g: Graph, sourced: Graph) -> None:
    """Fold sourced links into ``g``; a sourced link replaces a seed link for the same pair."""
    by_pair = {(lk.src, lk.dst): i for i, lk in enumerate(g.links)}
    for lk in sourced.links:
        i = by_pair.get((lk.src, lk.dst))
        if i is None:
            by_pair[(lk.src, lk.dst)] = len(g.links)
            g.links.append(lk)
        else:
            g.links[i] = lk


@lru_cache(maxsize=1)
def load() -> Graph:
    g = parse(SEED_PATH.read_text(encoding="utf-8"))
    if SOURCED_PATH.is_file():
        merge_sourced(g, parse(SOURCED_PATH.read_text(encoding="utf-8")))
    problems = check(g)
    if problems:
        raise ValueError("link map seed is inconsistent:\n  " + "\n  ".join(problems))
    return g


# ---------------------------------------------------------------- propagation


def _label(score: float) -> str:
    a = abs(score)
    if a >= 0.5:
        return "strong"
    if a >= 0.2:
        return "moderate"
    return "weak"


def _combine(path_scores: list[float]) -> float:
    """Best path counts fully, the rest add at 30% — many weak paths can't outvote a direct link."""
    if not path_scores:
        return 0.0
    ordered = sorted(path_scores, key=abs, reverse=True)
    total = ordered[0] + 0.3 * sum(ordered[1:])
    return max(-1.0, min(1.0, total))


@dataclass
class _Path:
    nodes: list[str]
    notes: list[str]
    score: float


def _node_edges(g: Graph) -> dict[str, list[Link]]:
    out: dict[str, list[Link]] = {}
    for lk in g.links:
        out.setdefault(lk.src, []).append(lk)
    return out


def _walk(g: Graph, seeds: dict[str, float], hops: int) -> dict[str, list[_Path]]:
    """Follow company links outward from ``seeds`` for up to ``hops`` steps."""
    edges = _node_edges(g)
    found: dict[str, list[_Path]] = {}
    frontier = [_Path([s], [], w) for s, w in seeds.items()]
    for depth in range(1, hops + 1):
        nxt: list[_Path] = []
        for p in frontier:
            for lk in edges.get(p.nodes[-1], []):
                if lk.dst in p.nodes:
                    continue
                score = p.score * lk.sign * (lk.strength / 3.0) * (HOP_DECAY if depth > 1 else 1.0)
                np_ = _Path(p.nodes + [lk.dst], p.notes + [f"{lk.kind}: {lk.note}"], score)
                found.setdefault(lk.dst, []).append(np_)
                nxt.append(np_)
        frontier = nxt
    return found


def _rows(g: Graph, scored: dict[str, list[_Path]], exclude: set[str]) -> list[dict]:
    rows = []
    for sym, paths in scored.items():
        if sym in exclude or sym not in g.nodes:
            continue
        score = _combine([p.score for p in paths])
        if abs(score) < 0.03:
            continue
        best = max(paths, key=lambda p: abs(p.score))
        n = g.nodes[sym]
        rows.append(
            {
                "symbol": sym,
                "name": n.name,
                "sector": n.sector,
                "score": round(score, 3),
                "direction": "up" if score > 0 else "down",
                "strength": _label(score),
                "hops": len(best.nodes) - 1,
                "via": " → ".join(best.nodes),
                "why": best.notes[-1] if best.notes else "",
                "paths": len(paths),
            }
        )
    rows.sort(key=lambda r: abs(r["score"]), reverse=True)
    return rows


def company_impact(g: Graph, symbol: str, hops: int = 2) -> dict:
    """If ``symbol`` rises, who is likely to rise (+) or fall (-) with it."""
    symbol = symbol.upper()
    if symbol not in g.nodes:
        raise KeyError(symbol)
    hops = max(1, min(hops, MAX_HOPS))
    scored = _walk(g, {symbol: 1.0}, hops)
    # Sector-level statements apply to the company's own sector, one step out.
    me = g.nodes[symbol]
    for sl in g.sector_links:
        if sl.src != me.sector:
            continue
        w = sl.sign * (sl.strength / 3.0) * SECTOR_EDGE_WEIGHT
        for m in g.members(sl.dst):
            scored.setdefault(m, []).append(
                _Path([symbol, m], [f"sector: {sl.note}"], w)
            )
    node = g.nodes[symbol]
    peers = [m for m in g.members(node.sector) if m != symbol]
    return {
        "symbol": symbol,
        "name": node.name,
        "sector": node.sector,
        "hops": hops,
        "same_sector": peers,
        "impact": _rows(g, scored, {symbol}),
        "drivers": [
            {
                "driver": e.driver,
                "label": g.drivers[e.driver].label,
                "sign": e.sign,
                "strength": e.strength,
                "note": e.note,
            }
            for e in g.effects
            if e.symbol == symbol
        ],
    }


def sector_impact(g: Graph, sector: str, hops: int = 2) -> dict:
    """If the whole ``sector`` rallies, who outside it follows or suffers."""
    members = g.members(sector)
    if not members:
        raise KeyError(sector)
    hops = max(1, min(hops, MAX_HOPS))
    scored = _walk(g, {m: 1.0 for m in members}, hops)
    for sl in g.sector_links:
        if sl.src != sector:
            continue
        w = sl.sign * (sl.strength / 3.0)
        for m in g.members(sl.dst):
            scored.setdefault(m, []).append(_Path([sector, m], [f"sector: {sl.note}"], w))
    rows = _rows(g, scored, set(members))
    sector_rows = {}
    for r in rows:
        sector_rows.setdefault(r["sector"], []).append(r["score"])
    by_sector = sorted(
        (
            {"sector": s, "score": round(sum(v) / len(v), 3), "stocks": len(v)}
            for s, v in sector_rows.items()
        ),
        key=lambda r: abs(r["score"]),
        reverse=True,
    )
    return {
        "sector": sector,
        "members": [
            {"symbol": m, "name": g.nodes[m].name} for m in members
        ],
        "hops": hops,
        "impact": rows,
        "by_sector": by_sector,
    }


def driver_impact(g: Graph, driver_id: str) -> dict:
    """Stocks exposed to a macro driver, plus second-order followers of the big movers."""
    mirror = {"crude_down": "crude_up", "rupee_stronger": "rupee_weaker"}
    flip = driver_id in mirror
    base = mirror.get(driver_id, driver_id)
    if driver_id not in g.drivers or base not in g.drivers:
        raise KeyError(driver_id)
    rows = []
    for e in g.effects:
        if e.driver != base or e.symbol not in g.nodes:
            continue
        sign = -e.sign if flip else e.sign
        score = sign * e.strength / 3.0
        n = g.nodes[e.symbol]
        rows.append(
            {
                "symbol": e.symbol,
                "name": n.name,
                "sector": n.sector,
                "score": round(score, 3),
                "direction": "up" if score > 0 else "down",
                "strength": _label(score),
                "hops": 0,
                "via": g.drivers[driver_id].label,
                "why": e.note,
                "paths": 1,
            }
        )
    rows.sort(key=lambda r: (-abs(r["score"]), r["symbol"]))
    d = g.drivers[driver_id]
    return {"driver": driver_id, "label": d.label, "note": d.note, "proxy": d.proxy, "impact": rows}


def search(g: Graph, query: str, limit: int = 12) -> list[dict]:
    q = query.strip().lower()
    if not q:
        return []
    hits = []
    for n in g.nodes.values():
        sym, name = n.symbol.lower(), n.name.lower()
        rank = 0 if sym == q else 1 if sym.startswith(q) else 2 if q in name or q in sym else None
        if rank is not None:
            hits.append((rank, n.symbol, {"symbol": n.symbol, "name": n.name, "sector": n.sector}))
    hits.sort(key=lambda h: (h[0], h[1]))
    return [h[2] for h in hits[:limit]]
