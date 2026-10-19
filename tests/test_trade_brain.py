from __future__ import annotations

from datetime import datetime, timezone

from index_ai import trade_brain as tb

NOW = datetime(2026, 10, 6, 10, 0, tzinfo=timezone.utc)
SIG = {
    "action": "BUY_CALL", "strategy_mode": "candlestick_buy", "entry_quality": "breakout_resistance",
    "confidence": 0.72, "volume_ratio": 1.0,
}


def _t(pnl, day="2026-10-02", i=0, pattern="breakout_resistance", inst="BANKNIFTY", action="BUY_CALL"):
    return {
        "instrument": inst, "action": action, "pnl": pnl, "status": "CLOSED",
        "created_at": f"{day}T10:{i:02d}:00",
        "signal": {"strategy_mode": "candlestick_buy", "entry_quality": pattern},
    }


def test_a_pattern_that_keeps_losing_is_skipped_whatever_the_index():
    hist = [_t(-700, i=i) for i in range(11)] + [_t(500, i=20)]
    v = tb.assess(SIG, "NIFTY", now=NOW, trend="UP", history=hist)
    assert not v.take and v.score == -3 and "breakout_resistance has lost: 1 of 12" in v.reasons[0]


def test_a_working_pattern_is_taken_and_other_patterns_do_not_borrow_its_record():
    good = [_t(400, i=i, pattern="trend_pullback_long") for i in range(11)]
    v = tb.assess({**SIG, "entry_quality": "trend_pullback_long"}, "NIFTY", now=NOW, trend=None, history=good)
    assert v.take and v.score == 1
    other = tb.assess(SIG, "NIFTY", now=NOW, trend=None, history=good)  # breakout has no record of its own
    assert other.take and other.score == 0


def test_too_few_trades_means_no_opinion():
    v = tb.assess(SIG, "NIFTY", now=NOW, trend=None, history=[_t(-700, i=i) for i in range(5)])
    assert v.take and "no track-record or streak problem" in v.reasons[0]


def test_two_losing_buys_today_on_the_index_cost_a_point_but_sells_ignore_it():
    today = [_t(-300, day="2026-10-06", i=i, pattern="hammer", inst="NIFTY") for i in range(2)]
    buy = tb.assess({**SIG, "entry_quality": "hammer"}, "NIFTY", now=NOW, trend=None, history=today)
    assert buy.score == -1 and not buy.take
    sell = tb.assess({**SIG, "action": "SELL_BULL_PUT_SPREAD", "entry_quality": "hammer"}, "NIFTY", now=NOW, trend=None, history=today)
    assert sell.score == 0


def test_context_is_listed_but_never_scored():
    v = tb.assess({**SIG, "volume_ratio": 0.4}, "NIFTY", now=NOW, trend="UP", history=[])
    assert v.score == 0 and "5m trend up" in v.reasons[-1] and "thin volume" in v.reasons[-1]


def test_assess_live_never_raises(monkeypatch):
    monkeypatch.setattr("index_ai.learning.recent_trades", lambda n: (_ for _ in ()).throw(RuntimeError("db down")))
    assert tb.assess_live(SIG, "NIFTY", "UP") is None


def test_report_splits_take_and_skip_and_says_when_it_is_too_early():
    rows = [
        {"status": "CLOSED", "pnl": 100, "signal": {"brain": {"take": True}}},
        {"status": "CLOSED", "pnl": -300, "signal": {"brain": {"take": False}}},
        {"status": "OPEN", "pnl": None, "signal": {"brain": {"take": True}}},
    ]
    r = tb.brain_report(rows)
    assert r["TAKE"]["net"] == 100 and r["SKIP"]["net"] == -300 and not r["enough_to_judge"]
    assert "shadow mode" in r["note"]


def test_crypto_track_record_rule_reads_the_crypto_journal(monkeypatch):
    rows = [
        {"strategy": "ichimoku", "asset": "ETHUSD", "side": "long", "pnl_usd": -5.0, "closed_at": f"2026-10-0{1 + i % 5}T0{i % 9}:00:00"}
        for i in range(12)
    ]
    monkeypatch.setattr("crypto.journal.recent", lambda n=100: rows)
    monkeypatch.setattr(tb, "_crypto_forecast", lambda asset: None)  # no live Chronos / network
    v = tb.assess_crypto("ichimoku", "BTCUSD", "long")
    assert v and v["verdict"] == "SKIP" and "ichimoku has lost" in v["reasons"][0]
    assert tb.assess_crypto("cpr_trend", "BTCUSD", "long")["verdict"] == "TAKE"


def test_enforcement_is_off_by_default_and_switchable_per_lane(monkeypatch):
    monkeypatch.delenv("TRADE_BRAIN_ENFORCE", raising=False)
    assert not tb.enforce("buy") and not tb.enforce("sell") and tb.enforcing_lanes() == []
    monkeypatch.setenv("TRADE_BRAIN_ENFORCE", "false")
    assert not tb.enforce("buy") and tb.enforcing_lanes() == []
    monkeypatch.setenv("TRADE_BRAIN_ENFORCE", "true")
    assert tb.enforcing_lanes() == ["buy", "sell", "crypto"]
    monkeypatch.setenv("TRADE_BRAIN_ENFORCE", "buy, crypto")
    assert tb.enforcing_lanes() == ["buy", "crypto"]


def test_a_losing_breakout_record_is_not_held_against_a_trend_day():
    hist = [_t(-700, i=i) for i in range(11)] + [_t(500, i=20)]  # breakout_resistance: 1 of 12 won
    quiet = tb.assess(SIG, "NIFTY", now=NOW, trend="UP", history=hist, day_move_pct=0.2)
    trend_day = tb.assess(SIG, "NIFTY", now=NOW, trend="UP", history=hist, day_move_pct=0.9)
    assert not quiet.take and quiet.score == -3
    assert trend_day.take and trend_day.score == 0 and "trend day" in trend_day.reasons[0]
    # the same up-day does nothing for a breakdown put, and a DOWN day is what helps puts
    put = {**SIG, "action": "BUY_PUT", "entry_quality": "breakout_resistance"}
    assert not tb.assess(put, "NIFTY", now=NOW, trend=None, history=hist, day_move_pct=0.9).take
    assert tb.assess(put, "NIFTY", now=NOW, trend=None, history=hist, day_move_pct=-0.9).take


def test_chronos_forecast_is_one_vote_that_leans_with_or_against_the_trade():
    up = {"h": 12, "median_ret": 0.004, "lo_ret": -0.006, "hi_ret": 0.012, "width": 0.018}
    down = {**up, "median_ret": -0.004}
    flat = {**up, "median_ret": 0.0003}
    with_ = tb.assess(SIG, "NIFTY", now=NOW, trend=None, history=[], forecast=up)  # BUY_CALL + forecast up
    against = tb.assess(SIG, "NIFTY", now=NOW, trend=None, history=[], forecast=down)
    neutral = tb.assess(SIG, "NIFTY", now=NOW, trend=None, history=[], forecast=flat)
    assert (with_.score, against.score, neutral.score) == (1.0, -1.0, 0.0)
    assert with_.take and not against.take and neutral.take
    assert "leans the trade's way" in with_.reasons[-2] and "leans against" in against.reasons[-2]
    put = {**SIG, "action": "BUY_PUT"}  # the same up-forecast is against a put
    assert tb.assess(put, "NIFTY", now=NOW, trend=None, history=[], forecast=up).score == -1.0


def test_live_verdict_carries_the_forecast_and_the_report_splits_outcomes_by_it(monkeypatch):
    from index_ai import forecast_chronos

    band = {"h": 12, "median_ret": 0.004, "lo_ret": -0.006, "hi_ret": 0.012, "width": 0.018}
    monkeypatch.setattr(forecast_chronos, "band", lambda closes, h=12: band)
    monkeypatch.setattr("index_ai.learning.recent_trades", lambda n: [])
    v = tb.assess_live({**SIG, "price": 100.0}, "NIFTY", "UP", closes=[100.0] * 100)
    assert v["chronos_vote"] == "agree" and v["chronos"] == band
    rows = [
        {"status": "CLOSED", "pnl": 100, "signal": {"brain": {"take": True, "chronos_vote": "agree"}}},
        {"status": "CLOSED", "pnl": -300, "signal": {"brain": {"take": False, "chronos_vote": "disagree"}}},
    ]
    r = tb.brain_report(rows)["by_chronos"]
    assert r["agree"]["net"] == 100 and r["disagree"]["net"] == -300 and r["flat"]["trades"] == 0


def test_crypto_verdict_gets_the_forecast_vote(monkeypatch):
    band = {"h": 12, "median_ret": -0.004, "lo_ret": -0.012, "hi_ret": 0.006, "width": 0.018}
    monkeypatch.setattr("crypto.journal.recent", lambda n=100: [])
    monkeypatch.setattr(tb, "_crypto_forecast", lambda asset: band)
    long_ = tb.assess_crypto("cpr_trend", "BTCUSD", "long")
    short = tb.assess_crypto("cpr_trend", "BTCUSD", "short")
    assert long_["chronos_vote"] == "disagree" and long_["verdict"] == "SKIP"
    assert short["chronos_vote"] == "agree" and short["verdict"] == "TAKE"
