"""FLESH — read-only outlook endpoints plus one write: run a heartbeat now.

Everything blocking (SQLite, feed downloads, the LLM) runs in ``asyncio.to_thread``."""

from __future__ import annotations

import asyncio
import os
import threading

from fastapi import APIRouter, HTTPException

from index_ai.config import SHARED_READ_ONLY

router = APIRouter(prefix="/outlook")
_beat_lock = threading.Lock()


def _brain():
    """(tagger or None, mode name) — LLM only when a key is configured."""
    from index_ai import llm
    from investing.linkmap import graph
    from investing.outlook.brain.llm import LlmTagger

    if llm.enabled():
        return LlmTagger(graph.load(), llm.ask), "llm"
    return None, "rules"


def _sources():
    from investing.outlook.sources.feeds import load_sources

    return load_sources()


def _store():
    from investing.outlook.store import Store

    return Store()


def _health() -> dict:
    from investing.outlook import heartbeat

    return heartbeat.health(_store(), _brain()[1], [s.name for s in _sources()])


def _beat() -> dict:
    from investing.linkmap import graph
    from investing.outlook import heartbeat

    if not _beat_lock.acquire(blocking=False):
        raise RuntimeError("a heartbeat is already running")
    try:
        tagger, _ = _brain()
        watch = [s.strip().upper() for s in os.getenv("OUTLOOK_WATCH", "").split(",") if s.strip()]
        results = None
        if watch:
            from investing.outlook.sources.results import YfinanceResults

            results = YfinanceResults()
        return heartbeat.run_once(_store(), graph.load(), _sources(), llm=tagger, results=results, watch=watch)
    finally:
        _beat_lock.release()


@router.get("/health")
async def outlook_health() -> dict:
    return await asyncio.to_thread(_health)


@router.get("/stock")
async def outlook_stock(symbol: str) -> dict:
    from investing.linkmap import graph
    from investing.outlook import outlook

    try:
        return await asyncio.to_thread(lambda: outlook.stock_outlook(_store(), graph.load(), symbol))
    except KeyError as exc:
        raise HTTPException(404, f"unknown symbol {symbol}") from exc


@router.get("/sector")
async def outlook_sector(name: str) -> dict:
    from investing.linkmap import graph
    from investing.outlook import outlook

    try:
        return await asyncio.to_thread(lambda: outlook.sector_outlook(_store(), graph.load(), name))
    except KeyError as exc:
        raise HTTPException(404, f"unknown sector {name}") from exc


@router.get("/items")
async def outlook_items(limit: int = 40) -> dict:
    return {"items": await asyncio.to_thread(lambda: _store().recent_items(min(max(limit, 1), 200)))}


@router.post("/beat")
async def outlook_beat() -> dict:
    """Run one heartbeat now (feeds → brain → signals). Safe to press repeatedly; overlapping runs are refused."""
    if SHARED_READ_ONLY:  # no per-subscriber LLM spend: the main instance refreshes the shared Outlook
        raise HTTPException(409, "The market outlook is refreshed by the main instance only.")
    try:
        return await asyncio.to_thread(_beat)
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/scoreboard")
async def outlook_scoreboard(horizon_days: int = 5) -> dict:
    from investing.linkmap import prices
    from investing.outlook import scoreboard

    def run() -> dict:
        return scoreboard.evaluate(_store(), prices.dhan_fetch, horizon_days)

    reason = await asyncio.to_thread(prices.availability)
    if reason:
        return {"verdict": "unavailable", "note": reason}
    return await asyncio.to_thread(run)
