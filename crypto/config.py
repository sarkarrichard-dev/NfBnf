"""Crypto section configuration — Delta Exchange credentials + strategy knobs.

Read-only. The credentials endpoint in ``crypto.api`` is the only writer, and it
goes through ``index_ai.config.update_env_values`` (which preserves every other
key). Kept separate from ``index_ai.config`` on purpose: the crypto lane is its
own section with its own broker.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass

from crypto._util import env_float as _f
from index_ai.config import MEMORY_DIR, TENANT_DIR, _load_env

# This subscriber's crypto journals, state, models and tuned parameters
CRYPTO_MEMORY = TENANT_DIR
# Crypto market data that is the same for everyone: candles, measured spreads and funding,
# the contract list
CRYPTO_SHARED = MEMORY_DIR

DELTA_PROD_URL = "https://api.india.delta.exchange"

# The only coins this section will trade (Richard, 2026-09-08). The dashboard
# picklist is this list intersected with the perps Delta lists live
# (crypto/delta/products.available_symbols); USDT / USDC are the quote asset,
# not tradable perps, so they are not here. "PaxUsd" = PAXGUSD (PAX Gold).
CRYPTO_ALLOWLIST: tuple[str, ...] = (
    "BTCUSD",
    "ETHUSD",
    "BNBUSD",
    "XRPUSD",
    "SOLUSD",
    "TRXUSD",
    "DOGEUSD",
    "ADAUSD",
    # PAXGUSD / XAUTUSD (gold-backed) removed 2026-09-25: since 2026-09-10 they
    # lost for almost every strategy (-$62 combined) while every real crypto
    # coin was net positive -- gold moves slowly and differently, so these
    # trend strategies kept getting stopped out on it. Richard: trade the most
    # active, liquid real cryptos instead.
)

# Default active set. Override at runtime with CRYPTO_SYMBOLS (a comma-separated
# list, validated against the allowlist). A symbol Delta does not list live is
# dropped by crypto/delta/products.py, never fabricated.
# The most active liquid real-crypto perps on Delta India by 24h turnover and
# open interest (checked 2026-09-25): BTC, ETH, SOL, XRP, DOGE; BNB is thinner
# but net positive here, so it stays.
PERP_SYMBOLS: tuple[str, ...] = ("BTCUSD", "ETHUSD", "SOLUSD", "XRPUSD", "DOGEUSD", "BNBUSD")


def _b(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "y", "on"}


def _i(name: str, default: int) -> int:
    try:
        return int(float(os.getenv(name, str(default))))
    except (TypeError, ValueError):
        return default


def _mode(name: str) -> str:
    m = os.getenv(name, "PAPER").strip().upper()
    return m if m in {"PAPER", "LIVE"} else "PAPER"


def _symbols() -> tuple[str, ...]:
    raw = os.getenv("CRYPTO_SYMBOLS", "")
    picked = [x.strip().upper() for x in raw.split(",") if x.strip()]
    allow = set(CRYPTO_ALLOWLIST)
    out: list[str] = []
    for s in picked or PERP_SYMBOLS:
        if s in allow and s not in out:
            out.append(s)
    return tuple(out or PERP_SYMBOLS)


@dataclass(frozen=True)
class CryptoSettings:
    api_key: str
    api_secret: str
    base_url: str
    force_ipv4: bool  # pin Delta traffic to IPv4 (CRYPTO_FORCE_IPV4)
    symbols: tuple[str, ...]  # perps to trade — CRYPTO_SYMBOLS
    # sizing (dollar-budget-based — see crypto/sizing.py). One universal dollar
    # amount the operator wants to risk in margin per position; each symbol
    # auto-sizes to however many contracts that budget covers at the current
    # mark and leverage (Richard, 2026-09-14: "each crypto has its own lot
    # size which is very vague... instead of lots if we say i wanna use 100
    # dollars, it will calculate how many lots those dollars will cover").
    margin_per_position_usd: float  # universal $ margin target per position
    deploy_usd: float  # optional hard per-trade margin cap in USD on top; 0 = no cap
    leverage: float  # default 20x (was 100x — a 100x position stops out on a
    #  0.1% price wiggle; 20x makes the P&L-% stops a real
    #  price stop). CRYPTO_LEVERAGE overrides; clamped per-product.
    max_concurrent: int  # open positions allowed PER STRATEGY (each strategy trades its own book)
    max_open_total: int  # portfolio-wide safety cap across all strategies; 0 = unlimited
    max_open_per_coin: int  # cap on how many strategies can be open on the SAME coin
    # at once (0 = unlimited). Different from max_concurrent (per strategy, any
    # coin) -- this caps the other axis, so a market move against one coin can't
    # hit several strategies at once just because they all picked the same coin.
    max_hold_days: int  # force-close a position open across more than this many day boundaries (crypto has no session)
    paper_bankroll_usd: float
    # lanes — the section runs when any strategy is enabled. ny_n_break,
    # ichimoku and ak_roxx_pro default on. The video strategies (bb_reversal /
    # ema_jaguar / vp_edge) default off: they turn on only after
    # crypto/ml/optimize.py shows a stable positive walk-forward net (per
    # crypto/strategies/RESULTS.md).
    ny_nbreak_enabled: bool
    ichimoku_enabled: bool
    ak_roxx_enabled: bool
    bb_reversal_enabled: bool
    ema_jaguar_enabled: bool
    vp_edge_enabled: bool
    # the same CPR + EMA + Supertrend signal already live on the Indian indices,
    # MCX commodities and stock futures (index_ai.strategies.futures.engine),
    # reused here as a new candidate to see if it holds up on crypto too
    # (Richard, 2026-09-14). Defaults on, same as the section's other actively-
    # testing strategies — the video strategies above default off because they
    # were already measured net-negative; this one hasn't been measured yet.
    cpr_trend_enabled: bool
    # RSI + EMA cross + ADX trend filter, adapted from freqtrade-strategies'
    # `hlhb` (Richard, 2026-09-15 — asked to pull ideas from a list of trading
    # GitHub repos). Backtested net-negative across all 6 configured symbols,
    # but net-positive on BTC/ETH/SOL specifically (crypto/strategies/
    # RESULTS.md) — the lane hardcodes it to just those three
    # (lanes._STRATEGY_SYMBOLS), not the full symbol list, on purpose.
    rsi_adx_trend_enabled: bool
    # 4h limit-order candidates from the 2026-10-14 realistic-execution re-test (research/realistic_replay.py):
    # SMC swing break + limit retest, and AlphaTrend flips. PAPER ONLY (lanes.PAPER_ONLY).
    smc_retest_enabled: bool
    alphatrend_enabled: bool
    # Lane-level trading window, IST, 24h "HH:MM". NEW ENTRIES fire only inside
    # this window (default 16:00–06:00 — the evening + overnight, US/crypto-active
    # hours); the daytime belongs to the Indian lanes. Open positions are managed
    # (trailing stop, TP, hold cap) around the clock regardless.
    session_start: str
    session_end: str
    # 6 PM (NY N-Break) session window, IST, 24h "HH:MM"
    ny_start: str
    ny_end: str
    # when true, ny_n_break takes the same N-break setup around the clock, not
    # only inside the NY window. Default OFF (2026-09-10): 24/7 N-breaks lost
    # money — Richard capped it back to its 18:00–23:00 window.
    nbreak_allround: bool
    # ichimoku
    ichimoku_tf: str
    # P&L trailing stop / target — percent of P&L on margin (see crypto/strategies/trailing.py)
    stop_pnl_pct: float
    ratchet_step_pnl_pct: float
    tp_trigger_pnl_pct: float
    peak_trail_pnl_pct: float
    point_trail_pct: float  # >0: fixed-points 1:1 trail (see crypto/strategies/trailing.py)
    # live execution (Phase 4) — two independent locks, see crypto/live.py
    trading_mode: str  # PAPER (default) | LIVE
    live_armed: bool  # CRYPTO_ALLOW_LIVE
    max_daily_loss_usd: float
    max_consec_losses: int
    # BTC daily options straddle (Theta Gainers video, studied 2026-09-29) — a
    # different shape from every other lane (two option legs, not one perp
    # side), so it runs its own tiny scan loop (crypto/btc_straddle.py), not
    # crypto/lanes.py's _SIMPLE registry. Off by default: brand new, unvalidated,
    # and options-specific (crypto/delta/products.py only tracks perps), so
    # nothing about it should run until the operator opts in.
    btc_straddle_enabled: bool
    btc_straddle_entry_start: str  # IST "HH:MM" — new entries only inside this window
    btc_straddle_entry_end: str
    # ponytail: fixed contract size, not wallet-scaled. The video sizes 0.1 BTC
    # per $500 of capital; auto-sizing off the live wallet balance is the
    # obvious next step once this has enough paper trades to be worth the
    # extra complexity.
    btc_straddle_size_btc: float
    btc_straddle_tp_fraction: float  # close at this fraction of total credit collected
    btc_straddle_sl_fraction: float  # close at this fraction of total credit lost
    # BTC "US-session-skip" short strangle (second video, logged 2026-09-29;
    # crypto/btc_strangle.py). Enter after the 18:00-22:30 IST US-open window,
    # sell the call and put ``range_mult`` x the ATM straddle price away on the
    # SECOND-nearest expiry, each leg stopped on its own at ``sl_mult`` x its
    # own entry premium, no take-profit, exit just before that expiry. Paper
    # only and off by default, like the straddle.
    btc_strangle_enabled: bool
    btc_strangle_entry_start: str  # IST "HH:MM" — a new strangle only inside this window
    btc_strangle_entry_end: str
    btc_strangle_size_btc: float
    btc_strangle_range_mult: float
    btc_strangle_sl_mult: float
    btc_strangle_exit_minutes_before: float  # close leftover legs this long before settlement

    @property
    def credentials_ready(self) -> bool:
        return bool(self.api_key and self.api_secret)

    @property
    def live_orders_enabled(self) -> bool:
        """The only gate the executor trusts. All three must hold."""
        return self.trading_mode.upper() == "LIVE" and self.live_armed and self.credentials_ready


def _hhmm_or(name: str, default: str) -> str:
    """A malformed HH:MM must fall back to THIS lane's default -- the generic window
    parser's own fallback is the US-open stretch the strangle exists to skip."""
    v = os.getenv(name, default).strip()
    return v if re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", v) else default


def crypto_settings() -> CryptoSettings:
    """Fresh read every call (like ``index_ai.config.settings``) so a saved key
    takes effect without a restart."""
    _load_env()
    from index_ai.tenant import limits  # local: crypto.config is imported very early

    margin = max(1.0, _f("CRYPTO_MARGIN_PER_POSITION_USD", 50.0))
    margin_cap = limits()["max_margin_usd"]  # the operator's ceiling; None = Richard's instance
    return CryptoSettings(
        api_key=os.getenv("DELTA_API_KEY", "").strip(),
        api_secret=os.getenv("DELTA_API_SECRET", "").strip(),
        base_url=os.getenv("DELTA_BASE_URL", DELTA_PROD_URL).rstrip("/"),
        force_ipv4=_b("CRYPTO_FORCE_IPV4", True),
        symbols=_symbols(),
        margin_per_position_usd=margin if margin_cap is None else min(margin, margin_cap),
        deploy_usd=max(0.0, _f("CRYPTO_DEPLOY_USD", 0.0)),
        leverage=max(1.0, _f("CRYPTO_LEVERAGE", 20.0)),
        max_concurrent=max(1, _i("CRYPTO_MAX_CONCURRENT", 2)),
        max_open_total=max(0, _i("CRYPTO_MAX_OPEN_TOTAL", 0)),
        # Found 2026-09-28: BTC/BNB/ADA all moved the same way overnight and hit
        # 4+ strategies at once because nothing stopped them all picking the same
        # coin. Default 2: one strategy can add a second position on a coin
        # already held, but a third is turned away.
        max_open_per_coin=max(0, _i("CRYPTO_MAX_OPEN_PER_COIN", 2)),
        max_hold_days=max(1, _i("CRYPTO_MAX_HOLD_DAYS", 1)),
        paper_bankroll_usd=max(100.0, _f("CRYPTO_PAPER_BANKROLL", 2000.0)),
        ny_nbreak_enabled=_b("CRYPTO_NY_NBREAK_ENABLED", True),
        ichimoku_enabled=_b("CRYPTO_ICHIMOKU_ENABLED", True),
        ak_roxx_enabled=_b("CRYPTO_AK_ROXX_ENABLED", True),
        bb_reversal_enabled=_b("CRYPTO_BB_REVERSAL_ENABLED", False),
        ema_jaguar_enabled=_b("CRYPTO_EMA_JAGUAR_ENABLED", False),
        vp_edge_enabled=_b("CRYPTO_VP_EDGE_ENABLED", False),
        cpr_trend_enabled=_b("CRYPTO_CPR_TREND_ENABLED", True),
        rsi_adx_trend_enabled=_b("CRYPTO_RSI_ADX_TREND_ENABLED", True),
        smc_retest_enabled=_b("CRYPTO_SMC_RETEST_ENABLED", True),
        alphatrend_enabled=_b("CRYPTO_ALPHATREND_ENABLED", True),
        session_start=os.getenv("CRYPTO_SESSION_START", "16:00").strip(),
        session_end=os.getenv("CRYPTO_SESSION_END", "06:00").strip(),
        ny_start=os.getenv("CRYPTO_NY_START", "18:00").strip(),
        ny_end=os.getenv("CRYPTO_NY_END", "23:00").strip(),
        nbreak_allround=_b("CRYPTO_NBREAK_ALLROUND", False),
        ichimoku_tf=os.getenv("CRYPTO_ICHIMOKU_TF", "1h").strip(),
        # P&L-% of margin. At the 20x default these are, in price terms: stop
        # ~1.2%, ratchet steps ~0.5%, profit floor ~2.25%, peak trail ~0.3% —
        # a real swing stop, not the 0.1% wiggle the old 100x defaults gave.
        stop_pnl_pct=max(0.0, _f("CRYPTO_STOP_PNL_PCT", 24.0)),
        ratchet_step_pnl_pct=max(0.5, _f("CRYPTO_RATCHET_STEP_PNL_PCT", 10.0)),
        tp_trigger_pnl_pct=max(1.0, _f("CRYPTO_TP_TRIGGER_PNL_PCT", 45.0)),
        peak_trail_pnl_pct=max(0.5, _f("CRYPTO_PEAK_TRAIL_PNL_PCT", 6.0)),
        # 1.6% of entry price as points (Richard, 2026-09-25). Replaying all 136
        # real entries on the six coins since 2026-09-10 on real 5m prices:
        # 0.5% -$12, 1.0% +$6, 1.6% +$518, 2.0% +$834 vs the bot's own exits
        # -$142 -- but nearly all of it in the trending week (17-24 Sep); the
        # choppier first week lost at every distance. 0 = old P&L-% trail.
        point_trail_pct=max(0.0, _f("CRYPTO_POINT_TRAIL_PCT", 1.6)),
        trading_mode=_mode("CRYPTO_TRADING_MODE"),
        live_armed=_b("CRYPTO_ALLOW_LIVE", False),
        max_daily_loss_usd=abs(_f("CRYPTO_MAX_DAILY_LOSS_USD", 50.0)),
        max_consec_losses=max(1, _i("CRYPTO_MAX_CONSEC_LOSSES", 3)),
        btc_straddle_enabled=_b("CRYPTO_BTC_STRADDLE_ENABLED", False),
        btc_straddle_entry_start=os.getenv("CRYPTO_BTC_STRADDLE_ENTRY_START", "18:00").strip(),
        btc_straddle_entry_end=os.getenv("CRYPTO_BTC_STRADDLE_ENTRY_END", "19:00").strip(),
        btc_straddle_size_btc=max(0.001, _f("CRYPTO_BTC_STRADDLE_SIZE_BTC", 0.01)),
        btc_straddle_tp_fraction=min(1.0, max(0.01, _f("CRYPTO_BTC_STRADDLE_TP_FRACTION", 0.5))),
        btc_straddle_sl_fraction=max(0.01, _f("CRYPTO_BTC_STRADDLE_SL_FRACTION", 1.0)),
        btc_strangle_enabled=_b("CRYPTO_BTC_STRANGLE_ENABLED", False),
        btc_strangle_entry_start=_hhmm_or("CRYPTO_BTC_STRANGLE_ENTRY_START", "22:45"),
        btc_strangle_entry_end=_hhmm_or("CRYPTO_BTC_STRANGLE_ENTRY_END", "23:30"),
        btc_strangle_size_btc=max(0.001, _f("CRYPTO_BTC_STRANGLE_SIZE_BTC", 0.01)),
        btc_strangle_range_mult=max(0.5, _f("CRYPTO_BTC_STRANGLE_RANGE_MULT", 1.8)),
        btc_strangle_sl_mult=max(1.05, _f("CRYPTO_BTC_STRANGLE_SL_MULT", 2.0)),
        btc_strangle_exit_minutes_before=max(0.0, _f("CRYPTO_BTC_STRANGLE_EXIT_MIN_BEFORE", 2.0)),
    )


CRYPTO_ENV_KEYS = (
    "DELTA_API_KEY",
    "DELTA_API_SECRET",
    "DELTA_BASE_URL",
    "CRYPTO_FORCE_IPV4",
    "CRYPTO_SYMBOLS",
    "CRYPTO_MARGIN_PER_POSITION_USD",
    "CRYPTO_NY_NBREAK_ENABLED",
    "CRYPTO_ICHIMOKU_ENABLED",
    "CRYPTO_AK_ROXX_ENABLED",
    "CRYPTO_BB_REVERSAL_ENABLED",
    "CRYPTO_EMA_JAGUAR_ENABLED",
    "CRYPTO_VP_EDGE_ENABLED",
    "CRYPTO_CPR_TREND_ENABLED",
    "CRYPTO_RSI_ADX_TREND_ENABLED",
    "CRYPTO_NBREAK_ALLROUND",
    "CRYPTO_NBREAK_MAX_TRADES",
    "CRYPTO_SESSION_START",
    "CRYPTO_SESSION_END",
    "CRYPTO_DEPLOY_USD",
    "CRYPTO_LEVERAGE",
    "CRYPTO_MAX_CONCURRENT",
    "CRYPTO_PAPER_BANKROLL",
    "CRYPTO_NY_START",
    "CRYPTO_NY_END",
    "CRYPTO_ICHIMOKU_TF",
    "CRYPTO_AK_ROXX_TF",
    "CRYPTO_STOP_PNL_PCT",
    "CRYPTO_RATCHET_STEP_PNL_PCT",
    "CRYPTO_TP_TRIGGER_PNL_PCT",
    "CRYPTO_PEAK_TRAIL_PNL_PCT",
    "CRYPTO_TRADING_MODE",
    "CRYPTO_ALLOW_LIVE",
    "CRYPTO_MAX_DAILY_LOSS_USD",
    "CRYPTO_MAX_CONSEC_LOSSES",
    "CRYPTO_BTC_STRADDLE_ENABLED",
    "CRYPTO_BTC_STRADDLE_ENTRY_START",
    "CRYPTO_BTC_STRADDLE_ENTRY_END",
    "CRYPTO_BTC_STRADDLE_SIZE_BTC",
    "CRYPTO_BTC_STRADDLE_TP_FRACTION",
    "CRYPTO_BTC_STRADDLE_SL_FRACTION",
    "CRYPTO_BTC_STRANGLE_ENABLED",
    "CRYPTO_BTC_STRANGLE_ENTRY_START",
    "CRYPTO_BTC_STRANGLE_ENTRY_END",
    "CRYPTO_BTC_STRANGLE_SIZE_BTC",
    "CRYPTO_BTC_STRANGLE_RANGE_MULT",
    "CRYPTO_BTC_STRANGLE_SL_MULT",
    "CRYPTO_BTC_STRANGLE_EXIT_MIN_BEFORE",
)


if __name__ == "__main__":  # self-check
    s = crypto_settings()
    assert s.margin_per_position_usd > 0.0
    assert s.deploy_usd >= 0.0
    assert s.leverage >= 1.0
    assert s.max_concurrent >= 1 and s.max_open_total >= 0 and s.max_hold_days >= 1
    assert s.max_open_per_coin >= 0
    assert s.btc_straddle_size_btc > 0
    assert 0 < s.btc_straddle_tp_fraction <= 1.0
    assert s.btc_straddle_sl_fraction > 0
    assert s.btc_strangle_size_btc > 0 and s.btc_strangle_range_mult > 0
    assert s.btc_strangle_sl_mult > 1.0  # a stop at or below the entry premium would fire at once
    assert s.stop_pnl_pct > 0 and s.tp_trigger_pnl_pct > 0
    assert s.base_url.startswith("https://")
    assert not s.base_url.endswith("/")
    assert s.trading_mode in {"PAPER", "LIVE"}
    assert not s.live_orders_enabled or (s.trading_mode == "LIVE" and s.live_armed)
    assert s.symbols and all(x == x.upper() for x in s.symbols)
    assert len(set(s.symbols)) == len(s.symbols)  # deduped
    for w in (s.session_start, s.session_end, s.ny_start, s.ny_end):
        h, m = w.split(":")
        assert 0 <= int(h) < 24 and 0 <= int(m) < 60
    import os as _o

    _o.environ["CRYPTO_SYMBOLS"] = "btcusd, ethusd ,BTCUSD"
    assert _symbols() == ("BTCUSD", "ETHUSD")
    _o.environ.pop("CRYPTO_SYMBOLS")
    print("crypto.config self-check ok —", s.base_url, "symbols", s.symbols)
