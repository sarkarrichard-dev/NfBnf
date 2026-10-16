"""Investing section API — read-only, no orders, no money path."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException

router = APIRouter(prefix="/api/investing", tags=["investing"])


@router.get("/screen")
async def screen(limit: int = 40) -> dict:
    from investing.screener import run_screen

    try:
        rows = await asyncio.to_thread(run_screen, limit=limit)
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from exc
    return {"rows": rows, "count": len(rows)}


# ---------------------------------------------------------------- link map
# Read-only research: who moves with whom. See investing/linkmap/seed.txt.

_MIRROR = {"crude_down": "crude_up", "rupee_stronger": "rupee_weaker"}


def _overlay(rows: list[dict], validation: dict | None, key_for) -> None:
    """Attach the real-price check to each row whose link was tested."""
    if not validation:
        return
    for r in rows:
        key = key_for(r)
        v = (validation.get("links", {}).get(key) or validation.get("effects", {}).get(key)) if key else None
        if v:
            r["check"] = v


def _linkmap_meta() -> dict:
    from investing.linkmap import graph, validate

    g = graph.load()
    v = validate.load_validation()
    return {
        "sectors": [{"name": s, "stocks": len(g.members(s))} for s in g.sectors],
        "drivers": [{"id": d.id, "label": d.label, "proxy": d.proxy} for d in g.drivers.values()],
        "stocks": [
            {"symbol": n.symbol, "name": n.name, "sector": n.sector} for n in g.nodes.values()
        ],
        "counts": {
            "stocks": len(g.nodes),
            "links": len(g.links),
            "sector_links": len(g.sector_links),
            "driver_effects": len(g.effects),
        },
        "validation": (
            None
            if v is None
            else {
                "generated": v.get("generated"),
                "links_checked": len(v.get("links", {})),
                "effects_checked": len(v.get("effects", {})),
            }
        ),
    }


def _linkmap_company(symbol: str, hops: int) -> dict:
    from investing.linkmap import graph, validate

    g = graph.load()
    out = graph.company_impact(g, symbol, hops)
    _overlay(
        out["impact"],
        validate.load_validation(),
        lambda r: f"{out['symbol']}>{r['symbol']}" if r["hops"] == 1 and "→" in r["via"] else None,
    )
    return out


def _linkmap_sector(name: str, hops: int) -> dict:
    from investing.linkmap import graph

    return graph.sector_impact(graph.load(), name, hops)


def _linkmap_driver(driver_id: str) -> dict:
    from investing.linkmap import graph, validate

    g = graph.load()
    out = graph.driver_impact(g, driver_id)
    base = _MIRROR.get(driver_id, driver_id)
    _overlay(out["impact"], validate.load_validation(), lambda r: f"{base}>{r['symbol']}")
    if driver_id in _MIRROR:  # tested against the base driver; the opposite move mirrors it
        for r in out["impact"]:
            r.pop("check", None)
    return out


@router.get("/linkmap/meta")
async def linkmap_meta() -> dict:
    return await asyncio.to_thread(_linkmap_meta)


@router.get("/linkmap/search")
async def linkmap_search(q: str = "") -> dict:
    from investing.linkmap import graph

    return {"results": graph.search(graph.load(), q)}


@router.get("/linkmap/company")
async def linkmap_company(symbol: str, hops: int = 2) -> dict:
    try:
        return await asyncio.to_thread(_linkmap_company, symbol, hops)
    except KeyError as exc:
        raise HTTPException(404, f"unknown symbol {symbol}") from exc


@router.get("/linkmap/sector")
async def linkmap_sector(name: str, hops: int = 2) -> dict:
    try:
        return await asyncio.to_thread(_linkmap_sector, name, hops)
    except KeyError as exc:
        raise HTTPException(404, f"unknown sector {name}") from exc


@router.get("/linkmap/driver")
async def linkmap_driver(id: str) -> dict:
    try:
        return await asyncio.to_thread(_linkmap_driver, id)
    except KeyError as exc:
        raise HTTPException(404, f"unknown driver {id}") from exc


@router.get("/linkmap/prices")
async def linkmap_prices(symbols: str = "", indices: bool = True) -> dict:
    """Real daily-price summaries (Dhan) for the Terminal page; soft-fails with a reason."""
    from investing.linkmap import prices

    reason = await asyncio.to_thread(prices.availability)
    if reason:
        return {"available": False, "reason": reason, "prices": {}, "pending": []}
    wanted = [s for s in symbols.split(",") if s.strip()]
    if indices:
        wanted += list(prices.INDEX_KEYS)
    out = await asyncio.to_thread(prices.get_prices, wanted)
    return {"available": True, "reason": None, **out}


# the outlook system (news / results / brain) lives in its own package
from investing.outlook.api import router as _outlook_router  # noqa: E402

router.include_router(_outlook_router)
