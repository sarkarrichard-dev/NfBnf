from datetime import datetime, timedelta

import pytest

from index_ai import oi_flow_bias
from tests.test_oi_signals import SESSION, _insert, _rising_day, db  # noqa: F401


@pytest.fixture(autouse=True)
def _fresh_cache():
    oi_flow_bias._FIRST.clear()
    yield
    oi_flow_bias._FIRST.clear()


def _clock(minutes_after_last=1):
    return datetime.fromisoformat(f"{SESSION}T09:30:00+05:30") + timedelta(
        seconds=90 * 39, minutes=minutes_after_last
    )


def test_reads_a_rising_chain_as_bullish(db):  # noqa: F811
    _rising_day()
    out = oi_flow_bias.current("nifty", SESSION, now=_clock())
    assert out["bias"] == "BULLISH" and out["at"]


def test_no_read_without_data_a_second_snapshot_or_when_stale(db):  # noqa: F811
    assert oi_flow_bias.current("NIFTY", SESSION, now=_clock()) is None
    _rising_day(n=1)
    assert oi_flow_bias.current("NIFTY", SESSION, now=_clock()) is None  # one snapshot only
    oi_flow_bias._FIRST.clear()
    _rising_day(n=40)
    assert oi_flow_bias.current("NIFTY", SESSION, now=_clock(minutes_after_last=30)) is None


def test_mode_switch(monkeypatch):
    monkeypatch.delenv("SELL_OI_FLOW", raising=False)
    assert oi_flow_bias.active("PAPER") and not oi_flow_bias.active("LIVE")  # paper default
    monkeypatch.setenv("SELL_OI_FLOW", "on")
    assert oi_flow_bias.active("LIVE")
    monkeypatch.setenv("SELL_OI_FLOW", "off")
    assert not oi_flow_bias.active("PAPER")
    monkeypatch.setenv("SELL_OI_FLOW", "junk")
    assert oi_flow_bias.mode() == "paper"


def test_a_newer_snapshot_of_the_next_expiry_does_not_hide_the_nearest(db):  # noqa: F811
    """Every scan records the nearest AND the next expiry as separate snapshots."""
    _rising_day()
    last = datetime.fromisoformat(f"{SESSION}T09:30:00+05:30") + timedelta(seconds=90 * 39 + 5)
    _insert(last.isoformat(), 23700, lambda k, side: 1e6, expiry="2026-10-06")
    out = oi_flow_bias.current("NIFTY", SESSION, now=_clock())
    assert out is not None and out["bias"] == "BULLISH"


def test_buy_agrees_only_with_the_flow_and_never_in_live_by_default(monkeypatch):
    bull, bear = {"bias": "BULLISH"}, {"bias": "BEARISH"}
    monkeypatch.delenv("BUY_OI_AGREES", raising=False)  # default = paper
    assert oi_flow_bias.buy_agrees("PAPER", "BUY_CALL", bull)
    assert not oi_flow_bias.buy_agrees("PAPER", "BUY_CALL", bear)
    assert not oi_flow_bias.buy_agrees("PAPER", "BUY_PUT", {"bias": "NEUTRAL"})
    assert not oi_flow_bias.buy_agrees("PAPER", "BUY_CALL", None)  # no read, no buy
    assert oi_flow_bias.buy_agrees("LIVE", "BUY_CALL", bear)  # live untouched
    monkeypatch.setenv("BUY_OI_AGREES", "on")
    assert not oi_flow_bias.buy_agrees("LIVE", "BUY_CALL", bear)
    monkeypatch.setenv("BUY_OI_AGREES", "off")
    assert oi_flow_bias.buy_agrees("PAPER", "BUY_CALL", None)
