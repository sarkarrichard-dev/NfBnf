"""Tick-driven Rs 3,000 stop (Richard, 2026-10-24).

The option legs of open trades are streamed on the live websocket. When the loss worked out from
those ticks reaches the per-lot limit, the scanner TRIGGERS its normal check (which re-prices over
REST and closes through the usual path). These tests cover the parts that can be proven without
the market: subscribing, keeping option ticks out of the tick log, and the trigger logic.
"""

from __future__ import annotations

import asyncio
import json
import struct

import websockets

from _fake_brokers import FakeDhanFeed
from index_ai import scanner, tick_feed
from index_ai.instruments import get_instrument
from index_ai.tick_feed import CODE_TICKER

LOT = get_instrument("NIFTY").lot_size
LIMIT = 3000.0
STEP = LIMIT / LOT  # option points a one-lot position can lose before it hits Rs 3,000


def _tick(sec: int, ltp: float, segment: int = 2) -> bytes:
    return struct.pack("<BHBI", CODE_TICKER, 16, segment, sec) + struct.pack("<fI", ltp, 1756400000)


def _clean_feed_state(monkeypatch):
    monkeypatch.setattr(tick_feed, "_wanted", {})
    monkeypatch.setattr(tick_feed, "_to_send", [])
    monkeypatch.setattr(tick_feed, "_watched_codes", set())
    monkeypatch.setattr(tick_feed, "_state", tick_feed.FeedState())
    monkeypatch.setattr(tick_feed, "feed_instruments", lambda: ["NIFTY"])


# ----------------------------------------------------------------------- the feed


def test_request_subscribe_remembers_dedupes_and_marks_the_leg_as_watched(monkeypatch) -> None:
    _clean_feed_state(monkeypatch)
    assert tick_feed.request_subscribe("NSE_FNO", [50001, 50002]) == 2
    assert tick_feed.request_subscribe("NSE_FNO", [50002, 50003]) == 1  # 50002 already asked for
    assert tick_feed.is_watched({"exchange_segment": 2, "security_id": 50001})
    assert not tick_feed.is_watched(
        {"exchange_segment": 0, "security_id": 50001}
    )  # same id, index segment
    assert not tick_feed.is_watched({"exchange_segment": 2, "security_id": 99})


def _flushed_rows(monkeypatch):
    rows_seen: list[dict] = []
    import index_ai.market_log as market_log

    def recorder(rows, sec_map):
        rows_seen.extend(rows)
        return len(rows)

    monkeypatch.setattr(market_log, "record_tick_batch", recorder)
    return rows_seen


def test_legs_are_subscribed_on_connect_and_while_connected_and_never_logged(monkeypatch) -> None:
    _clean_feed_state(monkeypatch)
    rows_seen = _flushed_rows(monkeypatch)
    tick_feed.request_subscribe("NSE_FNO", [50001])  # asked for before the connection exists

    stop = asyncio.Event()
    sessions = [
        [
            _tick(13, 24000.0, segment=0),  # an index tick: logged
            lambda: tick_feed.request_subscribe("NSE_FNO", [50002]),  # a trade opens mid-session
            _tick(50001, 101.5),  # an option-leg tick: NOT logged
            _tick(13, 24001.0, segment=0),
            stop.set,
        ]
    ]
    fake = FakeDhanFeed(sessions)
    monkeypatch.setattr(websockets, "connect", fake.connect)

    asyncio.run(tick_feed.run_feed("tok", "cid", stop=stop))

    asked = [
        (i["ExchangeSegment"], i["SecurityId"])
        for m in fake.connections[0].sent
        for i in json.loads(m)["InstrumentList"]
    ]
    assert ("NSE_FNO", "50001") in asked  # on connect
    assert ("NSE_FNO", "50002") in asked  # while connected
    assert [r["security_id"] for r in rows_seen] == [13, 13]  # option ticks stayed out of the log


def test_a_reconnect_asks_for_the_open_legs_again(monkeypatch) -> None:
    _clean_feed_state(monkeypatch)
    _flushed_rows(monkeypatch)
    tick_feed.request_subscribe("NSE_FNO", [50001])

    stop = asyncio.Event()
    sessions = [
        [websockets.exceptions.ConnectionClosedError(None, None)],
        [stop.set],
    ]
    fake = FakeDhanFeed(sessions)
    monkeypatch.setattr(websockets, "connect", fake.connect)
    monkeypatch.setattr(asyncio, "sleep", _instant_sleep(asyncio.sleep))

    asyncio.run(tick_feed.run_feed("tok", "cid", stop=stop))

    assert len(fake.connections) == 2
    for conn in fake.connections:
        asked = [i["SecurityId"] for m in conn.sent for i in json.loads(m)["InstrumentList"]]
        assert "50001" in asked


def _instant_sleep(real):
    async def fast(delay, *a, **k):
        return await real(0)

    return fast


def test_status_reports_how_many_option_legs_are_being_watched(monkeypatch) -> None:
    _clean_feed_state(monkeypatch)
    assert tick_feed.status()["watched_legs"] == 0
    tick_feed.request_subscribe("NSE_FNO", [50001, 50002])
    tick_feed.request_subscribe("BSE_FNO", [70001])
    assert tick_feed.status()["watched_legs"] == 3


# ----------------------------------------------------------------------- the scanner trigger


def _buy(trade_id="b1", sid=50001, entry=100.0, lots=1):
    return {
        "id": trade_id,
        "instrument": "NIFTY",
        "action": "BUY_CALL",
        "option": {
            "transaction_type": "BUY",
            "security_id": sid,
            "segment": "NSE_FNO",
            "ltp": entry,
            "entry_ltp": entry,
            "quantity": LOT * lots,
        },
    }


def _spread(trade_id="s1"):
    def leg(tx, sid, entry):
        return {
            "transaction_type": tx,
            "option_type": "PUT",
            "security_id": sid,
            "segment": "NSE_FNO",
            "ltp": entry,
            "entry_ltp": entry,
            "quantity": LOT,
        }

    return {
        "id": trade_id,
        "instrument": "NIFTY",
        "action": "SELL_BULL_PUT_SPREAD",
        "option": {"quantity": LOT, "legs": [leg("SELL", 60001, 100.0), leg("BUY", 60002, 60.0)]},
    }


def _watch(monkeypatch, trades):
    """Fresh watch state, a recorder in place of the real check, and a recorder in place of the feed."""
    for name in ("_loss_watch", "_leg_trades", "_leg_px"):
        monkeypatch.setattr(scanner, name, {})
    fired: list[int] = []
    monkeypatch.setattr(scanner, "_trigger_tick_check", lambda: fired.append(1))
    asked: list[tuple] = []
    monkeypatch.setattr(
        tick_feed, "request_subscribe", lambda seg, ids: asked.append((seg, list(ids)))
    )
    scanner._refresh_loss_watch(trades)
    return fired, asked


def _pkt(sid, px, segment=2):
    return {"type": "ticker", "exchange_segment": segment, "security_id": sid, "ltp": px}


def test_the_watch_subscribes_every_open_leg_with_the_right_segment(monkeypatch) -> None:
    _fired, asked = _watch(monkeypatch, [_buy(), _spread()])
    assert {seg for seg, _ids in asked} == {"NSE_FNO"}
    assert sorted(i for _seg, ids in asked for i in ids) == [50001, 60001, 60002]


def test_a_buy_triggers_the_check_when_its_tick_loss_reaches_the_limit(monkeypatch) -> None:
    fired, _ = _watch(monkeypatch, [_buy(entry=100.0)])
    scanner.on_index_tick(_pkt(50001, 100.0 - STEP + 0.5))  # still inside the limit
    assert fired == []
    scanner.on_index_tick(_pkt(50001, 100.0 - STEP - 0.01))  # just past Rs 3,000
    assert fired == [1]


def test_a_gain_or_a_small_loss_never_triggers(monkeypatch) -> None:
    fired, _ = _watch(monkeypatch, [_buy(entry=100.0)])
    for px in (130.0, 100.0, 90.0):
        scanner.on_index_tick(_pkt(50001, px))
    assert fired == []


def test_it_does_not_hammer_the_broker_while_the_trade_stays_breached(monkeypatch) -> None:
    fired, _ = _watch(monkeypatch, [_buy(entry=100.0)])
    for _ in range(50):
        scanner.on_index_tick(_pkt(50001, 100.0 - STEP - 5))
    assert fired == [1]  # one triggered check, then the 3-second cooldown


def test_a_spread_needs_both_legs_priced_and_counts_a_short_leg_rising_as_a_loss(
    monkeypatch,
) -> None:
    fired, _ = _watch(monkeypatch, [_spread()])
    scanner.on_index_tick(
        _pkt(60001, 100.0 + STEP + 1)
    )  # short leg up a lot, long leg not seen yet
    assert fired == []
    scanner.on_index_tick(_pkt(60002, 60.0))  # long leg unchanged -> loss = short leg's rise
    assert fired == [1]


def test_a_long_leg_gaining_offsets_a_short_leg_rising(monkeypatch) -> None:
    fired, _ = _watch(monkeypatch, [_spread()])
    scanner.on_index_tick(_pkt(60001, 100.0 + STEP + 1))
    scanner.on_index_tick(_pkt(60002, 60.0 + STEP + 1))  # the hedge pays for it
    assert fired == []


def test_two_lots_double_the_rupee_limit_but_trip_at_the_same_price_move(monkeypatch) -> None:
    fired, _ = _watch(monkeypatch, [_buy(lots=2)])
    assert scanner._loss_watch["b1"]["limit"] == 2 * LIMIT  # Rs 6,000 for two lots
    scanner.on_index_tick(_pkt(50001, 100.0 - STEP + 0.5))  # exposure doubled too: same move, same verdict
    assert fired == []
    scanner.on_index_tick(_pkt(50001, 100.0 - STEP - 0.5))
    assert fired == [1]


def test_an_index_tick_with_the_same_id_is_not_mistaken_for_a_leg(monkeypatch) -> None:
    fired, _ = _watch(monkeypatch, [_buy(sid=13, entry=100.0)])  # same number as the NIFTY index id
    scanner.on_index_tick(_pkt(13, 5.0, segment=0))  # the index, segment 0
    assert fired == []


def test_closed_trades_leave_the_watch(monkeypatch) -> None:
    fired, _ = _watch(monkeypatch, [_buy()])
    scanner._refresh_loss_watch([])  # the trade closed
    scanner.on_index_tick(_pkt(50001, 1.0))
    assert fired == [] and scanner._loss_watch == {} and scanner._leg_trades == {}


def test_a_trade_with_missing_price_data_is_skipped_not_guessed(monkeypatch) -> None:
    bad = _buy()
    bad["option"].pop("ltp")
    bad["option"].pop("entry_ltp")
    fired, asked = _watch(monkeypatch, [bad])
    assert scanner._loss_watch == {} and asked == []
