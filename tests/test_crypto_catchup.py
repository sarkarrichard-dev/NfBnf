"""The 4h limit-entry strategies after a gap in scanning (2026-10-26).

The server was off from 16 Oct to 26 Oct. On the first scan after restart, smc_retest_4h / alphatrend_4h replayed the ten
missed days of 4h bars AS IF THEY WERE LIVE: they "filled" a limit from 21 Oct, stopped it out on 24 Oct, and (because the
exit left the cursor where it was) did the same again on every following scan. About 40 phantom losing trades reached the
journal and two phantom positions from 18 Oct were left open. A missed bar may be replayed to keep the structure and to manage
an open position, but an entry may only be filled on one of the newest bars (MAX_CATCHUP_BARS).
"""

from __future__ import annotations

import copy
import functools

import numpy as np
import pandas as pd
import pytest

from crypto import lanes
from crypto.strategies import alphatrend_flip, smc_retest


def _smc_df() -> pd.DataFrame:
    rng = np.random.default_rng(3)
    close = 100 + np.cumsum(rng.normal(0.15, 1.2, 900))
    return pd.DataFrame(
        {
            "datetime": pd.date_range("2026-01-01", periods=900, freq="4h", tz="UTC"),
            "open": close - 0.1, "high": close + 0.8, "low": close - 0.8, "close": close, "volume": 10.0,
        }
    )  # fmt: skip


def _at_df() -> pd.DataFrame:
    rng = np.random.default_rng(5)
    close = 100 + np.cumsum(rng.normal(0.0, 1.8, 1200))
    return pd.DataFrame(
        {
            "datetime": pd.date_range("2026-01-01", periods=1200, freq="4h", tz="UTC"),
            "open": close - 0.1, "high": close + 1.0, "low": close - 1.0, "close": close, "volume": 10.0,
        }
    )  # fmt: skip


CASES = {
    "smc": (smc_retest, _smc_df, smc_retest.SmcRetestConfig(), 300),
    "alphatrend": (alphatrend_flip, _at_df, alphatrend_flip.AlphaTrendFlipConfig(coeff=1.0), 200),
}

# What each strategy did bar by bar in NORMAL operation before the fix (one new bar per scan): (scan, event, signal bar, price).
GOLDEN = {
    "smc": [
    (356, 'enter', '2026-03-01 08:00', 166.714),
    (415, 'exit', '2026-03-11 04:00', 190.0549),
    (477, 'enter', '2026-03-21 12:00', 198.3955),
    (513, 'exit', '2026-03-27 12:00', 217.4704),
    (752, 'enter', '2026-05-06 08:00', 258.631),
    (766, 'exit', '2026-05-08 16:00', 263.7953),
    (804, 'enter', '2026-05-15 00:00', 257.0201),
    (822, 'exit', '2026-05-18 00:00', 264.1903),
    (831, 'enter', '2026-05-19 12:00', 264.0951),
],
    "alphatrend": [
    (236, 'enter', '2026-02-09 08:00', 82.0144),
    (243, 'exit', '2026-02-10 12:00', 85.295),
    (261, 'enter', '2026-02-13 12:00', 83.4448),
    (293, 'exit', '2026-02-18 20:00', 80.107),
    (296, 'enter', '2026-02-19 08:00', 80.105),
    (309, 'exit', '2026-02-21 12:00', 83.3092),
    (311, 'enter', '2026-02-21 20:00', 81.0236),
    (313, 'exit', '2026-02-22 04:00', 77.7826),
    (327, 'enter', '2026-02-24 12:00', 74.9969),
    (330, 'exit', '2026-02-25 00:00', 71.997),
    (337, 'enter', '2026-02-26 04:00', 72.5356),
    (339, 'exit', '2026-02-26 12:00', 75.4371),
    (344, 'enter', '2026-02-27 08:00', 77.542),
    (346, 'exit', '2026-02-27 16:00', 74.4403),
    (514, 'enter', '2026-03-27 16:00', 95.833),
    (535, 'exit', '2026-03-31 04:00', 84.6084),
    (536, 'enter', '2026-03-31 08:00', 83.6103),
    (541, 'exit', '2026-04-01 04:00', 80.2659),
    (602, 'enter', '2026-04-11 08:00', 67.1541),
    (604, 'exit', '2026-04-11 16:00', 64.4679),
    (610, 'enter', '2026-04-12 16:00', 64.8324),
    (615, 'exit', '2026-04-13 12:00', 67.4257),
    (672, 'enter', '2026-04-23 00:00', 89.7087),
    (724, 'exit', '2026-05-01 16:00', 80.6097),
    (725, 'enter', '2026-05-01 20:00', 78.8732),
    (780, 'exit', '2026-05-11 00:00', 80.3315),
    (797, 'enter', '2026-05-13 20:00', 86.9849),
    (842, 'exit', '2026-05-21 08:00', 101.9503),
    (843, 'enter', '2026-05-21 12:00', 102.2588),
    (845, 'exit', '2026-05-21 20:00', 106.3491),
    (909, 'enter', '2026-06-01 12:00', 86.737),
    (918, 'exit', '2026-06-03 00:00', 83.2675),
    (920, 'enter', '2026-06-03 08:00', 83.778),
    (924, 'exit', '2026-06-04 00:00', 87.1292),
    (938, 'enter', '2026-06-06 08:00', 88.1968),
    (1009, 'exit', '2026-06-18 04:00', 101.6975),
    (1010, 'enter', '2026-06-18 08:00', 101.1542),
    (1014, 'exit', '2026-06-19 00:00', 105.2004),
    (1119, 'enter', '2026-07-06 12:00', 128.6272),
    (1166, 'exit', '2026-07-14 08:00', 139.826),
    (1167, 'enter', '2026-07-14 12:00', 141.696),
    (1186, 'exit', '2026-07-17 16:00', 147.3638),
],
}


@functools.lru_cache(maxsize=None)
def _run(name: str):
    """Normal operation: scan after every new closed bar (computed once per strategy; it is the slow part).
    Returns (events, states) where states[i] is the strategy state right after the scan on bars [:i+1]."""
    mod, make_df, cfg, first = CASES[name]
    df, state, events, states = make_df(), None, [], {}
    for i in range(first, len(df)):
        state, e = mod.step("BTCUSD", df.iloc[: i + 1], state=state, cfg=cfg)
        states[i] = copy.deepcopy(state)
        if e["event"] in ("enter", "exit"):
            events.append((i, e["event"], str(e.get("ts"))[:16], round(float(e["price"]), 4)))
    return events, states


def _walk(name: str):
    return _run(name)[0]


def _state_before(name: str, scan: int):
    """The saved state as it was just before the scan on bars [:scan+1]."""
    return copy.deepcopy(_run(name)[1][scan - 1])


@pytest.mark.parametrize("name", CASES)
def test_normal_operation_is_unchanged_by_the_fix(name) -> None:
    assert _walk(name) == GOLDEN[name]


@pytest.mark.parametrize("name", CASES)
def test_after_a_long_gap_no_stale_signal_becomes_a_trade_and_it_settles(name) -> None:
    mod, make_df, cfg, first = CASES[name]
    df = make_df()
    events = _walk(name)
    entry_scan = next(i for i, ev, _t, _p in events if ev == "enter")  # a real entry, mid-history
    # scan up to 8 bars before it, then "switch the server off" and come back 40 bars after it
    state = _state_before(name, entry_scan - 8)
    frame = df.iloc[: entry_scan + 41]
    newest = {str(frame["datetime"].iloc[-1])}
    entered, exited = [], []
    for _ in range(6):  # six scans in a row on the same data, like the stuck loop
        state, e = mod.step("BTCUSD", frame, state=state, cfg=cfg)
        if e["event"] == "enter":
            entered.append(str(e["ts"]))
        if e["event"] == "exit":
            exited.append(str(e["ts"]))
    assert all(ts in newest for ts in entered), f"stale entries replayed as live: {entered}"
    assert state["last_ts"] == str(frame["datetime"].iloc[-1])  # the cursor caught up: nothing left to replay
    assert len(exited) <= 1  # at most a position that really was open before the gap


@pytest.mark.parametrize("name", CASES)
def test_an_open_position_is_still_managed_across_a_gap(name) -> None:
    """The fix gates new fills, not exits: a trade opened before the outage must still be stopped out in the replay."""
    mod, make_df, cfg, first = CASES[name]
    df = make_df()
    events = _walk(name)
    enter_scan, _, _, _ = next(e for e in events if e[1] == "enter")
    exit_scan = next(i for i, ev, _t, _p in events if ev == "exit" and i > enter_scan)
    state = _state_before(name, enter_scan + 1)  # position just opened
    assert state["position"] is not None
    frame = df.iloc[: exit_scan + 1]  # the gap swallows the bar that closes it
    seen = []
    for _ in range(3):
        state, e = mod.step("BTCUSD", frame, state=state, cfg=cfg)
        seen.append(e["event"])
    assert "exit" in seen


def test_smc_cursor_moves_to_the_bar_before_the_fill_not_to_stale_bars() -> None:
    """With several unprocessed bars before the fill, the next scan must not manage the new position against them."""
    df = _smc_df()
    events = _walk("smc")
    entry_scan = next(i for i, ev, _t, _p in events if ev == "enter")
    state = _state_before("smc", entry_scan - 3)  # cursor is 3 bars behind the fill bar
    state, e = smc_retest.step("BTCUSD", df.iloc[: entry_scan + 1], state=state, cfg=smc_retest.SmcRetestConfig())
    assert e["event"] == "enter"
    assert state["last_ts"] == str(df["datetime"].iloc[entry_scan - 1])


# ------------------------------------------------------------------ the lane's own backstop


def test_lane_rejects_a_signal_older_than_72_hours_than_its_own_data_but_not_a_fresh_one() -> None:
    newest = pd.Timestamp("2026-10-26 08:00", tz="UTC")  # the newest candle the strategy was given
    assert lanes._signal_is_stale({"ts": "2026-10-21 16:00:00+00:00"}, newest)  # the real ETH case, 5 days old
    assert lanes._signal_is_stale({"ts": "2026-10-18 04:00:00+00:00"}, newest)
    assert not lanes._signal_is_stale({"ts": "2026-10-26 08:00:00+00:00"}, newest)  # the newest 4h bar
    assert not lanes._signal_is_stale({"ts": "2026-10-24 13:00:00+00:00"}, newest)  # a 1d-timeframe candle, ~43h
    assert not lanes._signal_is_stale({"ts": "2026-10-26 07:00:00"}, newest)  # naive time read as UTC
    assert not lanes._signal_is_stale({}, newest) and not lanes._signal_is_stale({"ts": "garbage"}, newest)
    assert not lanes._signal_is_stale({"ts": "2026-10-21 16:00:00+00:00"}, None)  # no data to compare with
    # a replay of old data (the other lane tests) is relative to itself, so it is not stale
    assert not lanes._signal_is_stale({"ts": "2026-09-07 18:00:00+05:30"}, pd.Timestamp("2026-09-07 18:25", tz="Asia/Kolkata"))


# ------------------------------------------------------------------ end to end through the lane


class _FakeStrategy:
    """Stands in for smc_retest: always proposes an entry whose signal bar is `signal_ts`, and says it is now long."""

    def __init__(self, signal_ts: str) -> None:
        self.signal_ts = signal_ts

    def step(self, symbol, frame, *, state, cfg, **_k):
        pos = {"side": "long", "entry_price": 80000.0, "stop": 78000.0, "target": 84000.0, "rr": 2.0, "bars": 0,
               "max_hold_bars": 100}  # fmt: skip
        ev = {"strategy": "smc_retest_4h", "asset": symbol, "event": "enter", "side": "long", "price": 80000.0,
              "ts": self.signal_ts, "limit_entry": True, "reason": "test"}  # fmt: skip
        return {"position": pos, "armed": None, "last_ts": str(frame["datetime"].iloc[-1])}, ev


def _lane_world(tmp_path, monkeypatch, signal_ts: str):
    from crypto import journal
    from crypto.delta.products import Contract

    monkeypatch.setattr("crypto.charges._FUNDING_SAMPLES_PATH", tmp_path / "no_funding.jsonl")
    for k in ("CRYPTO_NY_NBREAK_ENABLED", "CRYPTO_ICHIMOKU_ENABLED", "CRYPTO_AK_ROXX_ENABLED"):
        monkeypatch.setenv(k, "false")
    for k in ("CRYPTO_BB_REVERSAL_ENABLED", "CRYPTO_EMA_JAGUAR_ENABLED", "CRYPTO_VP_EDGE_ENABLED",
              "CRYPTO_RSI_ADX_TREND_ENABLED", "CRYPTO_CPR_TREND_ENABLED", "CRYPTO_ALPHATREND_ENABLED"):  # fmt: skip
        monkeypatch.setenv(k, "false")
    monkeypatch.setenv("CRYPTO_SMC_RETEST_ENABLED", "true")
    monkeypatch.setenv("CRYPTO_SYMBOLS", "BTCUSD")
    monkeypatch.setenv("CRYPTO_USDINR", "88")
    monkeypatch.setenv("CRYPTO_PAPER_BANKROLL", "5000")
    monkeypatch.delenv("DELTA_API_KEY", raising=False)
    monkeypatch.delenv("DELTA_API_SECRET", raising=False)
    monkeypatch.setattr(journal, "STATE_PATH", tmp_path / "state.json")
    monkeypatch.setattr(journal, "JOURNAL_PATH", tmp_path / "journal.jsonl")
    monkeypatch.setattr(lanes.products, "all_contracts", lambda client=None: {"BTCUSD": Contract("BTCUSD", 27, 0.001, 0.5, 1, 100)})
    monkeypatch.setattr(lanes.charges, "sample_spread", lambda *a, **k: None)
    monkeypatch.setattr(lanes.market_data, "depth", lambda *a, **k: {})
    monkeypatch.setattr(lanes, "in_crypto_session", lambda *a, **k: True)
    monkeypatch.setattr(lanes, "_live_mark", lambda *a, **k: None)
    frame = pd.DataFrame(
        {
            "datetime": pd.date_range("2026-10-26 00:00", periods=3, freq="4h", tz="UTC"),
            "open": 80000.0, "high": 80500.0, "low": 79500.0, "close": 80000.0, "volume": 10.0,
        }
    )  # fmt: skip
    monkeypatch.setattr(lanes, "_closed_4h", lambda *a, **k: frame)
    fake = _FakeStrategy(signal_ts)
    monkeypatch.setitem(lanes._SIMPLE, "smc_retest_4h", lambda s: (fake, "4h", 160, object()))
    return journal


def test_lane_will_not_open_a_position_from_a_stale_signal(tmp_path, monkeypatch) -> None:
    journal = _lane_world(tmp_path, monkeypatch, signal_ts="2026-10-21 16:00:00+00:00")  # 5 days before the data
    events = lanes.scan_crypto_paper()
    smc = [e for e in events if e.get("strategy") == "smc_retest_4h"]
    assert smc and smc[0]["event"] == "wait" and "stale signal" in smc[0]["reason"]
    slot = journal.load_state().get("smc_retest_4h:BTCUSD") or {}
    assert not slot.get("position")  # no phantom position
    assert not (slot.get("strategy") or {}).get("position")  # and the strategy does not believe it holds one either
    assert journal.recent() == []


def test_the_same_lane_does_open_a_fresh_signal(tmp_path, monkeypatch) -> None:
    """Control: proves the test above fails for the right reason (staleness), not because nothing can open."""
    journal = _lane_world(tmp_path, monkeypatch, signal_ts="2026-10-26 04:00:00+00:00")
    events = lanes.scan_crypto_paper()
    smc = [e for e in events if e.get("strategy") == "smc_retest_4h"]
    assert smc and smc[0]["event"] == "enter"
    assert journal.load_state()["smc_retest_4h:BTCUSD"]["position"]["side"] == "long"
