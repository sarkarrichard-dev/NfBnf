"""The PEMA / pivot features and candidate rules used by scripts/lab_pema_pivot.py.

The point of these tests is the part that silently ruins a backtest: look-ahead. A feature read at a
snapshot may only use bars that were already fully closed, and the pivots only the previous day.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from index_ai import strategy_lab as L
from scripts import lab_pema_pivot as P


def _m1(start="2026-10-14 09:15", minutes=20, base=100.0, step=0.0) -> pd.DataFrame:
    idx = pd.date_range(start, periods=minutes, freq="1min")
    close = base + step * np.arange(minutes)
    return pd.DataFrame(
        {
            "datetime": idx,
            "open": close,
            "high": close + 0.5,
            "low": close - 0.5,
            "close": close,
            "volume": 1.0,
        }
    )


def test_importing_the_script_adds_nothing_to_the_lab_beyond_its_own_forward_candidate() -> None:
    assert {n for n in L.CANDIDATES if n.startswith("x_")} == {"x_sell_pivot_agree"}


def test_five_minute_bars_align_on_0915_and_aggregate_ohlc() -> None:
    bars = P.bars_5m(_m1(minutes=20, step=1.0))  # 09:15..09:34 -> four bars
    assert len(bars) == 4
    assert [t.strftime("%H:%M") for t in bars["end"]] == ["09:20", "09:25", "09:30", "09:35"]
    first = bars.iloc[0]
    assert first["open"] == 100.0 and first["close"] == 104.0  # first/last of 09:15-09:19
    assert first["high"] == 104.5 and first["low"] == 99.5


def test_a_snapshot_never_sees_a_bar_that_has_not_closed() -> None:
    bars = P.bars_5m(_m1(minutes=20))
    ends = P.end_seconds(bars)
    series = np.array([10, 20, 30, 40])
    assert P.value_at(ends, series, "2026-10-14T09:19:59+05:30") == 0  # nothing closed yet
    assert P.value_at(ends, series, "2026-10-14T09:20:00+05:30") == 10  # first bar closes at 09:20
    assert P.value_at(ends, series, "2026-10-14T09:24:59+05:30") == 10  # second bar still forming
    assert P.value_at(ends, series, "2026-10-14T09:25:00+05:30") == 20


def test_ribbon_is_bullish_in_a_steady_rise_bearish_in_a_fall_and_flat_otherwise() -> None:
    up = P.bars_5m(_m1(minutes=500, step=0.5))
    down = P.bars_5m(_m1(minutes=500, base=500.0, step=-0.5))
    flat = P.bars_5m(_m1(minutes=500))
    for name, (f, m, s, lb) in P.PEMA_FLAVOURS.items():
        assert P.pema_dir_series(up, f, m, s, lb)[-1] == 1, name
        assert P.pema_dir_series(down, f, m, s, lb)[-1] == -1, name
        assert P.pema_dir_series(flat, f, m, s, lb)[-1] == 0, name


def test_the_ribbon_is_neutral_until_it_has_warmed_up() -> None:
    up = P.bars_5m(_m1(minutes=500, step=0.5))
    out = P.pema_dir_series(up, 13, 21, 34, 1)
    assert not out[:35].any()


def test_a_later_price_cannot_change_an_earlier_reading() -> None:
    """Causality: appending future bars leaves every earlier value untouched."""
    full = P.bars_5m(_m1(minutes=500, step=0.3))
    cut = full.iloc[:60]
    a = P.pema_dir_series(cut, 13, 21, 34, 1)
    b = P.pema_dir_series(full, 13, 21, 34, 1)[:60]
    assert (a == b).all()


def test_pivots_come_from_the_previous_day_and_split_into_three_zones() -> None:
    prev = pd.DataFrame({"high": [120.0], "low": [90.0], "close": [95.0]})
    lv = P.pivot_levels(prev)  # PP 101.67, BC 98.33, TC 105
    assert round(lv["pp"], 2) == 101.67 and round(lv["bc"], 2) == 98.33 and lv["tc"] == 105.0
    assert P.pivot_dir(106.0, lv) == 1  # above the CPR and the pivot
    assert P.pivot_dir(97.0, lv) == -1  # below both
    assert P.pivot_dir(100.0, lv) == 0  # inside the CPR
    assert P.pivot_dir(106.0, None) == 0  # no levels, no opinion
    assert P.pivot_levels(prev.iloc[0:0]) is None


# ---------------------------------------------------------------- candidate rules


def _sig(bias: str, **feats) -> dict:
    return {"bias": bias, "votes": {}, **feats}


def test_agree_rule_needs_every_listed_feature_to_match_the_bias() -> None:
    rule = P.keep_if_agree(lambda s: L._bias(s), ("pemaA", "pivot"))
    assert rule(_sig("BULLISH", pemaA=1, pivot=1)) == 1
    assert rule(_sig("BULLISH", pemaA=1, pivot=0)) == 0  # neutral is not agreement
    assert rule(_sig("BEARISH", pemaA=-1, pivot=-1)) == -1
    assert rule(_sig("NEUTRAL", pemaA=1, pivot=1)) == 0  # no OI bias, no trade


def test_veto_rule_blocks_only_an_opposing_feature() -> None:
    rule = P.keep_unless_opposed(lambda s: L._bias(s), ("pemaA", "pivot"))
    assert rule(_sig("BULLISH", pemaA=0, pivot=0)) == 1  # neutral features let it through
    assert rule(_sig("BULLISH", pemaA=1, pivot=0)) == 1
    assert rule(_sig("BULLISH", pemaA=-1, pivot=0)) == 0
    assert rule(_sig("BULLISH", pemaA=1, pivot=-1)) == 0


def test_standalone_rule_needs_the_two_features_to_agree_with_each_other() -> None:
    rule = P.standalone("pemaA", "pivot")
    assert rule(_sig("BULLISH", pemaA=1, pivot=1)) == 1
    assert rule(_sig("BULLISH", pemaA=-1, pivot=-1)) == -1
    assert rule(_sig("BULLISH", pemaA=1, pivot=-1)) == 0
    assert rule(_sig("BULLISH", pemaA=0, pivot=0)) == 0


def test_candidate_set_covers_both_lanes_and_both_ribbons() -> None:
    c = P.build_candidates()
    lanes = {name: lane for name, (lane, _r, _d) in c.items()}
    assert {"x_sell_pivot_agree", "x_sell_pemaA_veto", "x_buy_pemaB+pivot_agree"} <= set(c)
    assert lanes["x_sell_pivot_agree"] == "sell" and lanes["x_buy_pivot_agree"] == "buy"
    assert lanes["x_alone_sell_pemaA+pivot"] == "sell" and lanes["x_alone_buy_pemaB+pivot"] == "buy"
    assert (
        len(c) == 5 * 3 + 4
    )  # 5 feature sets x (sell agree, sell veto, buy agree) + 4 stand-alone
