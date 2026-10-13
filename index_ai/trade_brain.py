"""Trade brain -- ONE place that looks at a setup the lanes have already produced and says TAKE or
SKIP in plain words, with every reason listed.

SHADOW MODE (default): the verdict is stamped on the trade (``signal["brain"]``) and shown on the
dashboard next to what actually happened, but it blocks nothing. Set TRADE_BRAIN_ENFORCE=true only
after ``brain_report()`` shows the TAKE group genuinely beating the SKIP group (40+ trades).

Built from the data, not from opinion (2026-10-08). A first draft of intuitive rules (trade with the
trend, high confidence, avoid midday, recent form by setup) was walk-forward tested on the 127
closed India trades and came out BACKWARDS (TAKE -19k, SKIP +9k). What the data did show: one
pattern, the bullish breakout buy, won 1 of 12 for -9,480 -- more than the whole book's loss. So the
brain's one real rule is the setup's OWN track record, pooled across indices, which learns that on
its own; everything else is shown as unscored context. Few rules by design ("too many gates").

  track record   same (setup, pattern) over its last 30 closed trades, 10+ needed:
                 <=25% wins and net negative -> -3 (SKIP); >=60% wins and net positive -> +1
  buy streak     a buy after 2+ losing buys today on this index -> -1 (11 such buys won 2)
Context lines (no score): the 5m trend, thin volume, the lane's confidence.
"""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any

BULL = {"BUY_CALL", "SELL_BULL_PUT_SPREAD", "SELL_ATM_PUT", "LONG"}
BEAR = {"BUY_PUT", "SELL_BEAR_CALL_SPREAD", "SELL_ATM_CALL", "SHORT"}
RECORD_WINDOW, RECORD_MIN = 30, 10
# Breakout buys (breakout_resistance / breakdown_support) are the one pattern whose record is bad (1 win in
# 13) yet whose live record cannot tell a trend day from a chop day. On 2026-10-13 six bullish breakouts were
# blocked on a day the index was already +0.6% to +1.2% from the open; five of the six would have paid
# (+53..+335 index points). In the 13 live losses only 3 came with the day already +0.6% up, and 1 of those
# won. So: when the day is already moving 0.6%+ the trade's way, the pattern's record is not held against it.
# One day of evidence for the exception -- shadow-tagged, to be confirmed on the next trend day.
TREND_DAY_PCT = 0.6
BREAKOUTS = {"breakout_resistance", "breakdown_support"}


@dataclass
class Verdict:
    take: bool
    score: float
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {**asdict(self), "verdict": "TAKE" if self.take else "SKIP"}


def enforce(lane: str | None = None) -> bool:
    """Is a SKIP verdict binding for this lane ("buy", "sell" or "crypto")?

    TRADE_BRAIN_ENFORCE: unset/false = shadow only (record, block nothing); true/all = every lane; or a comma
    list such as "buy,crypto". A binding SKIP only ever blocks an entry.
    History: briefly default-on for India buys on 2026-10-12, switched back off on 2026-10-13 -- it blocked 6
    bullish-breakout calls on an up day that would have made about +750 index points; the pattern record
    (1 win in 13) does not know the day's regime."""
    raw = os.getenv("TRADE_BRAIN_ENFORCE", "").strip().lower()
    if raw in {"", "0", "false", "no", "off", "none", "default"}:
        return False
    if raw in {"1", "true", "yes", "on", "all"}:
        return True
    return lane is None or lane in {p.strip() for p in raw.split(",")}


def _direction(action: str) -> int:
    return 1 if action in BULL else -1 if action in BEAR else 0


def _pattern(sig: dict[str, Any]) -> tuple[str, str]:
    return str(sig.get("strategy_mode") or ""), str(sig.get("entry_quality") or "")


def _chronos_vote(d_dir: int, f: dict[str, float] | None) -> int | None:
    if not f or not d_dir:
        return None
    half = float(f.get("width") or 0.0) / 2.0
    m = float(f.get("median_ret") or 0.0)
    if half <= 0 or abs(m) < 0.15 * half:
        return 0
    return 1 if (m > 0) == (d_dir > 0) else -1


def assess(
    signal: dict[str, Any],
    instrument: str,
    *,
    now: datetime,
    trend: str | None,
    history: list[dict[str, Any]],
    day_move_pct: float | None = None,
    forecast: dict[str, float] | None = None,
) -> Verdict:
    """``history`` = recent CLOSED trades (dicts with instrument, action, pnl, created_at and the
    saved ``signal``), in any order."""
    action = str(signal.get("action") or "").upper()
    key = _pattern(signal)
    buy = action.startswith("BUY")
    d_dir = _direction(action)
    score, why = 0.0, []

    # track record of this exact setup, pooled across indices
    mine = [t for t in history if t.get("pnl") is not None and _pattern(t.get("signal") or {}) == key]
    mine = sorted(mine, key=lambda t: str(t.get("created_at") or ""))[-RECORD_WINDOW:]
    if len(mine) >= RECORD_MIN:
        net = sum(float(t["pnl"]) for t in mine)
        wins = sum(float(t["pnl"]) > 0 for t in mine)
        rate = wins / len(mine)
        label = f"{key[0]} / {key[1]}" if key[0] and key[1] else (key[1] or key[0] or "this setup")
        trend_day = (
            key[1] in BREAKOUTS
            and day_move_pct is not None
            and d_dir != 0
            and day_move_pct * d_dir >= TREND_DAY_PCT
        )
        if net < 0 and rate <= 0.25 and trend_day:
            why.append(
                f"{label} has lost ({wins} of {len(mine)} won) -- but the day is already "
                f"{day_move_pct:+.1f}% from the open, a trend day, so the record is not held against it"
            )
        elif net < 0 and rate <= 0.25:
            score -= 3
            why.append(f"{label} has lost: {wins} of {len(mine)} won, net {net:+,.0f}")
        elif net > 0 and rate >= 0.60:
            score += 1
            why.append(f"{label} has worked: {wins} of {len(mine)} won, net {net:+,.0f}")

    # buy streak: 2+ losing buys already today on this index
    if buy:
        today = now.date().isoformat()
        losers = sum(
            1
            for t in history
            if t.get("pnl") is not None
            and str(t.get("instrument") or "").upper() == instrument.upper()
            and str(t.get("action") or "").startswith("BUY")
            and str(t.get("created_at") or "")[:10] == today
            and float(t["pnl"]) < 0
        )
        if losers >= 2:
            score -= 1
            why.append(f"{losers} losing buys on {instrument} today already")

    # Chronos-Bolt forecast over the next ~hour (index_ai/forecast_chronos.py): one vote, +1 when its median
    # forecast leans the trade's way, -1 when it leans against, 0 when it is flat. Zero-shot it tested as a coin
    # flip (47-53% direction hit), so this is a hypothesis the Brain tab measures, not a proven signal.
    vote = _chronos_vote(d_dir, forecast)
    if forecast and d_dir and vote is not None:
        score += vote
        word = {1: "leans the trade's way", -1: "leans against the trade", 0: "is flat"}[vote]
        why.append(
            f"Chronos forecast {word} (median {forecast['median_ret']:+.2%}, 80% band "
            f"{forecast['lo_ret']:+.2%} to {forecast['hi_ret']:+.2%} over the next {int(forecast['h'])} bars)"
        )

    # context, not scored
    ctx = []
    t = str(trend or "").upper()
    if t in ("UP", "DOWN", "RANGE"):
        ctx.append(f"5m trend {t.lower()}")
    vr = signal.get("volume_ratio")
    if isinstance(vr, (int, float)) and vr < 0.65:
        ctx.append(f"thin volume ({vr:.2f}x)")
    conf = signal.get("confidence")
    if isinstance(conf, (int, float)):
        ctx.append(f"lane confidence {conf:.0%}")
    if not why:
        why.append("no track-record or streak problem")
    return Verdict(take=score >= 0, score=score, reasons=why + ([f"({', '.join(ctx)})"] if ctx else []))


def _day_move_pct(instrument: str, now: datetime, price: float | None) -> float | None:
    """How far the index is from today's first tick (+ = up), percent. None if unknown."""
    try:
        from index_ai import market_log

        day = now.date().isoformat()
        with market_log.connect() as db:
            row = db.execute(
                "SELECT ltp FROM ticks WHERE session=? AND instrument=? AND ts>=? AND ltp>0 ORDER BY id LIMIT 1",
                (day, instrument.upper(), f"{day}T09:15"),
            ).fetchone()
        if not row or not price:
            return None
        return (float(price) / float(row[0]) - 1.0) * 100.0
    except Exception:
        return None


def assess_live(
    signal: dict[str, Any], instrument: str, trend: str | None, closes: list[float] | None = None
) -> dict[str, Any] | None:
    """Verdict for a setup about to be placed. Never raises -- a brain failure must not stop a trade."""
    try:
        from index_ai.learning import recent_trades
        from index_ai.market_clock import now_ist

        hist = [t for t in recent_trades(400) if str(t.get("status")) == "CLOSED"]
        now = now_ist()
        move = _day_move_pct(instrument, now, signal.get("price"))
        forecast = None
        if closes:
            from index_ai import forecast_chronos

            forecast = forecast_chronos.band(closes, h=12)
        v = assess(
            signal, instrument, now=now, trend=trend, history=hist, day_move_pct=move, forecast=forecast
        ).to_dict()
        v["day_move_pct"] = None if move is None else round(move, 2)
        if forecast:
            v["chronos"] = forecast
            v["chronos_vote"] = {1: "agree", -1: "disagree", 0: "flat"}.get(
                _chronos_vote(_direction(str(signal.get("action") or "").upper()), forecast)
            )
        return v
    except Exception:
        return None


def assess_crypto(strategy: str, asset: str, side: str) -> dict[str, Any] | None:
    """Same track-record rule for a crypto entry, from the crypto journal (paper and live rows).
    Never raises."""
    try:
        from datetime import timezone

        from crypto import journal

        hist = [
            {
                "instrument": r.get("asset"),
                "action": "LONG" if r.get("side") == "long" else "SHORT",
                "pnl": r.get("pnl_usd"),
                "created_at": str(r.get("closed_at") or ""),
                "signal": {"strategy_mode": r.get("strategy")},
            }
            for r in journal.recent(600)
            if r.get("strategy") and r.get("pnl_usd") is not None
        ]
        sig = {"action": "LONG" if side == "long" else "SHORT", "strategy_mode": strategy}
        forecast = _crypto_forecast(asset)
        verdict = assess(
            sig, asset, now=datetime.now(timezone.utc), trend=None, history=hist, forecast=forecast
        ).to_dict()
        if forecast:
            verdict["chronos"] = forecast
            verdict["chronos_vote"] = {1: "agree", -1: "disagree", 0: "flat"}.get(
                _chronos_vote(1 if side == "long" else -1, forecast)
            )
        return verdict
    except Exception:
        return None


def _crypto_forecast(asset: str) -> dict[str, float] | None:
    """Chronos band from the coin's last ~day of 5m closes (one cheap public candle call). None when off/failing."""
    try:
        from index_ai import forecast_chronos

        if not forecast_chronos.enabled():
            return None
        from crypto.delta import market_data

        frame = market_data.candles(asset, "5m", days=1.2)
        return forecast_chronos.band([float(x) for x in frame["close"].tolist()], h=12)
    except Exception:
        return None


def enforcing_lanes() -> list[str]:
    return [lane for lane in ("buy", "sell", "crypto") if enforce(lane)]


def brain_report(trades: list[dict[str, Any]]) -> dict[str, Any]:
    """TAKE vs SKIP groups among CLOSED trades that carry a brain verdict -- the evidence for
    switching enforcement on (or not)."""
    groups = {"TAKE": [], "SKIP": []}
    for t in trades:
        b = (t.get("signal") or {}).get("brain")
        if str(t.get("status")) == "CLOSED" and b and t.get("pnl") is not None:
            groups["TAKE" if b.get("take") else "SKIP"].append(float(t["pnl"]))
    out: dict[str, Any] = {}
    for k, v in groups.items():
        out[k] = {
            "trades": len(v),
            "wins": sum(x > 0 for x in v),
            "net": round(sum(v), 2),
            "avg": round(sum(v) / len(v), 2) if v else None,
        }
    byv: dict[str, list[float]] = {"agree": [], "disagree": [], "flat": []}
    for t in trades:
        b = (t.get("signal") or {}).get("brain") or {}
        if str(t.get("status")) == "CLOSED" and b.get("chronos_vote") in byv and t.get("pnl") is not None:
            byv[b["chronos_vote"]].append(float(t["pnl"]))
    out["by_chronos"] = {
        k: {"trades": len(v), "wins": sum(x > 0 for x in v), "net": round(sum(v), 2)} for k, v in byv.items()
    }
    n = out["TAKE"]["trades"] + out["SKIP"]["trades"]
    out["enough_to_judge"] = n >= 40 and out["SKIP"]["trades"] >= 10
    out["note"] = (
        "TAKE should clearly beat SKIP before enforcing"
        if out["enough_to_judge"]
        else f"shadow mode: {n} judged trades so far, needs 40 (and 10 SKIPs) to say anything"
    )
    return out


if __name__ == "__main__":  # self-check
    from datetime import timezone

    now = datetime(2026, 10, 6, 10, 0, tzinfo=timezone.utc)
    sig = {"action": "BUY_CALL", "strategy_mode": "candlestick_buy", "entry_quality": "breakout_resistance", "confidence": 0.72}
    lost = [
        {"instrument": "BANKNIFTY", "action": "BUY_CALL", "pnl": -800, "created_at": f"2026-09-{10 + i:02d}T10:00:00",
         "signal": {"strategy_mode": "candlestick_buy", "entry_quality": "breakout_resistance"}}
        for i in range(11)
    ]
    v = assess(sig, "NIFTY", now=now, trend="UP", history=lost)
    assert not v.take and "breakout_resistance has lost" in v.reasons[0], v
    ok = assess({**sig, "entry_quality": "trend_pullback_long"}, "NIFTY", now=now, trend="UP", history=lost)
    assert ok.take, ok
    print("trade_brain self-check ok", v.score, ok.score)
