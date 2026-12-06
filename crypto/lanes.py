"""Crypto lane — both strategies on BTC/ETH perps: size, journal, alert.

``scan_crypto_paper()`` is called from the scanner's crypto task (~60 s). It
never raises: one asset or strategy failing must not stop the others. Paper is
the default; a real Delta order is placed only when ``live_orders_enabled`` is
true (LIVE mode + armed + credentials) — see ``crypto.executor``.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timezone
from typing import Any

import pandas as pd

from crypto import charges, executor, journal
from index_ai import notify, tenant
from crypto.charges import round_trip_cost_usd
from crypto.config import crypto_settings
from crypto.delta import market_data, products
from crypto.delta.client import DeltaClient
from crypto.ml import gate as ml_gate
from crypto.session import crypto_day, in_crypto_session, in_ny_window, ny_session_date
from crypto.sizing import lots_from_margin_budget, size_position
from crypto.strategies import cpr_trend
from crypto.strategies import ichimoku as ichi
from crypto.strategies import ny_n_break as nb
from crypto.strategies.trailing import TrailConfig, bracket_stop_price

logger = logging.getLogger(__name__)

# ponytail: one coarse lock around "read crypto_state.json -> mutate -> write
# it back (+ journal)" for the whole section, not a per-key one. The only two
# writers are one ~60s scan cycle and an occasional manual "Close" click from
# the dashboard, so serializing a whole cycle against a whole manual close is
# cheap and closes the lost-update / double-journal race outright: a manual
# close is now atomic with respect to the scan loop, not just with itself.
# Upgrade to per-key locking only if a real throughput need shows up.
_STATE_LOCK = threading.Lock()

# D-08: three 60-second scans (index_ai/server.py:215-239 sleeps 60s between
# scans). One failed scan is a network blip and must not page Richard; three
# in a row is a real outage, and three minutes is nowhere near the "hours"
# an unconfirmed position could otherwise sit silently. A fixed constant, not
# an env key — nothing here needs per-deployment tuning.
UNCLEAR_ALERT_SECONDS = 180

_ICHI_DAYS = {"15m": 4, "30m": 8, "1h": 15, "2h": 25, "4h": 45, "6h": 60, "1d": 260}

# Every scan cycle's events (enter/exit/wait/error), most-recent-first, so a
# skipped LIVE entry (insufficient wallet, IP block, ML gate, ...) is visible
# on the dashboard even though it's too routine to log to server.log the way
# an enter/exit is. Mirrors index_ai.scanner's own _state.events deque.
_recent_events: deque[dict[str, Any]] = deque(maxlen=60)


def recent_events() -> list[dict[str, Any]]:
    return list(_recent_events)


def _record_events(events: list[dict[str, Any]]) -> None:
    now = datetime.now(timezone.utc).isoformat()
    for ev in events:
        _recent_events.appendleft({"at": now, **ev})


def _plain_reason(raw: str) -> str:
    """The internal reason strings (sizing math, ML gate scores, broker
    error text) are meant for logs, not for reading at a glance. Translate
    the common ones; an unrecognised reason still shows verbatim rather
    than being hidden."""
    low = raw.lower()
    if "ip_not_whitelisted" in low:
        return "Blocked — your internet address isn't approved on Delta right now"
    if low.startswith("sizing:") and "safe bankroll is $0" in low:
        return "Not enough money in the Delta account to open even the smallest position"
    if low.startswith("sizing:") and "safe bankroll is" in low:
        return f"Not enough money in the Delta account ({raw.split(':', 1)[1].strip()})"
    if low.startswith("sizing:") and "over the" in low and "cap" in low:
        return "Would need more money than your per-trade limit allows"
    if low.startswith("sizing:"):
        return f"Couldn't size the trade ({raw.split(':', 1)[1].strip()})"
    if low.startswith("ml gate:"):
        return f"The AI confidence check said no ({raw.split(':', 1)[1].strip()})"
    if "kill switch" in low:
        return f"Live trading paused — {raw.split(':', 1)[-1].strip()}"
    if low.startswith("order rejected:"):
        return f"Delta rejected the order ({raw.split(':', 1)[1].strip()})"
    return raw


def _log_blocked_live(strat: str, sym: str, side: str, reason: str) -> None:
    """A LIVE signal fired but never became a position — Richard wants this
    visible in the trade table itself (same row shape, real reason instead
    of a PnL number), not just a transient banner."""
    now = datetime.now(timezone.utc).isoformat()
    journal.log_blocked(
        {
            "strategy": strat,
            "asset": sym,
            "side": side,
            "mode": "live",
            "day": now[:10],
            "opened_at": now,
            "closed_at": now,
            "reason": _plain_reason(reason),
        }
    )


def enabled() -> bool:
    """The section runs whenever a strategy is enabled. PAPER vs LIVE is the
    execution mode; turning every strategy toggle off is the pause switch."""
    s = crypto_settings()
    return bool(_enabled_strategies(s))


def _enabled_strategies(s) -> list[str]:
    out = []
    if s.ny_nbreak_enabled:
        out.append("ny_n_break")
    if s.ichimoku_enabled:
        out.append("ichimoku")
    if s.ak_roxx_enabled:
        out.append("ak_roxx_pro")
    if s.bb_reversal_enabled:
        out.append("bb_reversal")
    if s.ema_jaguar_enabled:
        out.append("ema_jaguar")
    if s.vp_edge_enabled:
        out.append("vp_edge")
    if s.cpr_trend_enabled:
        out.append("cpr_trend")
    if s.rsi_adx_trend_enabled:
        out.append("rsi_adx_trend")
    if s.smc_retest_enabled:
        out.append("smc_retest_4h")
    if s.alphatrend_enabled:
        out.append("alphatrend_4h")
    return out


# Limit-order 4h strategies (research/realistic_replay.py, 2026-10-14): paper only. Their entries are resting
# limits and their exits partly limits, which the live executor cannot send yet, so they never go live even
# when the readiness bar is cleared (crypto_live_pairs excludes them too).
PAPER_ONLY = frozenset({"smc_retest_4h", "alphatrend_4h"})
# slow strategies hold longer than the lane's default 1-day cap (smc: up to 100 4h bars; alphatrend: until it flips)
_MAX_HOLD_DAYS = {"smc_retest_4h": 20, "alphatrend_4h": 60}


# Strategies proven on only a subset of the configured symbols — see
# crypto/strategies/RESULTS.md. Everything else in _enabled_strategies()
# trades the full s.symbols list; a name here overrides that.
_STRATEGY_SYMBOLS: dict[str, tuple[str, ...]] = {
    # net-positive on these three, net-negative on PAXG/XRP/BNB (2026-09-15)
    "rsi_adx_trend": ("BTCUSD", "ETHUSD", "SOLUSD"),
    # measured 2026-09-29 from the real journal since the 09-10 epoch: XRP was
    # 0/12 (-$74.2, its own entries never even went into profit before the
    # stop caught them), BNB 2/9 (-$33.6), SOL 3/10 (-$24.3) -- three-quarters
    # of the strategy's total loss (-$147.7). BTC/ETH are ~33% win and roughly
    # breakeven-to-positive on the same signal, so this narrows the coin list
    # rather than touching the entry/exit logic itself.
    "ny_n_break": ("BTCUSD", "ETHUSD"),
}


def _symbols_for(strat: str, s) -> tuple[str, ...]:
    return _STRATEGY_SYMBOLS.get(strat, tuple(s.symbols))


def _closed(df: pd.DataFrame) -> pd.DataFrame:
    """Drop the still-forming last bar so signals fire on closed candles only."""
    return df.iloc[:-1].reset_index(drop=True) if len(df) > 1 else df


def _trail_cfg(s) -> TrailConfig:
    return TrailConfig(
        leverage=s.leverage,
        stop_pnl_pct=s.stop_pnl_pct,
        ratchet_step_pnl_pct=s.ratchet_step_pnl_pct,
        tp_trigger_pnl_pct=s.tp_trigger_pnl_pct,
        peak_trail_pnl_pct=s.peak_trail_pnl_pct,
        point_trail_pct=getattr(s, "point_trail_pct", 0.0),
    )


def _ak_roxx_trail(s) -> TrailConfig:
    """ak_roxx_pro's own, much wider trail (Richard, 2026-09-22) — its channel
    band is the real exit (a faithful port of a real indicator), the shared
    trail is only a disaster backstop underneath it, and at the normal shared
    settings it was firing before the channel band nearly every time. Sized
    off the real channel-band exit history: replaying 1,320 backtest trades
    (crypto.backtest.backtest_simple, 7 symbols, 180 days), losing exits were
    a median -11% P&L, 5th percentile -35%, 1st percentile -57% — so -55%
    sits clear of ~98%+ of ordinary channel exits and only catches the true
    tail (the worst recorded were -66% to -95%)."""
    return TrailConfig(
        leverage=s.leverage,
        stop_pnl_pct=55.0,
        ratchet_step_pnl_pct=15.0,
        tp_trigger_pnl_pct=100.0,
        peak_trail_pnl_pct=15.0,
    )


def _trail_cfg_for(strat: str, s) -> TrailConfig:
    return _ak_roxx_trail(s) if strat == "ak_roxx_pro" else _trail_cfg(s)


def _nb_cfg(s) -> nb.NBreakConfig:
    # around-the-clock covers more hours than the 5h NY window, so the per-period
    # cap gets more room (still tunable via the env var).
    default_cap = "6" if getattr(s, "nbreak_allround", False) else "3"
    return nb.NBreakConfig(
        max_trades_per_session=int(
            os.getenv("CRYPTO_NBREAK_MAX_TRADES", default_cap) or default_cap
        ),
        trail=_trail_cfg(s),
    )


def _ichi_cfg(s) -> ichi.IchimokuConfig:
    return ichi.IchimokuConfig(trail=_trail_cfg(s))


def _cpr_trend_cfg(s) -> cpr_trend.CprTrendConfig:
    return cpr_trend.CprTrendConfig(trail=_trail_cfg(s))


def _tuned(name: str) -> dict:
    """Walk-forward params from crypto/ml/optimize.py, else {} → module defaults."""
    try:
        from crypto.ml.optimize import tuned_params

        return tuned_params(name)
    except Exception:
        return {}


def _bb_cfg(s):
    from crypto.strategies.bb_reversal import BBReversalConfig

    return BBReversalConfig(**_tuned("bb_reversal"), trail=_trail_cfg(s))


def _ema_jaguar_cfg(s):
    from crypto.strategies.ema_jaguar import EmaJaguarConfig

    return EmaJaguarConfig(**_tuned("ema_jaguar"), trail=_trail_cfg(s))


def _vp_edge_cfg(s):
    from crypto.strategies.vp_edge import VpEdgeConfig

    return VpEdgeConfig(**_tuned("vp_edge"), trail=_trail_cfg(s))


def _smc_retest_cfg(s):
    from crypto.strategies.smc_retest import SmcRetestConfig

    return SmcRetestConfig()


def _alphatrend_cfg(s):
    from crypto.strategies.alphatrend_flip import AlphaTrendFlipConfig

    return AlphaTrendFlipConfig()


_FRAMES_4H: dict[tuple[str, float], tuple[float, pd.DataFrame]] = {}


def _closed_4h(sym: str, days: float, client) -> pd.DataFrame:
    """4h candles change once per 4 hours, but the scan runs every minute and 160 days is two requests:
    reuse the frame for 5 minutes (the lane acts on closed bars only, so a 5-minute-old frame loses nothing)."""
    now = time.time()
    hit = _FRAMES_4H.get((sym, days))
    if hit and now - hit[0] < 300:
        return hit[1]
    df = _closed(market_data.candles(sym, "4h", days=days, client=client))
    _FRAMES_4H[(sym, days)] = (now, df)
    return df


def _rsi_adx_trend_cfg(s):
    from crypto.strategies.rsi_adx_trend import RsiAdxTrendConfig

    return RsiAdxTrendConfig(trail=_trail_cfg(s))


def _ak_roxx_cfg(s):
    from crypto.strategies.ak_roxx_pro import AkRoxxConfig

    tuned = _tuned("ak_roxx_pro")
    tf = os.getenv("CRYPTO_AK_ROXX_TF", tuned.get("timeframe", "1h")).strip()
    return AkRoxxConfig(**{**tuned, "timeframe": tf}, trail=_ak_roxx_trail(s))


# name -> builder returning (module, timeframe, days-of-history, cfg)
_SIMPLE: dict[str, "Any"] = {}


def _register_simple() -> None:
    from crypto.strategies import (
        ak_roxx_pro,
        alphatrend_flip,
        bb_reversal,
        ema_jaguar,
        rsi_adx_trend,
        smc_retest,
        vp_edge,
    )

    _SIMPLE.update(
        {
            "bb_reversal": lambda s: (bb_reversal, "5m", 2, _bb_cfg(s)),
            "ema_jaguar": lambda s: (ema_jaguar, "5m", 2, _ema_jaguar_cfg(s)),
            "vp_edge": lambda s: (vp_edge, "15m", 6, _vp_edge_cfg(s)),
            "ak_roxx_pro": lambda s: (ak_roxx_pro, _ak_roxx_cfg(s).timeframe, 20, _ak_roxx_cfg(s)),
            "rsi_adx_trend": lambda s: (rsi_adx_trend, "1h", 20, _rsi_adx_trend_cfg(s)),
            "smc_retest_4h": lambda s: (smc_retest, "4h", 160, _smc_retest_cfg(s)),
            "alphatrend_4h": lambda s: (alphatrend_flip, "4h", 160, _alphatrend_cfg(s)),
        }
    )


_register_simple()


def _fx_rate(client: DeltaClient, s) -> float:
    if s.credentials_ready:
        try:
            bal = client.wallet() or []
            usd = sum(float(w.get("balance") or 0) for w in bal if isinstance(w, dict))
            inr = sum(float(w.get("balance_inr") or 0) for w in bal if isinstance(w, dict))
            if usd > 0 and inr > 0:
                return inr / usd
        except Exception:
            logger.debug("crypto fx from wallet failed, using fallback", exc_info=True)
    try:
        return float(os.getenv("CRYPTO_USDINR", "88") or 88)
    except ValueError:
        return 88.0


def _live_mark(sym: str, client: DeltaClient) -> float | None:
    """Current mark price, for the trailing stop/target's per-scan live check
    (a strategy's own signal price is the last closed candle — see
    crypto/strategies/cpr_trend.py). None on any fetch failure; callers fall
    back to the candle close."""
    try:
        return float(market_data.ticker(sym, client=client).get("mark_price") or 0) or None
    except Exception:
        return None


def _open_counts(state: dict[str, Any]) -> dict[str, int]:
    """Open positions per strategy — each strategy trades its own independent book."""
    out: dict[str, int] = defaultdict(int)
    for k, v in state.items():
        if ":" in k and isinstance(v, dict) and v.get("position"):
            out[k.split(":", 1)[0]] += 1
    return out


def _is_coin_slot(key: str) -> bool:
    """A "strategy:COIN" perp slot. The strangle's slots are "strategy:BTCUSD:<day>"
    (several overlap), managed by crypto/btc_strangle.py -- reading their tail as a
    coin name made the removed-coin prune try to close them as perp positions."""
    return ":" in key and not key.startswith("btc_us_skip_strangle:")


def _open_counts_by_coin(state: dict[str, Any]) -> dict[str, int]:
    """Open positions per COIN, across every strategy -- the other axis from
    _open_counts. Nothing previously stopped several strategies all picking
    the same coin, so one move against it hit all of them at once (BTC/BNB/
    ADA, 2026-09-28); max_open_per_coin caps this."""
    out: dict[str, int] = defaultdict(int)
    for k, v in state.items():
        if _is_coin_slot(k) and isinstance(v, dict) and v.get("position"):
            out[k.split(":", 1)[1]] += 1
    return out


def _hold_exceeded(pos: dict[str, Any], now_utc: datetime, max_days: int) -> bool:
    """True once a position has been open across more than ``max_days`` UTC-day
    boundaries. Crypto has no session — Richard: opened today may close tomorrow,
    no more."""
    opened = pos.get("opened_at")
    if not opened:
        return False
    try:
        od = datetime.fromisoformat(str(opened)).date()
    except ValueError:
        return False
    return (now_utc.date() - od).days > max_days


def scan_crypto_paper(client: DeltaClient | None = None) -> list[dict[str, Any]]:
    s = crypto_settings()
    if not _enabled_strategies(s):
        return []
    own = client is None
    client = client or DeltaClient(s)
    try:
        with _STATE_LOCK:  # serialize against a concurrent manual close (see lock docstring)
            events = _scan(s, client)
            _record_events(events)
            return events
    except Exception as exc:  # the "never raises" contract — the loop must survive
        logger.warning("crypto scan aborted", exc_info=True)
        err_event = [{"event": "error", "where": "scan", "error": str(exc)}]
        _record_events(err_event)
        return err_event
    finally:
        if own and client is not None:  # close the pooled httpx.Client we opened
            client.close()


def _scan(s, client: DeltaClient | None) -> list[dict[str, Any]]:
    client = client or DeltaClient(s)
    try:
        contracts = products.all_contracts(client)
    except Exception as exc:
        return [{"event": "error", "where": "products", "error": str(exc)}]

    # measure the real top-of-book spread while we are here (Phase 3 cost path)
    for sym in s.symbols:
        book = tick = None
        try:
            book = market_data.depth(sym, client=client)
            charges.sample_spread(sym, book)
        except Exception:
            pass
        try:
            tick = market_data.ticker(sym, client=client)
            charges.sample_funding_rate(sym, tick.get("funding_rate"))
        except Exception:
            pass
        _record_micro(sym, book, tick)

    st = journal.load_state()
    fx = _fx_rate(client, s)
    now_utc = datetime.now(timezone.utc)
    in_ny = in_ny_window(s.ny_start, s.ny_end)
    ny_date = ny_session_date(s.ny_start, s.ny_end)
    # new entries fire only inside the lane window (default 17:00-05:30 IST);
    # the daytime belongs to the Indian lanes. Exits / hold-cap run regardless.
    # A subscriber's pause (D-03) reuses the same "window closed" path below: nothing new
    # opens, but exits, the max-hold close and stops keep running.
    paused = tenant.paused()
    entries_open = in_crypto_session(s.session_start, s.session_end, now_utc) and not paused
    events: list[dict[str, Any]] = []

    live = s.live_orders_enabled
    # armed != every pair live: only (strategy, coin) pairs that cleared the
    # readiness bar get real orders; the rest keep paper-trading alongside.
    live_pairs: set[tuple[str, str]] = set()
    if live:
        from index_ai.strategy_performance import crypto_live_pairs

        try:
            live_pairs = crypto_live_pairs()
        except Exception:
            logger.exception("crypto live-pair read failed -- every entry stays paper this scan")
    live_wallet = _live_wallet_usd(client) if live else 0.0
    if live:
        today = now_utc.date().isoformat()
        if st.get("_live_reconciled") != today:
            issues = executor.reconcile(client)
            # An unreadable run is not a clean reconcile — retry next scan
            # instead of marking today done (ORD-02); reconcile() itself
            # alerts once when local live positions exist to confirm.
            if not any(i.startswith(executor.RECONCILE_UNREADABLE) for i in issues):
                st["_live_reconciled"] = today
                journal.save_state(st)

    strategies = _enabled_strategies(s)
    _prune_removed_strategies(st, strategies, client, fx, now_utc, events)
    _prune_removed_coins(st, s, client, fx, now_utc, events)
    open_by_strat = _open_counts(st)  # after prune — pruned positions must not count
    open_by_coin = _open_counts_by_coin(st)

    for strat in strategies:
        for sym in _symbols_for(strat, s):
            contract = contracts.get(sym)
            if not contract or not contract.usable:
                events.append(
                    {
                        "event": "skip",
                        "strategy": strat,
                        "asset": sym,
                        "reason": "no usable contract",
                    }
                )
                continue
            key = f"{strat}:{sym}"
            slot = dict(st.get(key) or {})
            prev_strategy_state = slot.get("strategy")
            # A previous scan's entry whose outcome Delta couldn't answer
            # either (D-07) — re-check before anything else touches this
            # slot. A disarm must not strand an unresolved real order, so
            # this runs even if `live` is false for the rest of this scan.
            if slot.get("unclear_entry") and client is not None and client.has_credentials:
                if _resolve_unclear_entry(
                    client, slot, strat, sym, contract, s, fx, now_utc, events
                ):
                    st[key] = slot
                    continue
            # outside the lane window with nothing open to manage → don't even
            # run the strategy: stepping it would churn its internal state
            # (armed levels, trade counters, traded-pivot lists) for an entry
            # we'd only suppress, and it wouldn't re-arm when the window opens.
            # A position opened earlier is still stepped so its exits fire.
            if not entries_open and not slot.get("position"):
                events.append(
                    {
                        "strategy": strat,
                        "asset": sym,
                        "event": "wait",
                        "reason": "paused by you"
                        if paused
                        else f"outside crypto session {s.session_start}-{s.session_end} IST",
                    }
                )
                continue
            try:
                # only fetch a live mark when there's a position to protect — an
                # idle strategy/symbol has nothing for it to react to, and this
                # is an extra API call per (strategy, symbol) every scan.
                live_px = _live_mark(sym, client) if slot.get("position") else None
                if strat == "ny_n_break":
                    c5 = _closed(market_data.candles(sym, "5m", days=2, client=client))
                    c15 = _closed(market_data.candles(sym, "15m", days=4, client=client))
                    # all-round: always "in session" (setup traded 24/7, NY hours
                    # unchanged), and the trade cap resets per UTC day.
                    nb_session = True if s.nbreak_allround else in_ny
                    nb_date = crypto_day(now_utc) if s.nbreak_allround else ny_date
                    new_state, ev = nb.step(
                        sym,
                        c5,
                        c15,
                        state=slot.get("strategy"),
                        cfg=_nb_cfg(s),
                        in_session=nb_session,
                        session_date=nb_date,
                        live_price=live_px,
                    )
                    day, frame = nb_date, c5
                elif strat == "ichimoku":
                    days = _ICHI_DAYS.get(s.ichimoku_tf, 15)
                    ch = _closed(market_data.candles(sym, s.ichimoku_tf, days=days, client=client))
                    new_state, ev = ichi.step(
                        sym, ch, state=slot.get("strategy"), cfg=_ichi_cfg(s), live_price=live_px
                    )
                    day, frame = crypto_day(now_utc), ch
                elif strat == "cpr_trend":
                    c5 = _closed(market_data.candles(sym, "5m", days=2, client=client))
                    c15 = _closed(market_data.candles(sym, "15m", days=4, client=client))
                    new_state, ev = cpr_trend.step(
                        sym,
                        c5,
                        c15,
                        state=slot.get("strategy"),
                        cfg=_cpr_trend_cfg(s),
                        live_price=live_px,
                    )
                    day, frame = crypto_day(now_utc), c5
                else:
                    mod, tf, days_n, cfg = _SIMPLE[strat](s)
                    fr = (
                        _closed_4h(sym, days_n, client)
                        if tf == "4h"
                        else _closed(market_data.candles(sym, tf, days=days_n, client=client))
                    )
                    # ak_roxx_pro's own exit is its channel band, not the shared
                    # P&L trail (see its cfg.trail docstring) — its step()
                    # doesn't take live_price.
                    kwargs = {} if strat == "ak_roxx_pro" else {"live_price": live_px}
                    new_state, ev = mod.step(sym, fr, state=slot.get("strategy"), cfg=cfg, **kwargs)
                    day, frame = crypto_day(now_utc), fr

                slot["strategy"] = new_state
                action = ev.get("event")
                entered_signal = action == "enter"

                # crypto has no session — force-close a position held across more
                # than max_hold_days UTC-day boundaries, whatever the strategy
                # says. `action != "exit"` (not `not in (enter, exit)`) so a
                # strategy whose internal view desynced and keeps emitting
                # `enter` on a lane position we already hold still gets closed.
                if (
                    action != "exit"
                    and slot.get("position")
                    and _hold_exceeded(
                        slot["position"], now_utc, _MAX_HOLD_DAYS.get(strat, s.max_hold_days)
                    )
                ):
                    action = "exit"
                    ev = {
                        "strategy": strat,
                        "asset": sym,
                        "event": "exit",
                        "side": slot["position"]["side"],
                        "price": float(frame["close"].iloc[-1]),
                        "reason": f"{s.max_hold_days}-day max hold",
                        "ts": str(frame["datetime"].iloc[-1]),
                    }
                    if isinstance(slot.get("strategy"), dict):
                        slot["strategy"]["position"] = None

                # a live position the strategy isn't closing this scan may have
                # been closed on the exchange (bracket stop / manual / liq)
                if (
                    live
                    and action != "exit"
                    and (slot.get("position") or {}).get("mode") == "live"
                    and _reap_exchange_close(client, slot, strat, sym, fx, ev, now_utc)
                ):
                    slot["strategy"]["position"] = None
                    st[key] = slot
                    journal.save_state(st)
                    open_by_strat[strat] = max(0, open_by_strat.get(strat, 0) - 1)
                    open_by_coin[sym] = max(0, open_by_coin.get(sym, 0) - 1)
                    events.append(
                        {
                            "strategy": strat,
                            "asset": sym,
                            "event": "reaped",
                            "reason": "closed on exchange",
                        }
                    )
                    continue

                if action == "enter" and _signal_is_stale(
                    ev, frame["datetime"].iloc[-1] if len(frame) else None
                ):
                    ev.update(
                        event="wait",
                        reason=f"stale signal from {ev.get('ts')}: not entered (older than {MAX_SIGNAL_AGE_H:g}h)",
                    )
                    action = "wait"

                # window closed while we still hold a position: manage it (exits
                # above already ran) but take no new entry the strategy emits.
                if action == "enter" and not entries_open:
                    events.append(
                        {
                            "strategy": strat,
                            "asset": sym,
                            "event": "wait",
                            "reason": "paused by you" if paused else "outside crypto session",
                        }
                    )
                    action = "wait"

                if action == "enter":
                    _apply_entry(
                        ev,
                        new_state,
                        slot,
                        s,
                        contract,
                        strat,
                        sym,
                        day,
                        now_utc,
                        open_by_strat.get(strat, 0),
                        sum(open_by_strat.values()),
                        open_by_coin.get(sym, 0),
                        frame,
                        client=client,
                        live=live and (strat, sym) in live_pairs and strat not in PAPER_ONLY,
                        live_wallet=live_wallet,
                    )
                    if slot.get("position"):
                        open_by_strat[strat] = open_by_strat.get(strat, 0) + 1
                        open_by_coin[sym] = open_by_coin.get(sym, 0) + 1
                elif action == "exit":
                    pos = slot.get("position") or {}
                    if pos.get("mode") == "live" and not _live_close(client, contract, pos, ev):
                        # live exit order failed — we are STILL exposed. Do not
                        # journal a close, do not clear state; retry next scan.
                        events.append(ev)
                        continue
                    row = _build_exit_row(ev, slot, strat, sym, fx)
                    if row is not None:
                        slot["position"] = None
                        st[key] = slot
                        journal.save_state(st)  # persist the close BEFORE journalling it
                        if not _already_journalled(row["exit_id"]):
                            journal.journal(row)
                            notify.crypto_closed(row)
                        open_by_strat[strat] = max(0, open_by_strat.get(strat, 0) - 1)
                        open_by_coin[sym] = max(0, open_by_coin.get(sym, 0) - 1)
                        ev.update(pnl_usd=row["pnl_usd"], pnl_inr=row["pnl_inr"])
            except Exception as exc:
                events.append(
                    {"event": "error", "strategy": strat, "asset": sym, "error": str(exc)}
                )
                continue

            # a signal that fired "enter" but never became a real lane position
            # (rejected by max_concurrent/sizing/ML gate, or the window closed)
            # must not keep the strategy's per-tick state change either — it
            # already burned trades_today / consumed a swing level for nothing;
            # undo it so the same setup can be retried once capacity frees up.
            if entered_signal and not slot.get("position"):
                slot["strategy"] = prev_strategy_state

            st[key] = slot
            if action == "enter" and (slot.get("position") or slot.get("unclear_entry")):
                # a fresh position (or an unresolved order that must not be
                # resent) must survive a crash before the batched end-of-loop
                # save; a plain indicator-state tick can wait for it.
                try:
                    journal.save_state(st)
                except OSError:
                    logger.warning("crypto_state.json write failed", exc_info=True)
            events.append(ev)

    try:
        journal.save_state(st)
    except OSError:
        pass
    return events


MAX_SIGNAL_AGE_H = 72.0  # nothing a strategy proposes to ENTER can be older than this (a 1d candle is the slowest)


def _signal_is_stale(ev: dict[str, Any], newest_candle: Any) -> bool:
    """True when an entry event's signal time is more than MAX_SIGNAL_AGE_H older than the newest candle the strategy was
    given. A backstop behind the strategies' own catch-up rule: a replayed signal from days ago must never become a fresh
    paper (or live) position. Measured against the data, not the wall clock, so replays of old data still work. An
    unreadable or missing time is not treated as stale."""
    raw = ev.get("ts")
    if not raw or newest_candle is None:
        return False
    try:
        sig, ref = pd.Timestamp(raw), pd.Timestamp(newest_candle)
        sig = sig.tz_localize("UTC") if sig.tzinfo is None else sig.tz_convert("UTC")
        ref = ref.tz_localize("UTC") if ref.tzinfo is None else ref.tz_convert("UTC")
    except (ValueError, TypeError):
        return False
    return (ref - sig).total_seconds() > MAX_SIGNAL_AGE_H * 3600.0


def _already_journalled(exit_id: str) -> bool:
    return any(r.get("exit_id") == exit_id for r in journal.recent(200))


# Latest order-book / funding / open-interest reading per symbol, refreshed by
# the sampling loop at the top of every scan from the book and ticker it was
# already fetching — so attaching it to an entry costs no network call and
# adds no latency to a live order. Only touched inside ``_scan`` (which holds
# ``_STATE_LOCK``). ``micro_t`` (unix seconds) lets analysis see how old a
# reading was at entry; a symbol whose fetch failed has its reading dropped
# rather than letting a stale one ride along.
_micro: dict[str, dict[str, float]] = {}


def _record_micro(sym: str, book, tick) -> None:
    # optional telemetry sitting in the scan loop: nothing here may ever stop a scan
    try:
        from crypto.ml.features import microstructure_snapshot

        snap = microstructure_snapshot(book, tick)
        if snap:
            _micro[sym] = {**snap, "micro_t": int(datetime.now(timezone.utc).timestamp())}
        else:
            _micro.pop(sym, None)
    except Exception:
        logger.debug("crypto micro capture failed for %s", sym, exc_info=True)


def _entry_features(strat: str, sym: str, frame, side: str) -> dict[str, Any]:
    """Entry snapshot for the crypto model — defined in crypto.ml.features so
    capture and training share one definition. Also carries the order-book /
    funding / open-interest reading for later analysis; the trained vector
    ignores those keys (see ``crypto.ml.features.MICRO_KEYS``)."""
    from crypto.ml.features import entry_snapshot

    snap = entry_snapshot(strat, sym, frame, side)
    snap.update(_micro.get(sym, {}))
    return snap


_ip_warned: dict[str, float] = {}


def _live_wallet_usd(client: DeltaClient) -> float:
    try:
        bal = client.wallet() or []
        return sum(float(w.get("balance") or 0) for w in bal if isinstance(w, dict))
    except Exception as exc:
        if getattr(exc, "code", None) == "ip_not_whitelisted_for_api_key":
            # an ISP address change -- say so once an hour, with the address to add on
            # Delta, instead of a traceback every scan
            ip = (getattr(exc, "context", None) or {}).get("client_ip", "unknown")
            now = time.monotonic()
            if now - _ip_warned.get("t", -3600.0) >= 3600.0:
                _ip_warned["t"] = now
                logger.warning(
                    "crypto live wallet read refused: Delta does not know this IP (%s) -- "
                    "add it to the API key's whitelist on Delta",
                    ip,
                )
        else:
            logger.warning("crypto live wallet read failed", exc_info=True)
        return 0.0


def _live_close(client, contract, pos: dict, ev: dict) -> bool:
    """Close a live position with a reduce-only order. Returns True when the
    position is (or already was) flat on Delta and the lane may journal the
    close; False only when Delta still shows it OPEN and the order failed — then
    the caller keeps the position and retries next scan."""
    sym = pos.get("asset", "")
    try:
        resp = executor.place_exit(
            client,
            contract,
            pos["side"],
            int(pos["size"]),
            client_order_id=f"x-{pos.get('strategy')}-{sym}-{ev.get('ts')}",
        )
        fp = executor.fill_price(client, resp.get("order_id"))
        if fp:
            ev["price"] = fp  # journal the real exit, not the signal candle close
        ev["live_order_id"] = resp.get("order_id")
        return True
    except Exception as exc:
        # The order failed. Maybe the position is already flat (exchange bracket
        # stop, manual close, liquidation) — in that case it IS closed, just
        # journal it. Only a genuinely-still-open position is a stuck exposure.
        state = executor.position_state(client, sym)
        if state == "flat":
            logger.warning(
                "crypto live exit rejected but %s is FLAT on Delta — closing locally", sym
            )
            ev["exit_price_source"] = "estimate"
            return True
        logger.error("LIVE EXIT FAILED for %s %s (Delta: %s): %s", sym, pos.get("side"), state, exc)
        notify.crypto_alert(
            f"\U0001f534 <b>CRYPTO LIVE EXIT FAILED</b> — {sym} still open ({state})\n{exc}",
            key=f"c-exitfail:{sym}:{pos.get('strategy')}",
        )
        return False


def _reap_exchange_close(
    client, slot: dict, strat: str, sym: str, fx: float, ev: dict, now_utc: datetime
) -> bool:
    """A live position the strategy is NOT exiting this scan — has it been closed
    on the exchange (bracket stop / manual / liquidation)? If Delta shows flat,
    journal the close at the last mark and clear state. Returns True if reaped.

    Delta unreachable ("unknown", Research Pitfall 3) is never read as flat: the
    position is kept, `pos["unknown_since"]` tracks when it first went unclear,
    and a plain-language alert fires once after UNCLEAR_ALERT_SECONDS (D-08),
    de-duped hourly by notify's own key window. "open" clears the marker."""
    pos = slot.get("position") or {}
    if pos.get("mode") != "live":
        return False
    state = executor.position_state(client, sym)
    if state == "unknown":
        since_raw = pos.get("unknown_since")
        if not since_raw:
            pos["unknown_since"] = now_utc.isoformat()
        else:
            try:
                since = datetime.fromisoformat(since_raw)
            except ValueError:
                since = now_utc
            if (now_utc - since).total_seconds() >= UNCLEAR_ALERT_SECONDS:
                notify.crypto_alert(
                    f"⚠️ <b>CRYPTO POSITION UNCONFIRMED</b> — cannot confirm the {sym} "
                    "position on Delta for over 3 minutes, still retrying, check Delta",
                    key=f"c-unknown:{sym}:{pos.get('strategy')}",
                )
        return False
    if state == "open":
        pos.pop("unknown_since", None)
        return False
    # state == "flat" — closed on the exchange (bracket stop / manual / liq)
    try:
        mark = float(market_data.ticker(sym, client=client).get("mark_price") or 0) or None
    except Exception:
        mark = None
    close_ev = {
        "price": mark or pos.get("stop_price") or pos.get("entry_price"),
        "reason": "closed on exchange",
        "ts": ev.get("ts"),
        "exit_price_source": "estimate" if not mark else "mark",
    }
    row = _build_exit_row(close_ev, slot, strat, sym, fx)
    if row is not None:
        row["exit_price_source"] = close_ev["exit_price_source"]
        slot["position"] = None
        if not _already_journalled(row["exit_id"]):
            journal.journal(row)
            notify.crypto_closed(row)
        logger.info(
            "crypto: %s %s closed on the exchange (bracket/manual), journalled at ~%s",
            sym,
            str(pos.get("side")).upper(),
            close_ev["price"],
        )
    return True


def _live_position_dict(
    *,
    strat,
    sym,
    side,
    day,
    mode,
    entry_price,
    entry_price_source,
    entry_time,
    size,
    contract_value,
    leverage,
    margin_total_usd,
    stop_price,
    opened_at,
    order_id,
    entry_reason,
    features,
):
    """The one shape a live/paper position dict is built in — used both by a
    fresh entry (_apply_entry) and by adopting a position Delta confirms
    filled after its own reply was lost (_resolve_unclear_entry)."""
    return {
        "strategy": strat,
        "asset": sym,
        "side": side,
        "day": day,
        "mode": mode,
        "entry_price": entry_price,
        "entry_price_source": entry_price_source,
        "entry_time": entry_time,
        "size": size,
        "contract_value": contract_value,
        "leverage": leverage,
        "margin_total_usd": margin_total_usd,
        "notional_usd": round(size * contract_value * entry_price, 2),
        "stop_price": stop_price,
        "opened_at": opened_at,
        "order_id": order_id,
        "entry_reason": entry_reason,
        "features": features,
    }


def _resolve_unclear_entry(
    client: DeltaClient,
    slot: dict[str, Any],
    strat: str,
    sym: str,
    contract,
    s,
    fx: float,
    now_utc: datetime,
    events: list[dict[str, Any]],
) -> bool:
    """Re-checks a previous scan's unresolved (Delta-unreachable) live entry
    before this slot does anything else this scan. Returns True when the
    slot must be skipped entirely this scan (still unresolved — the strategy
    is not stepped, no new entry can happen); False once resolved (adopted
    or cleared) — the caller lets the normal per-slot flow continue."""
    marker = slot["unclear_entry"]
    settle = executor.settle_entry(
        client,
        client_order_id=marker["client_order_id"],
        product_id=marker.get("product_id", contract.product_id),
    )
    if settle["verdict"] == "UNKNOWN":
        since_raw = marker.get("since")
        try:
            since = datetime.fromisoformat(since_raw) if since_raw else now_utc
        except ValueError:
            since = now_utc
        if (now_utc - since).total_seconds() >= UNCLEAR_ALERT_SECONDS:
            notify.crypto_alert(
                f"⚠️ <b>CRYPTO ORDER STILL UNCONFIRMED</b> — the {sym} order still cannot "
                "be confirmed after 3 minutes, still retrying, check Delta",
                key=f"c-unclear-stuck:{sym}:{strat}",
            )
        events.append(
            {
                "strategy": strat,
                "asset": sym,
                "event": "wait",
                "reason": "an unconfirmed order on Delta is being re-checked",
            }
        )
        return True
    if settle["verdict"] == "NOT_PLACED":
        del slot["unclear_entry"]
        logger.info("crypto unclear entry for %s %s cleared — never existed on Delta", strat, sym)
        return False

    # FILLED — adopt it as a real live position. Note: its exits rely on the
    # hold cap, the exchange bracket stop (reaped once Delta shows flat) and
    # a manual Close — the strategy's own state never saw this entry, so its
    # signal-based exit logic has no idea a position exists to close.
    fp, fq = None, 0.0
    try:
        fp, fq = executor.fill_report(client, settle["order_id"])
    except Exception:
        logger.warning("crypto fill lookup failed while adopting %s %s", strat, sym, exc_info=True)
    entry_price = fp if fp else float(marker["signal_price"])
    entry_price_source = "fill" if fp else "signal"
    size = int(fq) if fq and fq >= 1 else max(1, int(marker["size"]))
    pos = _live_position_dict(
        strat=strat,
        sym=sym,
        side=marker["side"],
        day=marker["day"],
        mode="live",
        entry_price=entry_price,
        entry_price_source=entry_price_source,
        entry_time=marker["entry_time"],
        size=size,
        contract_value=contract.contract_value,
        leverage=marker["leverage"],
        margin_total_usd=marker["margin_total_usd"],
        stop_price=marker["stop_price"],
        opened_at=now_utc.isoformat(),
        order_id=settle["order_id"],
        entry_reason=marker["entry_reason"],
        features={},
    )
    slot["position"] = pos
    del slot["unclear_entry"]
    notify.crypto_opened(pos)
    notify.crypto_alert(
        f"✅ <b>CRYPTO LIVE ENTRY CONFIRMED</b> — {sym} {marker['side'].upper()}\n"
        "The order did fill on Delta and is now tracked normally.",
        key=f"c-adopted:{sym}:{strat}",
    )
    return False


def _apply_entry(
    ev,
    new_state,
    slot,
    s,
    contract,
    strat,
    sym,
    day,
    now_utc,
    strat_open,
    total_open,
    coin_open,
    frame=None,
    *,
    client=None,
    live=False,
    live_wallet=0.0,
):
    if slot.get("position"):  # defensive — the engine already guards, but never double-open
        ev.update(event="hold", reason="position already open")
        return
    if strat_open >= s.max_concurrent:
        new_state["position"] = None
        ev.update(event="wait", reason=f"{strat}: max {s.max_concurrent} open (per strategy)")
        return
    if s.max_open_total and total_open >= s.max_open_total:
        new_state["position"] = None
        ev.update(
            event="wait", reason=f"portfolio cap: {s.max_open_total} open across all strategies"
        )
        return
    if s.max_open_per_coin and coin_open >= s.max_open_per_coin:
        new_state["position"] = None
        ev.update(
            event="wait",
            reason=f"{sym}: max {s.max_open_per_coin} open on this coin across all strategies",
        )
        return
    entry_px = float(ev["price"])
    side = ev["side"]
    wallet = live_wallet if live else s.paper_bankroll_usd
    lots = lots_from_margin_budget(
        contract, entry_px, margin_usd=s.margin_per_position_usd, leverage=s.leverage
    )
    sr = size_position(
        contract,
        entry_px,
        lots=lots,
        deploy_usd=s.deploy_usd,
        leverage=s.leverage,
        wallet_usd=wallet,
    )
    if not sr.ok:
        new_state["position"] = None
        reason = f"sizing: {sr.reason}"
        ev.update(event="wait", reason=reason)
        if live:
            _log_blocked_live(strat, sym, side, reason)
        return

    snapshot = _entry_features(strat, sym, frame, side) if frame is not None else {}
    try:  # trade brain (shadow): its take/skip read rides along on the journal row, blocks nothing
        from index_ai import trade_brain

        brain = trade_brain.assess_crypto(strat, sym, side)
        if brain:
            snapshot["brain"] = brain
            if trade_brain.enforce("crypto") and not brain["take"]:
                new_state["position"] = None
                ev.update(event="wait", reason="brain: " + "; ".join(brain["reasons"])[:200])
                return
    except Exception:
        logger.warning("trade brain failed", exc_info=True)
    g = ml_gate.check({"features": snapshot, "asset": sym})
    if not g["allowed"]:
        new_state["position"] = None
        reason = f"ML gate: {g['reason']}"
        ev.update(event="wait", reason=reason)
        if live:
            _log_blocked_live(strat, sym, side, reason)
        return

    order_id = None
    entry_src = "signal"
    fill_size = sr.size
    if live:
        ok, why = executor.live_gate(s)
        if not ok:
            new_state["position"] = None
            ev.update(event="wait", reason=why)
            _log_blocked_live(strat, sym, side, why)
            return
        coid = f"{strat}-{sym}-{ev.get('ts')}"
        resp = None
        settled_filled: float | None = None
        try:
            resp = executor.place_entry(
                client,
                contract,
                side,
                sr.size,
                leverage=sr.leverage,
                sl_price=bracket_stop_price(entry_px, side, _trail_cfg_for(strat, s)),
                client_order_id=coid,
            )
        except Exception as exc:
            # The POST reply may be lost rather than a definite answer (D-06) —
            # ask Delta's own order list before ever deciding "we are flat".
            # NEVER re-sends POST /v2/orders (D-07).
            reject_reason = str(exc)
            if executor.outcome_unknown(exc):
                settle = executor.settle_entry(
                    client, client_order_id=coid, product_id=contract.product_id
                )
                if settle["verdict"] == "FILLED":
                    resp = {"order_id": settle["order_id"]}
                    settled_filled = settle["filled"]
                    notify.crypto_alert(
                        f"⚠️ <b>CRYPTO LIVE ENTRY</b> — {sym} {side.upper()}\n"
                        "Delta did not answer the order request, but its order list "
                        f"shows the {sym} {side.upper()} order filled, so the position "
                        "is now tracked normally.",
                        key=f"c-lost:{sym}:{strat}",
                    )
                elif settle["verdict"] == "UNKNOWN":
                    # Delta itself could not be reached either (D-07). Hold the
                    # slot — record nothing, never resend — and re-check every
                    # scan via _resolve_unclear_entry until Delta answers.
                    new_state["position"] = None
                    slot["unclear_entry"] = {
                        "since": now_utc.isoformat(),
                        "client_order_id": coid,
                        "product_id": contract.product_id,
                        "side": side,
                        "size": sr.size,
                        "leverage": sr.leverage,
                        "margin_total_usd": sr.margin_total_usd,
                        "stop_price": bracket_stop_price(entry_px, side, _trail_cfg_for(strat, s)),
                        "signal_price": entry_px,
                        "entry_time": ev.get("ts"),
                        "day": day,
                        "entry_reason": ev.get("reason"),
                    }
                    ev.update(
                        event="live_unconfirmed",
                        reason="Delta unreachable — outcome unknown, re-checking every scan",
                    )
                    notify.crypto_alert(
                        f"⚠️ <b>CRYPTO LIVE ENTRY</b> — {sym} {side.upper()}\n"
                        "Delta did not answer when placing this order, so it is treated "
                        "as NOT placed and no second order will be sent; the system "
                        "re-checks Delta every scan.",
                        key=f"c-unclear:{sym}:{strat}",
                    )
                    return
                # NOT_PLACED falls straight into the rejected path below with
                # the original exception text — nothing filled, nothing to undo.
            if resp is None:
                new_state["position"] = None  # order failed → we are flat, record nothing
                logger.error("crypto live entry FAILED for %s %s: %s", sym, side.upper(), exc)
                ev.update(event="live_rejected", reason=reject_reason)
                _log_blocked_live(strat, sym, side, f"order rejected: {reject_reason}")
                notify.crypto_alert(
                    f"\U0001f534 <b>CRYPTO LIVE ENTRY FAILED</b> — {sym} {side.upper()}\n{reject_reason}",
                    key=f"c-entryfail:{sym}:{strat}",
                )
                return
        # THE ORDER IS LIVE (placed now, or confirmed filled via settlement).
        # The position MUST be recorded from here — the fill lookup is a soft
        # refinement, never a reason to drop the position.
        order_id = resp.get("order_id")
        try:
            fp, fq = executor.fill_report(client, order_id)
            if fp:
                entry_px, entry_src = fp, "fill"
            if fq and fq >= 1:
                fill_size = int(fq)
            elif settled_filled is not None:
                fill_size = max(1, int(settled_filled))
        except Exception:
            logger.warning("crypto fill lookup failed — using signal price", exc_info=True)
            if settled_filled is not None:
                fill_size = max(1, int(settled_filled))

    pos = _live_position_dict(
        strat=strat,
        sym=sym,
        side=side,
        day=day,
        mode="live" if live else "paper",
        entry_price=entry_px,
        entry_price_source=entry_src,
        entry_time=ev.get("ts"),
        size=fill_size,
        contract_value=contract.contract_value,
        leverage=sr.leverage,
        margin_total_usd=sr.margin_total_usd,
        stop_price=bracket_stop_price(entry_px, side, _trail_cfg_for(strat, s)),
        opened_at=now_utc.isoformat(),
        order_id=order_id,
        entry_reason=ev.get("reason"),
        features=snapshot,
    )
    pos["limit_entry"] = bool(ev.get("limit_entry"))  # a resting limit fill: maker fee, no slippage
    slot["position"] = pos
    ev.update(
        size=fill_size,
        margin_usd=pos["margin_total_usd"],
        notional_usd=pos["notional_usd"],
        mode=pos["mode"],
    )
    notify.crypto_opened(pos)


def _known_strategies() -> set[str]:
    """Every strategy the current code can run — anything else in the state file
    is a leftover from a removed strategy (e.g. candle_renko). btc_daily_straddle
    is managed by crypto/btc_straddle.py, not this module's per-(strategy, coin)
    loop, but its state-file slots live in the same st dict this prunes — omitting
    it here crashes _build_exit_row (no "side" key on a 2-leg straddle position)."""
    return {
        "ny_n_break",
        "ichimoku",
        "cpr_trend",
        "btc_daily_straddle",
        "btc_us_skip_strangle",  # same 2-leg shape, managed by crypto/btc_strangle.py
    } | set(_SIMPLE)


def _close_slot_at_mark(st, key, client, fx, now_utc, events, reason) -> None:
    """Journal a slot's PAPER position closed at the current mark and drop the
    slot. Used when its strategy or its coin was removed from the code."""
    strat, sym = key.split(":", 1)
    slot = st.get(key) or {}
    pos = slot.get("position")
    if pos:
        try:
            mark = float(market_data.ticker(sym, client=client).get("mark_price") or 0)
        except Exception:
            mark = 0.0
        mark = mark or float(pos.get("entry_price") or 0)
        row = _build_exit_row(
            {"price": mark, "reason": reason, "ts": now_utc.isoformat()}, slot, strat, sym, fx
        )
        if row and not _already_journalled(row["exit_id"]):
            journal.journal(row)
            notify.crypto_closed(row)
            events.append({"strategy": strat, "asset": sym, "event": "exit", "reason": reason})
    st.pop(key, None)


def _prune_removed_strategies(st, enabled, client, fx, now_utc, events) -> None:
    """Drop state slots for strategies that no longer exist in the code. If such
    a slot still holds a paper position, journal it closed at the current mark
    (reason: 'strategy removed') so it doesn't linger in the dashboard forever."""
    known = _known_strategies()
    changed = False
    for key in [k for k in list(st) if ":" in k and k.split(":", 1)[0] not in enabled]:
        if key.split(":", 1)[0] in known:
            continue  # merely disabled, not removed — leave it
        _close_slot_at_mark(st, key, client, fx, now_utc, events, "strategy removed")
        changed = True
    if changed:
        journal.save_state(st)


def _prune_removed_coins(st, s, client, fx, now_utc, events) -> None:
    """A coin no longer in the active set for ITS OWN strategy -- taken off
    CRYPTO_ALLOWLIST entirely (gold, 2026-09-25), unticked from CRYPTO_SYMBOLS
    in the dashboard's day-to-day coin list (2026-09-28), or narrowed for one
    strategy only via `_STRATEGY_SYMBOLS` (ny_n_break dropped to BTC/ETH,
    2026-09-29) -- drops out of `_symbols_for(strat, s)` and is never scanned
    again, so its open PAPER positions would sit open forever with no more
    stop/trail checks: close them at the mark ('coin removed'). Checking each
    key against `_symbols_for` for ITS OWN strategy (not a flat `s.symbols`)
    covers all three cases in one place -- a per-strategy narrowing is just as
    capable of orphaning a position as a global one. A LIVE position is never
    closed silently -- it stays for a manual close and is logged every scan."""
    changed = False
    stale = [
        k
        for k in list(st)
        if _is_coin_slot(k) and k.split(":", 1)[1] not in _symbols_for(k.split(":", 1)[0], s)
    ]
    for key in stale:
        pos = (st.get(key) or {}).get("position") or {}
        if pos.get("mode") == "live":
            logger.warning("crypto: live position on removed coin %s -- close it manually", key)
            continue
        _close_slot_at_mark(st, key, client, fx, now_utc, events, "coin removed")
        changed = True
    if changed:
        journal.save_state(st)


def _build_exit_row(ev, slot, strat, sym, fx) -> dict[str, Any] | None:
    """The closed-trade row. Does NOT persist — the caller saves state (position
    cleared) before appending this, so a crash between the two loses a record
    rather than double-counting P&L."""
    pos = slot.get("position")
    if not pos:
        return None
    exit_px = float(ev["price"])
    direction = 1 if pos["side"] == "long" else -1
    coins = float(pos["size"]) * float(pos["contract_value"])
    gross = (exit_px - float(pos["entry_price"])) * direction * coins
    cost = round_trip_cost_usd(
        float(pos["notional_usd"]),
        sym,
        exit_px,
        float(pos["size"]),
        float(pos["contract_value"]),
        maker_entry=bool(pos.get("limit_entry")),
        maker_exit=bool(ev.get("maker_exit")),
    )
    exit_time = ev.get("ts") or datetime.now(timezone.utc).isoformat()
    funding = charges.funding_cost_usd(
        symbol=sym,
        side=pos["side"],
        notional_usd=float(pos["notional_usd"]),
        entry_time=pos.get("entry_time"),
        exit_time=exit_time,
    )
    pnl_usd = gross - cost - funding
    return {
        "venue": "delta",
        "day": pos["day"],
        "strategy": strat,
        "asset": sym,
        "mode": pos.get("mode", "paper"),
        "exit_id": f"{strat}:{sym}:{pos.get('entry_time')}:{pos.get('opened_at')}",
        "opened_at": pos.get("opened_at"),
        "order_id": pos.get("order_id"),
        "exit_order_id": ev.get("live_order_id"),
        "side": pos["side"],
        "size": pos["size"],
        "leverage": pos["leverage"],
        "entry_price": pos["entry_price"],
        "entry_time": pos["entry_time"],
        "exit_price": exit_px,
        "exit_time": exit_time,
        "closed_at": datetime.now(timezone.utc).isoformat(),
        "margin_usd": pos["margin_total_usd"],
        "notional_usd": pos["notional_usd"],
        "gross_usd": round(gross, 4),
        "fees_usd": round(cost, 4),
        "funding_usd": round(funding, 4),
        "funding_pct_units": True,  # rate read as percent (see charges.funding_cost_usd)
        "pnl_usd": round(pnl_usd, 4),
        "pnl_inr": round(pnl_usd * fx, 2),
        "fx_usdinr": round(fx, 4),
        "pnl_pct": round(gross / float(pos["notional_usd"]) * 100.0, 4)
        if pos.get("notional_usd")
        else 0.0,
        "entry_reason": pos.get("entry_reason"),
        "exit_reason": ev.get("reason"),
        # from the strategy's own internal position (trailing.update_and_check
        # writes these there, not onto the lane's bookkeeping ``pos`` above) —
        # the strategy hands them over on the exit event since its own copy of
        # ``position`` is already cleared to None by the time we get here.
        "peak_pnl_pct": ev.get("peak_pnl_pct"),
        "trail_stop_pnl_pct": ev.get("trail_stop_pnl_pct"),
        "features": pos.get("features") or {},
    }


def close_position_manual(key: str, client: DeltaClient | None = None) -> dict[str, Any]:
    """The dashboard's manual "Close" button — force-exit one open position
    right now, at the current mark, instead of waiting for the strategy's own
    exit or the 1-day hold cap. Richard, 2026-09-11: "there should be a manual
    exit button for each open trade."

    Reuses the exact same close machinery the automatic paths use
    (``_live_close`` for a real order, ``_build_exit_row`` for the P&L math
    and journal row) — this just builds the same ``exit`` event by hand
    instead of getting it from ``step()`` or the hold-cap check, so a manual
    close can never compute P&L differently than an automatic one.

    Runs under ``_STATE_LOCK`` — the same lock ``_scan()`` holds for its whole
    cycle — so this can never interleave with the automatic scan loop reading
    or writing ``crypto_state.json``/the journal for the same (or any) key.
    """
    with _STATE_LOCK:
        return _close_position_manual_locked(key, client)


def _close_position_manual_locked(key: str, client: DeltaClient | None) -> dict[str, Any]:
    strat, _, sym = key.partition(":")
    if not strat or not sym:
        return {"ok": False, "error": f"bad position key {key!r}"}

    s = crypto_settings()
    client = client or DeltaClient(s)
    st = journal.load_state()
    slot = dict(st.get(key) or {})
    pos = slot.get("position")
    if not pos:
        return {"ok": False, "error": f"no open position for {key}"}
    if strat in ("btc_daily_straddle", "btc_us_skip_strangle"):
        # 2-leg option positions have no "side" key, so they close through their
        # own module (paper only -- there is no live option path)
        return _close_option_lane_manual(key, strat, slot, pos, st, client)

    try:
        mark = float(market_data.ticker(sym, client=client).get("mark_price") or 0)
    except Exception as exc:
        return {"ok": False, "error": f"couldn't fetch a live price for {sym}: {exc}"}
    if mark <= 0:
        return {"ok": False, "error": f"no live price for {sym} — try again"}

    ev: dict[str, Any] = {
        "strategy": strat,
        "asset": sym,
        "event": "exit",
        "side": pos["side"],
        "price": mark,
        "reason": "manual close",
        "ts": datetime.now(timezone.utc).isoformat(),
    }
    if pos.get("mode") == "live":
        try:
            contract = products.all_contracts(client)[sym]
        except Exception as exc:
            return {"ok": False, "error": f"contract lookup failed for {sym}: {exc}"}
        if not _live_close(client, contract, pos, ev):
            return {
                "ok": False,
                "error": "the live close order failed — position is still open, see server log",
            }

    row = _build_exit_row(ev, slot, strat, sym, _fx_rate(client, s))
    if row is None:
        return {"ok": False, "error": "internal error building the exit row"}

    slot["position"] = None
    if isinstance(slot.get("strategy"), dict):
        slot["strategy"]["position"] = None
    st[key] = slot
    journal.save_state(st)  # persist the close before journalling it
    if not _already_journalled(row["exit_id"]):
        journal.journal(row)
        notify.crypto_closed(row)
    return {"ok": True, "trade": row}


def _close_option_lane_manual(key, strat, slot, pos, st, client) -> dict[str, Any]:
    from crypto import btc_straddle, btc_strangle

    mod = btc_straddle if strat == "btc_daily_straddle" else btc_strangle
    try:
        close = mod.close_manual(pos, client, datetime.now(timezone.utc))
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    row = mod._build_exit_row(pos, close)
    slot["position"] = None
    st[key] = slot
    journal.save_state(st)  # persist the close before journalling it
    if not mod._already_journalled(row["exit_id"]):
        journal.journal(row)
        (notify.crypto_straddle_closed if mod is btc_straddle else notify.crypto_strangle_closed)(
            row
        )
    return {"ok": True, "trade": row}


def close_all_positions_manual(client: DeltaClient | None = None) -> dict[str, Any]:
    """The dashboard's "Close all" button — force-exit every currently open
    position (paper and live), one at a time, each through the exact same
    close_position_manual() path (and its lock) as an individual Close click.
    A key that fails (no live price, a failed live order) doesn't stop the
    rest — the caller sees which closed and which didn't.

    Keys are read under _STATE_LOCK (ORD-01) — this waits for any in-flight
    scan, including one in the middle of POST /v2/orders, so a position being
    opened at the exact moment Close-all is pressed is still included. The
    lock is released before the per-key closes (close_position_manual takes
    it itself and it is not re-entrant)."""
    with _STATE_LOCK:
        keys = [
            k for k, v in journal.load_state().items() if isinstance(v, dict) and v.get("position")
        ]
    client = client or DeltaClient(crypto_settings())

    def _safe_close(k: str) -> dict[str, Any]:
        # CR-01: an unhandled exception on one key (e.g. a position shape
        # close_position_manual doesn't support) must never abort the dict
        # comprehension below and strand every other key's close unattempted.
        try:
            return close_position_manual(k, client)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    results = {k: _safe_close(k) for k in keys}
    failed = {k: r.get("error") for k, r in results.items() if not r.get("ok")}
    return {
        "ok": not failed,
        "attempted": len(keys),
        "closed": [k for k, r in results.items() if r.get("ok")],
        "failed": failed,
    }


if __name__ == "__main__":  # self-check — a fully-disabled lane is a no-op
    from dataclasses import replace

    off = replace(
        crypto_settings(),
        ny_nbreak_enabled=False,
        ichimoku_enabled=False,
        ak_roxx_enabled=False,
        bb_reversal_enabled=False,
        ema_jaguar_enabled=False,
        vp_edge_enabled=False,
        cpr_trend_enabled=False,
        rsi_adx_trend_enabled=False,
        smc_retest_enabled=False,
        alphatrend_enabled=False,
        trading_mode="PAPER",
        live_armed=False,
    )
    crypto_settings = lambda: off  # noqa: E731 — stub for the self-check
    assert scan_crypto_paper() == []
    assert not enabled()

    assert close_position_manual("not-a-real-key-no-colon")["ok"] is False
    assert (
        close_position_manual("ny_n_break:NOSUCHPOS")["ok"] is False
    )  # nothing open, no network hit

    # plain-language reasons for the trade-log's blocked-entry rows
    assert "Not enough money" in _plain_reason(
        "sizing: 3 lot(s) need $150.00, safe bankroll is $0.00"
    )
    assert "AI confidence check" in _plain_reason("ML gate: score 0.32 below 0.60")
    assert "internet address isn't approved" in _plain_reason(
        "order rejected: HTTP 401 — {'code': 'ip_not_whitelisted_for_api_key'}"
    )
    assert _plain_reason("some unrecognised reason") == "some unrecognised reason"

    # a blocked live entry is journaled separately from real trades
    import tempfile
    from pathlib import Path

    from crypto import journal as _j

    tmp = Path(tempfile.mkdtemp())
    _j.JOURNAL_PATH = tmp / "j.jsonl"
    _j.BLOCKED_PATH = tmp / "b.jsonl"
    _log_blocked_live("cpr_trend", "BTCUSD", "long", "sizing: no funds")
    assert len(_j.recent_blocked()) == 1
    assert _j.recent() == []  # never touches the real trades journal

    print("crypto.lanes self-check ok (all lanes off -> no-op)")
