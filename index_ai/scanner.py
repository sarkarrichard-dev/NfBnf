from __future__ import annotations

import asyncio
import functools
import logging
import time
import os
from collections import deque
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

import httpx

from index_ai import tenant
from index_ai.config import AppSettings, settings
from index_ai.dhan import DhanClient
from index_ai.dhan_errors import DhanAuthError, DhanRateLimitError, explain_dhan_http_error
from index_ai.executor import execute_plan
from index_ai.exit import close_open_trade
from index_ai.instruments import configured_index_keys, get_instrument, unconfigured_index_keys
from index_ai.learning import open_trades_for_mode, update_trade_trail_meta
from index_ai.market_clock import (
    format_ist_display,
    is_market_open,
    is_pre_open_analysis_window,
    is_square_off_window,
    is_trading_entries_allowed,
    market_status,
    now_ist,
    now_ist_iso,
    today_ist_date,
)
from index_ai.strategies.strategy_router import trade_lane
from index_ai.chart_live import fetch_supertrend_snapshot
from index_ai.planner import plan_instrument
from index_ai.risk import kill_switch_state
from index_ai.strategies.credit_spread import is_credit_option
from index_ai import sell_shadow
from index_ai.mtm import enrich_open_trade_mtm
from index_ai.position_exits import (
    is_intraday_stale_open,
    strategy_exit_reason,
)
from index_ai.scan_health import DEFAULT_TIMEOUT, ScanHealth, gather_limited, run_stage
from index_ai.trailing import evaluate_open_trade

_log_py = logging.getLogger(__name__)
_health = ScanHealth()
# data health (shown on the Operations tab): when each index last scanned OK, and today's error counts
_scan_ok_at: dict[str, float] = {}
_errors_today: dict[str, Any] = {"day": "", "counts": {}}
_ERROR_EVENTS = frozenset(
    {"scan_error", "trail_check_error", "stage_error", "rate_limited", "supertrend_refresh_error", "shadow_price_error"}
)

SCAN_INTERVAL_SECONDS = 90
COOLDOWN_MINUTES = 20
INDEX_SCAN_GAP_SECONDS = 5
# 2026-10-11 (owner: "not getting information from Dhan quick enough"): a full cycle took ~2m15s, of which
# the index scans were ~20 s of Dhan calls (4 per index: candles, expiry list, 2 option chains) -- the rest
# was the slow stages (futures paper, spread sampling, reconcile) and a fixed 90 s sleep. The index scans
# now run on their own clock so a decision sees data at most INDEX_SCAN_INTERVAL_SECONDS + ~20 s old.
# INDEX_SCAN_OWN_LOOP=false restores the single combined loop.
INDEX_SCAN_INTERVAL_SECONDS = max(15, int(os.getenv("INDEX_SCAN_INTERVAL_SECONDS", "30")))


def _own_scan_loop() -> bool:
    return os.getenv("INDEX_SCAN_OWN_LOOP", "true").strip().lower() not in {"0", "false", "no", "off"}
# Indices scanned concurrently. Dhan rate-limits per second, so keep this small;
# 2-3 covers the configured universe in one round instead of N serial rounds.
# 1 = one index at a time, the same Dhan request pattern as when scans blocked
# the loop. Dhan throttles the option chain to ~1 request per 3 s; raise with care.
INDEX_SCAN_CONCURRENCY = int(os.getenv("INDEX_SCAN_CONCURRENCY", "1"))
TRAIL_INDEX_GAP_SECONDS = 0.8
# Open positions are re-priced and their stops/trails checked on their own
# fast loop, not only once per full index scan (which takes ~3 min with all
# three indices + option chains). Richard, 2026-09-24: must be under 60s; 2026-10-24: 20s is too
# long for the Rs 3,000 per-lot hard stop (it needs fresh option prices), so 5s. Dhan's LTP
# endpoints allow about one request per second and a check makes ~2, so do not go below 2.
TRAIL_FAST_SECONDS = max(2, int(os.getenv("TRAIL_FAST_SECONDS", "5")))
BOOT_AUTO_START_DELAY_SECONDS = 1.5
# If the internet is down when the server boots (common right after the PC wakes or starts),
# keep trying instead of giving up for the whole trading day (1 Oct 2026: no scanner, no
# option-chain or spread recording from 09:47 until a manual restart at 21:26).
BOOT_NETWORK_RETRY_SECONDS = 60.0
BOOT_NETWORK_RETRY_MAX = 720  # 12 hours of once-a-minute tries
_NETWORK_ERROR_MARKERS = (
    "getaddrinfo",
    "errno 11001",
    "errno 11002",
    "errno 10060",
    "errno 10061",
    "errno 10051",
    "name or service not known",
    "network is unreachable",
    "timed out",
    "connection error",
    "connection aborted",
    "max retries exceeded",
)


def _looks_like_network_error(text: str) -> bool:
    """True when a Dhan check failed because the machine cannot reach the internet, not
    because Dhan rejected the token."""
    low = str(text or "").lower()
    return any(m in low for m in _NETWORK_ERROR_MARKERS)


def auto_start_scanner_enabled() -> bool:
    return os.getenv("AUTO_START_SCANNER", "true").strip().lower() in {
        "1",
        "true",
        "yes",
        "y",
        "on",
    }


@dataclass
class ScannerState:
    running: bool = False
    started_at: str | None = None
    last_cycle_at: str | None = None
    last_error: str | None = None
    last_execute_block: dict[str, Any] | None = None
    auth_blocked: bool = False
    cycles: int = 0
    executions: int = 0
    pre_open_brief_date: str | None = None
    pre_open_brief: dict[str, Any] | None = None
    last_reconcile: dict[str, Any] | None = None
    market_context: dict[str, Any] | None = None
    last_spread_sample: dict[str, Any] | None = None
    last_eod: dict[str, Any] | None = None
    events: deque[dict[str, Any]] = field(default_factory=lambda: deque(maxlen=80))


_state = ScannerState()
_task: asyncio.Task[None] | None = None
_trail_tasks: list[asyncio.Task[None]] = []


def _friendly_error(exc: BaseException) -> str:
    if isinstance(exc, DhanAuthError):
        return str(exc)
    if isinstance(exc, httpx.HTTPStatusError):
        return explain_dhan_http_error(exc.response, "Dhan")
    # asyncio.TimeoutError / builtins.TimeoutError stringify to "" (confirmed:
    # str(asyncio.TimeoutError()) == ""), so every "stage=trails · error="
    # / "stage=index_scans · error=" line in server.log carried zero
    # diagnostic value -- couldn't tell a timeout from a network drop from
    # anything else. Name the class whenever the message itself is empty.
    return str(exc) or type(exc).__name__


def _without_event(payload: dict[str, Any]) -> dict[str, Any]:
    """A paper lane's event dict minus its own 'event' key — that key collides
    with _log's first positional parameter and raises TypeError on **splat."""
    return {k: v for k, v in payload.items() if k != "event"}


# Per-index entry outcomes worth keeping past the 80-item in-memory deque:
# the skips (and why) are what later tells us whether a filter blocks winners.
_DECISION_EVENTS = frozenset(
    {
        "no_trade",
        "plan_blocked",
        "skip_entry_window",
        "skip_paused",
        "skip_open_position",
        "skip_cooldown",
        "skip_entry_guard",
        "skip_brain",
        "executed",
        "execute_blocked",
    }
)


def _record_decision(event: str, fields: dict[str, Any]) -> None:
    from index_ai.market_log import in_background, record_decision

    reason = fields.get("reason") or " · ".join(
        f"{k.split('_')[0]}: {fields[k]}" for k in ("buy_reason", "sell_reason") if fields.get(k)
    )
    extra = {k: v for k, v in fields.items() if k not in ("instrument", "lane", "reason")}
    in_background(
        record_decision,
        fields["instrument"],
        str(fields.get("lane") or "both"),
        event,
        traded=event == "executed",
        reason=reason or None,
        **extra,
    )


def _count_error(event: str, fields: dict[str, Any]) -> None:
    day = today_ist_date()
    if _errors_today["day"] != day:
        _errors_today.update(day=day, counts={})
    text = str(fields.get("error") or "").lower()
    kind = (
        "rate limit" if "rate limit" in text or "429" in text
        else "internet/DNS" if any(w in text for w in ("getaddrinfo", "unreachable", "connect", "network"))
        else "timeout" if "timeout" in text
        else "other"
    )
    _errors_today["counts"][kind] = _errors_today["counts"].get(kind, 0) + 1


def _log(event: str, **fields: Any) -> None:
    if event in _ERROR_EVENTS:
        _count_error(event, fields)
    entry = {"at": now_ist_iso(), "at_ist": market_status()["now_ist"], "event": event, **fields}
    _state.events.appendleft(entry)
    if event in _DECISION_EVENTS and fields.get("instrument"):
        _record_decision(event, fields)
    if fields:
        _log_py.info("%s | %s", event, " · ".join(f"{k}={v}" for k, v in fields.items()))
    else:
        _log_py.info("%s", event)


def _data_health() -> dict[str, Any]:
    now = time.monotonic()
    try:
        from index_ai import tick_feed

        tick_age = tick_feed.status().get("seconds_since_last_tick")
    except Exception:
        tick_age = None
    return {
        "scan_every_s": INDEX_SCAN_INTERVAL_SECONDS if _own_scan_loop() else SCAN_INTERVAL_SECONDS,
        "scan_age_s": {k: round(now - v, 1) for k, v in _scan_ok_at.items()},
        "tick_age_s": tick_age,
        "errors_today": dict(_errors_today["counts"]) if _errors_today["day"] == today_ist_date() else {},
    }


def scanner_status() -> dict[str, Any]:
    cfg = settings()
    ks = kill_switch_state(cfg.risk)
    mkt = market_status()
    return {
        "running": _state.running,
        "started_at": _state.started_at,
        "started_at_ist": format_ist_display(_state.started_at),
        "last_cycle_at": _state.last_cycle_at,
        "last_cycle_at_ist": format_ist_display(_state.last_cycle_at),
        "last_error": _state.last_error,
        "last_execute_block": _state.last_execute_block,
        "auth_blocked": _state.auth_blocked,
        "cycles": _state.cycles,
        "executions": _state.executions,
        "scan_interval_seconds": SCAN_INTERVAL_SECONDS,
        "data_health": _data_health(),
        "indices": list(configured_index_keys()),
        "indices_skipped": list(unconfigured_index_keys()),
        "kill_switch": ks,
        "position_mode": cfg.risk.trading_mode,
        "open_trades": len(open_trades_for_mode(cfg.risk.trading_mode)),
        "open_trades_paper": len(open_trades_for_mode("PAPER")),
        "open_trades_live": len(open_trades_for_mode("LIVE")),
        "pre_open_brief": _state.pre_open_brief,
        "pre_open_brief_date": _state.pre_open_brief_date,
        "market": mkt,
        "health": _health.as_dict(),
        "index_scan_concurrency": INDEX_SCAN_CONCURRENCY,
        "last_reconcile": _state.last_reconcile,
        "market_context": _state.market_context,
        "last_spread_sample": _state.last_spread_sample,
        "last_eod": _state.last_eod,
        "events": list(_state.events),
    }


def _has_open_trade(instrument_key: str, *, mode: str, lane: str | None = None) -> bool:
    for t in open_trades_for_mode(mode):
        if str(t.get("instrument") or "") != instrument_key:
            continue
        if lane is None:
            return True
        if trade_lane(str(t.get("action") or "")) == lane:
            return True
    return False


def _recent_same_action(instrument_key: str, action: str, *, mode: str = "PAPER") -> bool:
    """Block repeat entries for the same index + strategy within the cooldown window."""
    from index_ai.learning import connect, is_live_trade
    from index_ai.market_clock import parse_ist_datetime

    normalized = str(mode or "PAPER").upper()
    cutoff = now_ist() - timedelta(minutes=COOLDOWN_MINUTES)
    with connect() as db:
        rows = db.execute(
            """
            SELECT created_at, mode, status FROM trades
            WHERE instrument = ? AND action = ?
            ORDER BY created_at DESC
            LIMIT 12
            """,
            (instrument_key, action),
        ).fetchall()
    for row in rows:
        live_row = is_live_trade({"mode": row["mode"], "status": row["status"]})
        if normalized == "LIVE" and not live_row:
            continue
        if normalized != "LIVE" and live_row:
            continue
        created = parse_ist_datetime(str(row["created_at"] or ""))
        if created is not None and created >= cutoff:
            return True
    return False


def _note_auth_failure(exc: BaseException) -> None:
    if isinstance(exc, DhanAuthError):
        _state.auth_blocked = True
        _state.last_error = str(exc)


async def _close_trade(
    trade: dict[str, Any],
    client: DhanClient,
    cfg: AppSettings,
    *,
    reason: str,
    index_price: float | None = None,
) -> None:
    trade_id = str(trade["id"])
    try:
        # blocking broker + SQLite work: keep it off the event loop. close_open_trade
        # holds a per-trade lock and re-checks the DB, so a re-close is a no-op.
        result = await asyncio.to_thread(
            close_open_trade,
            trade,
            client=client,
            app_settings=cfg,
            reason=reason,
            index_price=index_price,
        )
        _log(
            "auto_closed",
            trade_id=trade_id,
            instrument=trade.get("instrument"),
            pnl=result.get("pnl"),
            pnl_estimated=result.get("pnl_estimated"),
            reason=reason,
            index_price=index_price,
        )
    except Exception as exc:
        _note_auth_failure(exc)
        _log("close_error", trade_id=trade_id, error=_friendly_error(exc), reason=reason)


async def _fetch_index_prices(
    client: DhanClient,
    *,
    open_list: list[dict[str, Any]] | None = None,
) -> dict[str, float]:
    """One LTP call per index with open trades (avoids duplicate 429s)."""
    trades = open_list if open_list is not None else []
    keys = {str(t.get("instrument") or "") for t in trades if t.get("instrument")}
    prices: dict[str, float] = {}
    for key in sorted(keys):
        try:
            quote = await asyncio.to_thread(client.index_ltp, get_instrument(key))
            prices[key] = float(quote.get("last_price") or 0)
        except Exception as exc:
            _note_auth_failure(exc)
            _log("trail_check_error", instrument=key, error=_friendly_error(exc))
        await asyncio.sleep(TRAIL_INDEX_GAP_SECONDS)
    return prices


async def _close_stale_session_positions(client: DhanClient, cfg: AppSettings) -> None:
    """Flat positions that missed their 15:10 square-off (prior day, or today
    after the close)."""
    open_list = open_trades_for_mode(cfg.risk.trading_mode)
    stale = [t for t in open_list if is_intraday_stale_open(t)]
    if not stale:
        return
    prices = await _fetch_index_prices(client, open_list=stale)
    for trade in stale:
        key = str(trade.get("instrument") or "")
        await _close_trade(
            trade,
            client,
            cfg,
            reason="Missed 15:10 square-off — flat at scanner (IST)",
            index_price=prices.get(key),
        )
        await asyncio.sleep(TRAIL_INDEX_GAP_SECONDS)


async def _catch_up_missed_square_off(cfg: AppSettings) -> None:
    """Market closed but an index position is still open: the 15:10 square-off
    never ran (PC asleep, network down). PAPER is flattened now at the last
    price. LIVE can't be ordered out after hours -- Dhan's own intraday
    auto-square covers MIS positions -- so it alerts instead of pretending."""
    stale = [t for t in open_trades_for_mode(cfg.risk.trading_mode) if is_intraday_stale_open(t)]
    if not stale:
        return
    if cfg.risk.trading_mode == "LIVE":
        from index_ai.notify import alert

        names = ", ".join(sorted({str(t.get("instrument")) for t in stale}))
        alert(
            f"⚠️ <b>LIVE POSITION STILL OPEN AFTER CLOSE</b> — {names}\n"
            "The 15:10 square-off didn't run (app was down). Check Dhan: intraday "
            "positions are normally auto-squared by the broker.",
            key=f"missed-squareoff:{today_ist_date()}",
            window_s=6 * 3600.0,
        )
        _log("missed_square_off_live", count=len(stale), instruments=names)
        return
    await _close_stale_session_positions(DhanClient(cfg.dhan), cfg)


async def _apply_strategy_exits_for_index(
    client: DhanClient,
    cfg: AppSettings,
    instrument_key: str,
    action: str,
    regime: dict[str, Any],
    signal: dict[str, Any] | None = None,
) -> None:
    """Close open trades when CPR regime, EMA flip, or signal opposes the position."""
    active_mode = cfg.risk.trading_mode
    all_open = await asyncio.to_thread(open_trades_for_mode, active_mode)
    open_here = [t for t in all_open if str(t.get("instrument") or "") == instrument_key]
    if not open_here:
        return
    prices = await _fetch_index_prices(client, open_list=open_here)
    for trade in open_here:
        reason = strategy_exit_reason(trade, action, regime, signal=signal)
        if not reason:
            continue
        await _close_trade(
            trade,
            client,
            cfg,
            reason=reason,
            index_price=prices.get(instrument_key),
        )
        await asyncio.sleep(TRAIL_INDEX_GAP_SECONDS)


async def _run_futures_paper(client: DhanClient) -> None:
    """Directional index-futures paper strategy — separate from the options path."""
    try:
        from index_ai.strategies.futures.paper import (
            enabled,
            scan_futures_paper,
            stock_paper_enabled,
        )

        if not (enabled() or stock_paper_enabled()):
            return
        events = await asyncio.to_thread(scan_futures_paper, client)
        for e in events:
            if e.get("event") in {"entry", "exit"}:
                # the lane's own dict carries an "event" key — passing it through
                # as **kwargs collides with _log's first parameter (TypeError)
                _log("futures_paper", kind=e.get("event"), **_without_event(e))
    except Exception as exc:  # never let this break the options scanner
        _note_auth_failure(exc)
        _log("futures_paper_error", error=_friendly_error(exc))


async def _sample_spreads(client: DhanClient) -> None:
    """Measure the live option book — runs whether or not any lane is trading."""
    from index_ai.daily_ops import sample_spreads

    out = await asyncio.to_thread(sample_spreads, client)
    if out.get("sampled"):
        _state.last_spread_sample = out


async def _run_eod_if_due() -> None:
    """After square-off, once a day: retrain the brain and write the session report."""
    from index_ai.daily_ops import eod_due, run_eod

    if not eod_due():
        return
    report = await asyncio.to_thread(run_eod)
    _state.last_eod = {
        "date": report.get("date"),
        "brain_trained": bool((report.get("brain") or {}).get("trained")),
    }
    _log(
        "eod_report",
        date=report.get("date"),
        brain=(report.get("brain") or {}).get("reason")
        or ("trained" if (report.get("brain") or {}).get("trained") else "not trained"),
    )


async def _run_reconcile(client: DhanClient, cfg: AppSettings) -> None:
    """Broker-vs-journal drift check. Read-only unless RECONCILE_AUTO_REPAIR."""
    if cfg.risk.trading_mode != "LIVE":
        return
    from index_ai.reconcile import reconcile

    result = await asyncio.to_thread(reconcile, client, mode="LIVE")
    _state.last_reconcile = result
    if result.get("issues"):
        _log(
            "reconcile_drift",
            issues=len(result["issues"]),
            kinds=sorted({i["kind"] for i in result["issues"]}),
            repaired=len(result.get("repaired") or []),
        )


_trail_lock = asyncio.Lock()

# --- tick-driven stops (Richard, 2026-09-28) -----------------------------------
# The live index tick feed moves each open trade's 1:1 trail with every tick
# and fires the close check the moment a tick crosses the stop, instead of
# waiting for the next fast check (which stays as the fallback if the feed
# drops). Nothing here closes a trade by itself: it only triggers
# _check_trails, which re-prices and closes through the normal path.
_tick_stops: dict[str, list[dict[str, float]]] = {}  # index -> [{dir, dist, best}]
_tick_extremes: dict[str, list[float]] = {}  # index -> [high, low] since last check
_tick_check_pending = False
_tick_cross_px: dict[str, float] = {}  # index -> the tick price that crossed a stop
_sec_to_key: dict[int, str] = {}

# --- tick-driven rupee stop (Richard, 2026-10-24: 5s polling is still too slow) ---------------
# The option legs of every open trade are streamed on the same websocket. When a trade's loss
# computed from those ticks reaches its Rs 3,000-per-lot limit, this only TRIGGERS the normal
# check (_trigger_tick_check): that re-prices over REST and closes through the usual path, so a
# stray tick can cost one extra check but can never close a trade by itself.
LOSS_TICK_COOLDOWN_S = 3.0  # at most one triggered check per trade per 3s while it stays breached
_loss_watch: dict[str, dict[str, Any]] = {}  # trade id -> {legs, limit, last_trigger}
_leg_trades: dict[tuple[int, int], list[str]] = {}  # (segment code, security id) -> trade ids
_leg_px: dict[tuple[int, int], float] = {}  # last traded price per watched leg


def _refresh_loss_watch(open_list: list[dict[str, Any]]) -> None:
    """Rebuild the watch from the open trades and ask the feed to stream their legs."""
    from index_ai import tick_feed
    from index_ai.trailing import trade_loss_limit

    watch: dict[str, dict[str, Any]] = {}
    subs: dict[str, set[int]] = {}
    for t in open_list:
        option = t.get("option") or {}
        if t.get("pnl") is not None:
            continue
        legs = [
            leg
            for leg in (option.get("legs") or [option])
            if isinstance(leg, dict) and leg.get("security_id") is not None
        ]
        rows: list[tuple[int, int, float, float, int]] = []
        for leg in legs:
            seg = str(leg.get("segment") or option.get("segment") or "NSE_FNO")
            code = tick_feed.SEGMENT_CODES.get(seg)
            entry = leg.get("entry_ltp") if leg.get("entry_ltp") is not None else leg.get("ltp")
            qty = int(leg.get("quantity") or option.get("quantity") or 0)
            if code is None or entry is None or qty <= 0:
                rows = []
                break
            tx = str(leg.get("transaction_type") or option.get("transaction_type") or "BUY").upper()
            rows.append((code, int(leg["security_id"]), 1.0 if tx == "BUY" else -1.0, float(entry), qty))
            subs.setdefault(seg, set()).add(int(leg["security_id"]))
        if rows:
            tid = str(t["id"])
            last = _loss_watch.get(tid, {}).get("last_trigger", 0.0)
            watch[tid] = {"legs": rows, "limit": trade_loss_limit(t)[1], "last_trigger": last}
    _loss_watch.clear()
    _loss_watch.update(watch)
    _leg_trades.clear()
    for tid, w in watch.items():
        for code, sid, *_ in w["legs"]:
            _leg_trades.setdefault((code, sid), []).append(tid)
    for stale in set(_leg_px) - set(_leg_trades):
        _leg_px.pop(stale, None)
    for seg, ids in subs.items():
        tick_feed.request_subscribe(seg, sorted(ids))


def _on_leg_tick(leg: tuple[int, int], px: float) -> bool:
    """A tick for a watched option leg. True if it was one (the caller then skips the index logic)."""
    tids = _leg_trades.get(leg)
    if not tids:
        return False
    if px > 0:
        _leg_px[leg] = px
    now = time.monotonic()
    for tid in tids:
        w = _loss_watch.get(tid)
        if not w:
            continue
        prices = [_leg_px.get((c, s)) for c, s, *_ in w["legs"]]
        if any(p is None for p in prices):
            continue  # a spread needs a price for every leg before it has a loss figure
        mtm = sum(sign * (p - entry) * qty for (_c, _s, sign, entry, qty), p in zip(w["legs"], prices))
        if mtm <= -w["limit"] and now - w["last_trigger"] >= LOSS_TICK_COOLDOWN_S:
            w["last_trigger"] = now
            _log("loss_stop_tick", trade=tid, tick_loss=round(-mtm), limit=w["limit"])
            _trigger_tick_check()
    return True


def _stop_spec(trade: dict[str, Any], meta: dict[str, Any]) -> dict[str, float] | None:
    """(direction, distance, best) of a trade's 1:1 index trail, or None."""
    action = str(trade.get("action") or "").upper()
    if "it_best" in meta and meta.get("it_points"):
        d = {"SELL_BULL_PUT_SPREAD": 1.0, "SELL_BEAR_CALL_SPREAD": -1.0}.get(action)
        if d:
            return {"dir": d, "dist": float(meta["it_points"]), "best": float(meta["it_best"])}
    if meta.get("direction") and "entry_index_price" in meta:
        if meta.get("trail_armed"):
            dist, best = meta.get("trail_distance_points"), meta.get("anchor_index_price")
        else:  # not moved yet: the stop is still the initial one below/above entry
            dist, best = meta.get("initial_stop_points"), meta.get("entry_index_price")
        if dist and best:
            return {"dir": float(meta["direction"]), "dist": float(dist), "best": float(best)}
    return None


def on_index_tick(pkt: dict[str, Any]) -> None:
    """Called by the tick feed for every packet (same event loop)."""
    if not _sec_to_key:
        for key in configured_index_keys():
            sid = get_instrument(key).underlying_security_id
            if sid is not None:
                _sec_to_key[int(sid)] = key
    if _leg_trades:
        seg = pkt.get("exchange_segment")
        if _on_leg_tick((int(seg) if seg is not None else -1, int(pkt.get("security_id") or -1)), float(pkt.get("ltp") or 0)):
            return
    key = _sec_to_key.get(int(pkt.get("security_id") or -1))
    px = float(pkt.get("ltp") or 0)
    if not key or px <= 0:
        return
    hits = sell_shadow.on_tick(key, px)  # wider-stop paper shadows (never touches a real order)
    if hits:
        try:
            asyncio.get_running_loop().create_task(
                _price_and_close_shadows(hits, "wider stop hit")
            )
        except RuntimeError:
            pass
    hi, lo = _tick_extremes.get(key, [px, px])
    _tick_extremes[key] = [max(hi, px), min(lo, px)]
    for spec in _tick_stops.get(key, ()):
        if spec["dir"] > 0:
            spec["best"] = max(spec["best"], px)
            crossed = px <= spec["best"] - spec["dist"]
        else:
            spec["best"] = min(spec["best"], px)
            crossed = px >= spec["best"] + spec["dist"]
        if crossed:
            # the check must act on this real traded price even if the market
            # bounces back before it runs -- the stop WAS hit
            _tick_cross_px[key] = px
            _trigger_tick_check()
            return


def _trigger_tick_check() -> None:
    global _tick_check_pending
    if _tick_check_pending or not _state.running:
        return
    _tick_check_pending = True

    async def _run() -> None:
        global _tick_check_pending
        try:
            cfg = settings()
            await _check_trails(DhanClient(cfg.dhan), cfg, refresh_supertrend=False)
        except Exception as exc:
            _log("stage_error", stage="tick_trails", error=_friendly_error(exc))
        finally:
            _tick_check_pending = False

    try:
        asyncio.get_running_loop().create_task(_run())
    except RuntimeError:
        _tick_check_pending = False


async def _check_trails(
    client: DhanClient, cfg: AppSettings, *, refresh_supertrend: bool = True
) -> None:
    # one check at a time: the fast loop and the scan cycle's stage must never
    # both decide to close the same position
    async with _trail_lock:
        await _check_trails_locked(client, cfg, refresh_supertrend=refresh_supertrend)


async def _check_trails_locked(
    client: DhanClient, cfg: AppSettings, *, refresh_supertrend: bool
) -> None:
    open_list = await asyncio.to_thread(open_trades_for_mode, cfg.risk.trading_mode)
    try:
        _refresh_loss_watch(open_list)  # stream the open legs so the rupee stop can react to ticks
    except Exception as exc:  # never let the watch break the trail check itself
        _log("stage_error", stage="loss_watch", error=_friendly_error(exc))
    if not open_list:
        _tick_stops.clear()
        _tick_extremes.clear()
        _tick_cross_px.clear()
        return
    prices = await _fetch_index_prices(client, open_list=open_list)
    for k, px in list(_tick_cross_px.items()):
        prices[k] = px
    _tick_cross_px.clear()
    # ONE batched option-price request per exchange for every open leg, instead of one (or two) per
    # trade per check: with 5 spreads open the old pattern queued 10+ calls every 20 s behind Dhan's
    # per-second limit and produced all of 2026-10-12's 15 rate-limit errors and most of its timeouts.
    from index_ai.mtm import _build_ltp_cache

    try:
        ltp_cache = await asyncio.to_thread(_build_ltp_cache, client, open_list)
    except Exception:
        ltp_cache = {}
    keys = {str(t.get("instrument") or "") for t in open_list if t.get("instrument")}
    new_stops: dict[str, list[dict[str, float]]] = {}
    supertrends: dict[str, dict] = {}
    for key in sorted(keys) if refresh_supertrend else ():
        try:
            supertrends[key] = await asyncio.to_thread(fetch_supertrend_snapshot, client, key)
        except Exception as exc:
            _note_auth_failure(exc)
            _log("supertrend_refresh_error", instrument=key, error=_friendly_error(exc))
        await asyncio.sleep(TRAIL_INDEX_GAP_SECONDS)

    for trade in open_list:
        key = str(trade.get("instrument") or "")
        price = prices.get(key)
        if price is None:
            continue
        try:
            work = dict(trade)
            if is_credit_option((trade.get("option") or {})):
                work = await asyncio.to_thread(
                    functools.partial(enrich_open_trade_mtm, work, client, ltp_cache=ltp_cache)
                )
            elif work.get("pnl") is None:
                try:
                    work = await asyncio.to_thread(
                        functools.partial(enrich_open_trade_mtm, work, client, ltp_cache=ltp_cache)
                    )
                except Exception:
                    pass
            ext = _tick_extremes.get(key)
            if ext:
                # move the trail with the best tick since the last check first,
                # so a peak-then-drop between checks can't slip past the stop
                d = (
                    _stop_spec(work, (work.get("option") or {}).get("trail_meta") or {}) or {}
                ).get("dir", 0)
                fav = ext[0] if d > 0 else ext[1] if d < 0 else None
                if fav is not None:
                    pre = evaluate_open_trade(work, fav, cfg.risk)
                    work = {
                        **work,
                        "option": {**(work.get("option") or {}), "trail_meta": pre["trail"]},
                    }
            evaluation = evaluate_open_trade(
                work,
                price,
                cfg.risk,
                fresh_supertrend=supertrends.get(key),
            )
            update_trade_trail_meta(str(trade["id"]), evaluation["trail"])
            if not evaluation.get("should_exit"):
                spec = _stop_spec(trade, evaluation["trail"])
                if spec:
                    new_stops.setdefault(key, []).append(spec)
            if evaluation.get("should_exit"):
                await _close_trade(
                    trade,
                    client,
                    cfg,
                    reason=str(evaluation.get("exit_reason") or "Trailing stop"),
                    index_price=price,
                )
                await asyncio.sleep(TRAIL_INDEX_GAP_SECONDS)
        except Exception as exc:
            _log("trail_check_error", instrument=key, error=_friendly_error(exc))
    _tick_stops.clear()
    _tick_stops.update(new_stops)
    _tick_extremes.clear()


async def _price_and_close_shadows(rows: list[dict[str, Any]], reason: str) -> None:
    """Price each wider-stop shadow once from live option quotes and record it. Paper-only, read-only
    on the broker; a failure leaves the shadow for the square-off to price. Never raises."""
    from index_ai.strategies.credit_spread import compute_credit_mtm

    today = today_ist_date()
    for r in rows:
        try:
            if str(r.get("opened_at") or "")[:10] != today:
                sell_shadow.close_shadow(r["sid"], None, "stale (different day)", now_ist_iso())
                continue
            client = DhanClient(settings().dhan)
            mtm, _, _ = await asyncio.to_thread(
                compute_credit_mtm, r.get("option") or {}, client, instrument_key=r["instrument"]
            )
            sell_shadow.close_shadow(r["sid"], mtm, reason, now_ist_iso())
        except Exception as exc:
            _log("shadow_price_error", instrument=r.get("instrument"), error=_friendly_error(exc))


async def _square_off_open(client: DhanClient, cfg: AppSettings) -> None:
    open_list = open_trades_for_mode(cfg.risk.trading_mode)
    prices = await _fetch_index_prices(client, open_list=open_list)
    for trade in open_list:
        key = str(trade.get("instrument") or "")
        await _close_trade(
            trade,
            client,
            cfg,
            reason="End-of-session square-off (IST)",
            index_price=prices.get(key),
        )
        await asyncio.sleep(TRAIL_INDEX_GAP_SECONDS)
    await _price_and_close_shadows(sell_shadow.open_shadows(), "End-of-session square-off (IST)")


async def _run_market_context_if_due() -> None:
    """From 09:00 IST — build the day's external context once per session.

    Runs before the first entry (09:20) and needs no broker data, so it works in
    the 09:00-09:15 auction window where there are no live candles yet: NSE
    participant OI (prior session), India VIX, and the derived trading conditions.
    """
    from index_ai.market_context import context as mkt

    cur = mkt.latest()
    if cur and cur.get("session") == today_ist_date():
        return
    ctx = await asyncio.to_thread(mkt.build, refresh=True)
    _state.market_context = ctx
    _log(
        "market_context",
        sources=ctx.get("sources"),
        notes=ctx.get("notes"),
        blocks=(ctx.get("conditions") or {}).get("blocks"),
    )


async def _run_pre_open_brief_if_due(client: DhanClient, cfg: AppSettings) -> None:
    """9:00–9:20 IST — context, OI, spot volume, CPR and EMA before first entry at 9:20."""
    if not is_pre_open_analysis_window():
        return

    await _run_market_context_if_due()

    from index_ai.pre_open_brief import build_pre_open_brief

    brief = await build_pre_open_brief(client, cfg)
    _state.pre_open_brief_date = today_ist_date()
    _state.pre_open_brief = brief
    _log(
        "pre_open_brief",
        summary=brief.get("summary"),
        confidence_bump=brief.get("confidence_bump"),
        notes=brief.get("notes"),
    )
    try:  # one push per IST day — notify.pre_open de-dups on the date itself
        from index_ai.notify import pre_open

        pre_open(brief)
    except Exception:
        pass


def _explain_no_option(
    action: str, plan_reason: Any, buy_data: dict[str, Any], sell_data: dict[str, Any]
) -> Any:
    """`plan.reason` defaults to the generic "No option selected." whenever
    neither lane picked a trade — on its own that reads like an error. Echo
    the real buy/sell reasons instead, so the "scan" log line is
    self-explanatory without needing the separate "no_trade" line after it."""
    if plan_reason != "No option selected." or action != "NO_TRADE":
        return plan_reason
    br = str(buy_data.get("reason") or "").strip()
    sr = str(sell_data.get("reason") or "").strip()
    parts = [p for p in (f"buy: {br}" if br else "", f"sell: {sr}" if sr else "") if p]
    return " · ".join(parts) if parts else plan_reason


async def _scan_index(
    client: DhanClient,
    cfg: AppSettings,
    instrument_key: str,
    *,
    allow_entries: bool = True,
) -> None:
    try:
        # plan_instrument makes several blocking Dhan HTTP calls — run it in a thread
        # so the event loop (and every dashboard poll) keeps serving meanwhile.
        result = await asyncio.to_thread(
            plan_instrument,
            client=client,
            app_settings=cfg,
            instrument_key=instrument_key,
            record_next_expiry=True,
        )
    except Exception as exc:
        _note_auth_failure(exc)
        _log("scan_error", instrument=instrument_key, error=_friendly_error(exc))
        return

    if result.get("error"):
        _log("scan_skip", instrument=instrument_key, reason=result["error"])
        return
    _scan_ok_at[instrument_key] = time.monotonic()

    signal_data = result.get("signal") or {}
    buy_data = result.get("buy_signal") or {}
    sell_data = result.get("sell_signal") or {}
    action = str(signal_data.get("action") or "NO_TRADE")
    plan_data = result.get("plan") or {}

    cpr = result.get("cpr_regime") or {}
    plan_reason = _explain_no_option(action, plan_data.get("reason"), buy_data, sell_data)
    _log(
        "scan",
        instrument=instrument_key,
        action=action,
        buy_action=buy_data.get("action"),
        sell_action=sell_data.get("action"),
        confidence=signal_data.get("confidence"),
        cpr_regime=cpr.get("day_bias"),
        cpr_width_class=cpr.get("width_class"),
        regime=(result.get("regime_read") or {}).get("regime"),
        plan_allowed=plan_data.get("allowed"),
        plan_reason=plan_reason,
    )

    active_mode = cfg.risk.trading_mode
    await _apply_strategy_exits_for_index(client, cfg, instrument_key, action, cpr, signal_data)

    opportunities = list(result.get("opportunities") or [])
    if not opportunities and action != "NO_TRADE" and plan_data.get("allowed"):
        opportunities = [
            {
                "lane": trade_lane(action),
                "signal": signal_data,
                "option": result.get("option"),
                "plan": plan_data,
            }
        ]

    if not opportunities:
        if action == "NO_TRADE":
            _log(
                "no_trade",
                instrument=instrument_key,
                cpr_regime=cpr.get("day_bias"),
                buy_reason=str(buy_data.get("reason") or "")[:200],
                sell_reason=str(sell_data.get("reason") or "")[:200],
                strategy_mode=signal_data.get("strategy_mode"),
            )
        elif not plan_data.get("allowed"):
            _log(
                "plan_blocked",
                instrument=instrument_key,
                action=action,
                reason=str(plan_data.get("reason") or "")[:400],
            )
        return

    if not allow_entries:
        _log(
            "skip_entry_window",
            instrument=instrument_key,
            action=action,
            reason=market_status().get("message"),
        )
        return

    # "pause my trading": no NEW entries. Exits above already ran, so open trades keep being managed.
    if await asyncio.to_thread(tenant.paused):
        _log("skip_paused", instrument=instrument_key, action=action, reason="paused by you")
        return

    from index_ai.executor import ExecutionPlan
    from index_ai.market_clock import is_entry_session_timestamp, now_ist, trading_window_message

    if not is_entry_session_timestamp(now_ist()):
        _log(
            "skip_entry_window",
            instrument=instrument_key,
            action=action,
            reason=trading_window_message(now_ist()),
        )
        return

    for opp in opportunities:
        opp_signal = opp.get("signal") or {}
        opp_action = str(opp_signal.get("action") or "NO_TRADE")
        opp_plan = opp.get("plan") or {}
        lane = str(opp.get("lane") or trade_lane(opp_action))

        if opp_action == "NO_TRADE" or not opp_plan.get("allowed"):
            continue

        if await asyncio.to_thread(_has_open_trade, instrument_key, mode=active_mode, lane=lane):
            _log(
                "skip_open_position",
                instrument=instrument_key,
                action=opp_action,
                lane=lane,
                mode=active_mode,
            )
            continue

        if await asyncio.to_thread(
            _recent_same_action, instrument_key, opp_action, mode=active_mode
        ):
            _log("skip_cooldown", instrument=instrument_key, action=opp_action, lane=lane)
            continue

        regime_read = result.get("regime_read")
        if lane == "sell":
            from index_ai.entry_guard import check as _entry_guard

            guard_block, guard_reason = _entry_guard(
                instrument_key,
                active_mode,
                cpr,
                lane=lane,
                regime_read=regime_read,
                intraday_trend=result.get("intraday_trend"),
            )
        else:
            from index_ai.entry_guard import regime_blocks_lane

            guard_block, guard_reason = regime_blocks_lane(regime_read, lane)
            if not guard_block:
                from index_ai import oi_flow_bias

                flow = await asyncio.to_thread(
                    oi_flow_bias.current, instrument_key, today_ist_date()
                )
                if not oi_flow_bias.buy_agrees(active_mode, opp_action, flow):
                    guard_block, guard_reason = True, "OI flow does not agree with this buy"
        if guard_block:
            _log(
                "skip_entry_guard",
                instrument=instrument_key,
                action=opp_action,
                lane=lane,
                reason=guard_reason,
            )
            continue

        # trade brain: one plain TAKE/SKIP read of the setup, stamped on the trade. Shadow mode
        # (default) blocks nothing; TRADE_BRAIN_ENFORCE=true skips a SKIP verdict.
        from index_ai import trade_brain

        brain = await asyncio.to_thread(
            trade_brain.assess_live,
            opp_signal,
            instrument_key,
            result.get("intraday_trend"),
            result.get("closes_5m"),
        )
        if brain:
            opp_signal = {**opp_signal, "brain": brain}
            if trade_brain.enforce(lane) and not brain["take"]:
                _log(
                    "skip_brain",
                    instrument=instrument_key,
                    action=opp_action,
                    lane=lane,
                    reason="; ".join(brain["reasons"])[:300],
                )
                continue

        plan = ExecutionPlan(
            allowed=True,
            mode=str(opp_plan.get("mode") or cfg.risk.trading_mode),
            reason=str(opp_plan.get("reason") or ""),
            option=opp.get("option"),
            signal=opp_signal,
        )
        exec_result = await asyncio.to_thread(execute_plan, plan, cfg, client)
        if exec_result.get("trade_id") and lane == "sell" and cfg.risk.trading_mode == "PAPER":
            sell_shadow.open_shadow(
                str(exec_result["trade_id"]),
                instrument_key,
                opp_action,
                float(opp_signal.get("price") or 0),
                opp.get("option") or {},
                now_ist_iso(),
            )
        if exec_result.get("trade_id"):
            _state.executions += 1
            _state.last_error = None
            _state.last_execute_block = None
            _log(
                "executed",
                instrument=instrument_key,
                trade_id=exec_result.get("trade_id"),
                status=exec_result.get("status"),
                action=opp_action,
                lane=lane,
            )
        else:
            reason = str(
                exec_result.get("reason")
                or exec_result.get("status")
                or "Execution returned no trade_id"
            )
            _state.last_error = reason[:400]
            _state.last_execute_block = {
                "instrument": instrument_key,
                "action": opp_action,
                "lane": lane,
                "status": exec_result.get("status"),
                "reason": reason[:400],
                "at_ist": market_status()["now_ist"],
            }
            _log(
                "execute_blocked",
                instrument=instrument_key,
                action=opp_action,
                lane=lane,
                status=exec_result.get("status"),
                reason=reason,
            )


async def _exits_while_entries_are_off(client: DhanClient, cfg: AppSettings) -> None:
    """The live kill switch stops NEW entries, never the management of positions already open.

    The fast trail loop keeps the stops running on its own clock; this adds the exit stages that
    otherwise exist only inside the normal cycle, which a tripped switch skips: syncing live order
    states, closing positions left over from an earlier day, and the 15:10 square-off. Without it a
    trade open when the switch trips would not be squared off at 15:10, and the broker only
    auto-closes INTRADAY legs while a short spread leg is MARGIN (DHAN_SELL_PRODUCT_TYPE).
    """
    if cfg.risk.trading_mode == "LIVE":
        from index_ai.dhan_orders import sync_open_live_trades

        await asyncio.to_thread(sync_open_live_trades, client)
    await _close_stale_session_positions(client, cfg)
    if is_square_off_window():
        await _square_off_open(client, cfg)


async def _run_loop() -> None:
    global _state
    _log(
        "scanner_started",
        indices=list(configured_index_keys()),
        skipped=list(unconfigured_index_keys()),
    )
    backoff = SCAN_INTERVAL_SECONDS

    while _state.running:
        cfg = settings()
        mkt = market_status()

        if not cfg.dhan.ready:
            _state.last_error = "Dhan not ready"
            _log("paused", reason=_state.last_error)
            await asyncio.sleep(backoff)
            continue

        if _state.auth_blocked:
            _log("paused", reason="auth_blocked", message=_state.last_error)
            await asyncio.sleep(backoff)
            continue

        if not is_market_open():
            _state.last_error = None
            # EOD still gets a chance every closed cycle it's due — this branch
            # used to `continue` straight past the report stage, so a book that
            # wasn't flat by 15:30 relied on a restart to send the summary.
            try:
                await _run_eod_if_due()
            except Exception as exc:  # never fatal
                _log("cycle_error", stage="eod_report_closed", error=_friendly_error(exc))
            try:  # once per calendar day — never for a routine weekend, only a real holiday
                from index_ai.market_clock import now_ist
                from index_ai.market_holidays import is_nse_holiday
                from index_ai.notify import alert

                today = now_ist().date().isoformat()
                if is_nse_holiday(today):
                    alert(
                        f"\U0001f4c5 <b>MARKET HOLIDAY</b> — {today}\n"
                        "NSE/BSE and the index-futures paper lane are paused today. "
                        "MCX commodities keep their own calendar and may still trade this evening.",
                        key=f"holiday:{today}",
                        window_s=20 * 3600.0,
                    )
            except Exception:
                pass
            from index_ai.daily_ops import eod_due
            from index_ai.market_clock import seconds_to_next_session_open

            if eod_due():
                idle = float(backoff)  # still pending — keep the normal cadence
            else:
                idle = min(1800.0, max(60.0, seconds_to_next_session_open() - 600.0))
            try:
                await _catch_up_missed_square_off(cfg)
            except Exception as exc:
                _log("stage_error", stage="missed_square_off", error=_friendly_error(exc))
            _log(
                "paused",
                reason="market_closed",
                message=mkt["message"],
                next_check_s=int(idle),
            )
            await asyncio.sleep(idle)
            continue

        ks = kill_switch_state(cfg.risk)
        if ks["active"]:
            _state.last_error = "Kill switch active"
            _log("paused", reason="kill_switch", details=ks["reasons"])
            try:  # no new entries, but what is already open must still be managed and closed
                await _exits_while_entries_are_off(DhanClient(cfg.dhan), cfg)
            except Exception as exc:  # never let this stop the loop
                _log("stage_error", stage="kill_switch_exits", error=_friendly_error(exc))
            await asyncio.sleep(backoff)
            continue

        _state.last_error = None
        client = DhanClient(cfg.dhan)
        rate_limited = False
        entries_ok = is_trading_entries_allowed()
        cycle_started = time.monotonic()

        def _stage_failed(name: str, exc: BaseException) -> None:
            _note_auth_failure(exc)
            _log("stage_error", stage=name, error=_friendly_error(exc))

        async def _sync_live() -> None:
            if cfg.risk.trading_mode != "LIVE":
                return
            from index_ai.dhan_orders import sync_open_live_trades

            synced = await asyncio.to_thread(sync_open_live_trades, client)
            if synced:
                _log("live_orders_synced", updated=synced)

        try:
            # Stages are isolated: one failing step no longer aborts the cycle,
            # so a flaky lane can't stop trailing stops from being checked.
            # The paper lanes fetch an option chain + intraday history per
            # index; under Dhan rate-limiting that can run past the 60s
            # default and trip the breaker. Give them room.
            # eod_report (brain retrain, day review, stop re-check, backup) and spread sampling
            # (three option chains) both routinely run past 60 s; the old default turned every
            # one into a logged TimeoutError and counted it toward the stage circuit breaker.
            _slow = {"futures_paper": 150.0, "spread_sampling": 150.0, "eod_report": 900.0}
            for name, factory in (
                ("market_context", _run_market_context_if_due),
                ("live_order_sync", _sync_live),
                ("pre_open_brief", lambda: _run_pre_open_brief_if_due(client, cfg)),
                ("stale_positions", lambda: _close_stale_session_positions(client, cfg)),
                ("trails", lambda: _check_trails(client, cfg)),
                ("futures_paper", lambda: _run_futures_paper(client)),
                ("reconcile", lambda: _run_reconcile(client, cfg)),
                ("spread_sampling", lambda: _sample_spreads(client)),
                ("eod_report", _run_eod_if_due),
            ):
                if not _state.running:
                    break
                await run_stage(
                    _health,
                    name,
                    factory,
                    timeout=_slow.get(name, DEFAULT_TIMEOUT),
                    on_error=_stage_failed,
                )

            if is_square_off_window():
                await run_stage(
                    _health,
                    "square_off",
                    lambda: _square_off_open(client, cfg),
                    on_error=_stage_failed,
                )
            elif not _own_scan_loop():
                keys = [k for k in configured_index_keys()]
                await run_stage(
                    _health,
                    "index_scans",
                    lambda: gather_limited(
                        [
                            (lambda k=k: _scan_index(client, cfg, k, allow_entries=entries_ok))
                            for k in keys
                        ],
                        limit=INDEX_SCAN_CONCURRENCY,
                    ),
                    timeout=SCAN_INTERVAL_SECONDS,
                    on_error=_stage_failed,
                )

            _state.cycles += 1
            _state.last_cycle_at = now_ist_iso()
            _health.last_cycle_ms = (time.monotonic() - cycle_started) * 1000
            backoff = SCAN_INTERVAL_SECONDS
        except DhanRateLimitError as exc:
            rate_limited = True
            _state.last_error = str(exc)
            _log("rate_limited", error=str(exc))
            backoff = min(180, SCAN_INTERVAL_SECONDS * 2)
        except Exception as exc:
            _note_auth_failure(exc)
            _state.last_error = _friendly_error(exc)
            _log("cycle_error", error=_state.last_error)

        await asyncio.sleep(backoff if rate_limited else SCAN_INTERVAL_SECONDS)


async def _index_scan_loop() -> None:
    """The index scans on their own fast clock (see INDEX_SCAN_INTERVAL_SECONDS). Same gates as the
    combined loop: market open, Dhan ready, not auth-blocked, kill switch clear, outside the square-off
    window. Entries still pass the open-position and cooldown checks inside _scan_index."""
    if not _own_scan_loop():
        return
    while _state.running:
        wait = float(INDEX_SCAN_INTERVAL_SECONDS)
        try:
            cfg = settings()
            if (
                cfg.dhan.ready
                and not _state.auth_blocked
                and is_market_open()
                and not is_square_off_window()
                and not kill_switch_state(cfg.risk)["active"]
            ):
                client = DhanClient(cfg.dhan)
                entries_ok = is_trading_entries_allowed()
                keys = list(configured_index_keys())

                def _failed(name: str, exc: BaseException) -> None:
                    _note_auth_failure(exc)
                    _log("stage_error", stage=name, error=_friendly_error(exc))

                await run_stage(
                    _health,
                    "index_scans",
                    lambda: gather_limited(
                        [
                            (lambda k=k: _scan_index(client, cfg, k, allow_entries=entries_ok))
                            for k in keys
                        ],
                        limit=INDEX_SCAN_CONCURRENCY,
                    ),
                    timeout=SCAN_INTERVAL_SECONDS,
                    on_error=_failed,
                )
        except asyncio.CancelledError:
            raise
        except DhanRateLimitError as exc:
            _log("rate_limited", error=str(exc))
            wait = float(min(180, INDEX_SCAN_INTERVAL_SECONDS * 3))
        except Exception as exc:
            _log("stage_error", stage="index_scan_loop", error=_friendly_error(exc))
        await asyncio.sleep(wait)


async def _fast_trail_loop() -> None:
    """Re-price open positions and run their stop/trail every
    TRAIL_FAST_SECONDS while the market is open. The heavier Supertrend
    refresh stays on the full scan cycle."""
    while _state.running:
        try:
            cfg = settings()
            if cfg.dhan.ready and not _state.auth_blocked and is_market_open():
                await _check_trails(DhanClient(cfg.dhan), cfg, refresh_supertrend=False)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            _log("stage_error", stage="fast_trails", error=_friendly_error(exc))
        await asyncio.sleep(TRAIL_FAST_SECONDS)


async def start_scanner() -> dict[str, Any]:
    global _task, _state
    if _state.running:
        return scanner_status()
    cfg = settings()
    if not cfg.dhan.ready:
        raise RuntimeError("Dhan is not ready. Complete login before starting auto trade.")
    _state.auth_blocked = False
    _state.running = True
    _state.started_at = now_ist_iso()
    _task = asyncio.create_task(_run_loop())
    _trail_tasks.append(asyncio.create_task(_fast_trail_loop()))
    _trail_tasks.append(asyncio.create_task(_index_scan_loop()))
    try:
        from index_ai import forecast_chronos

        forecast_chronos.prewarm()
    except Exception:
        pass
    return scanner_status()


async def bootstrap_scanner(*, respect_disable_flag: bool = True) -> dict[str, Any]:
    """Start the scanner when Dhan is ready (used on server boot and /api/auto/start)."""
    if respect_disable_flag and not auto_start_scanner_enabled():
        return {"started": False, "reason": "AUTO_START_SCANNER=false"}
    if _state.running:
        return {"started": True, "reason": "already_running", "status": scanner_status()}

    cfg = settings()
    if not cfg.dhan.ready:
        msg = "Dhan not ready — paste token in dashboard, then restart server or click Start."
        _state.last_error = msg
        _log("auto_start_skipped", reason=msg)
        return {"started": False, "reason": "dhan_not_ready", "message": msg}

    from index_ai.dhan_auth import check_dhan_health

    health = await asyncio.to_thread(check_dhan_health, cfg.dhan)  # blocking network call
    if not health.get("token_ok"):
        issues = "; ".join(health.get("issues") or ["Dhan token not accepted."])
        _state.last_error = issues
        if _looks_like_network_error(issues):
            # not a bad token: do NOT block auth, the boot loop will retry
            _log("auto_start_skipped", reason="network_down", message=issues)
            return {"started": False, "reason": "network_down", "message": issues}
        _state.auth_blocked = True
        _log("auto_start_skipped", reason="token_invalid", message=issues)
        return {"started": False, "reason": "token_invalid", "message": issues}
    if not health.get("charts_ok"):
        issues = "; ".join(health.get("issues") or ["Intraday chart data unavailable."])
        _state.last_error = issues
        if _looks_like_network_error(issues):
            _log("auto_start_skipped", reason="network_down", message=issues)
            return {"started": False, "reason": "network_down", "message": issues}
        _log("auto_start_skipped", reason="charts_unavailable", message=issues)
        return {"started": False, "reason": "charts_unavailable", "message": issues}

    try:
        status = await start_scanner()
        _log("auto_start_ok", trigger="bootstrap")
        return {"started": True, "status": status}
    except RuntimeError as exc:
        _state.last_error = str(exc)
        _log("auto_start_failed", error=str(exc))
        return {"started": False, "reason": "runtime", "message": str(exc)}


async def schedule_boot_auto_start() -> None:
    """Deferred scanner start so startup token refresh can finish first."""
    await asyncio.sleep(BOOT_AUTO_START_DELAY_SECONDS)
    result = await bootstrap_scanner()
    waited = 0
    while result.get("reason") == "network_down" and waited < BOOT_NETWORK_RETRY_MAX:
        if waited == 0:
            _log("boot_auto_start_waiting", reason="no internet at start, will keep trying")
        await asyncio.sleep(BOOT_NETWORK_RETRY_SECONDS)
        waited += 1
        result = await bootstrap_scanner()
    if result.get("started"):
        _log("boot_auto_start", reason=result.get("reason") or "ok", retries=waited)
        if waited:
            try:
                from index_ai import notify

                mins = round(waited * BOOT_NETWORK_RETRY_SECONDS / 60)
                notify.alert(
                    f"Trading app started about {mins} min late: there was no internet when it "
                    "launched, so prices, option chains and spreads were not recorded until now.",
                    key=f"late-start:{now_ist_iso()[:16]}",
                )
            except Exception:
                pass
    else:
        _log("boot_auto_start_skipped", **{k: v for k, v in result.items() if k != "status"})


def queue_bootstrap_scanner() -> None:
    """Start scanner after Dhan login if it is not already running."""
    if _state.running:
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    loop.create_task(bootstrap_scanner())


def clear_auth_block() -> None:
    """Call after a fresh Dhan token is saved."""
    from index_ai.dhan_auth import clear_dhan_health_cache

    clear_dhan_health_cache()
    _state.auth_blocked = False
    _state.last_error = None


async def stop_scanner() -> dict[str, Any]:
    global _task, _state
    _state.running = False
    if _task:
        _task.cancel()
        try:
            await _task
        except asyncio.CancelledError:
            pass
        _task = None
    while _trail_tasks:
        t = _trail_tasks.pop()
        t.cancel()
        try:
            await t
        except asyncio.CancelledError:
            pass
    _log("scanner_stopped")
    return scanner_status()
