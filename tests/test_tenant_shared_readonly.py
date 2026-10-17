"""In a subscriber's instance (TENANT_HOME set) the big shared market-data logs are read-only,
enforced in code: the dashboard feature toggles (ENABLE_MARKET_LOG / ENABLE_SPREAD_SAMPLING) must
not be able to turn them back on. Richard's own instance (SHARED_READ_ONLY False) is unchanged.

Writer tests run in-process on tmp paths; nothing here touches the real memory/ folder.
"""

from __future__ import annotations


from _tenant_worker import run

from index_ai import daily_ops, market_log

_BOOK = {"bids": [{"price": 100.0}], "asks": [{"price": 100.4}]}


def test_market_log_records_nothing_in_a_subscriber_instance(tmp_path, monkeypatch):
    from index_ai import scanner

    monkeypatch.setattr(market_log, "DB_PATH", tmp_path / "m.sqlite")
    monkeypatch.setenv("ENABLE_MARKET_LOG", "true")
    monkeypatch.setattr(market_log, "SHARED_READ_ONLY", True)
    monkeypatch.setattr(market_log, "in_background", lambda fn, *a, **k: fn(*a, **k))
    assert market_log.enabled() is False

    market_log.record_observation("NIFTY", spot=1.0)
    scanner._log("executed", instrument="NIFTY", trade_id=1)
    assert market_log.record_tick_batch([{"security_id": 1, "type": "ticker", "ltp": 1.0}]) == 0
    assert market_log.record_chain_snapshot("NIFTY", None, 1.0, {"data": {"oc": {}}}) == 0

    s = market_log.stats()
    assert s["observations"] == 0 and s["decisions"] == 0 and s["ticks"] == 0

    # control: Richard's instance records exactly as before
    monkeypatch.setattr(market_log, "SHARED_READ_ONLY", False)
    assert market_log.enabled() is True
    market_log.record_observation("NIFTY", spot=1.0)
    assert market_log.stats()["observations"] == 1


def test_spread_sampling_off_in_a_subscriber_instance(monkeypatch):
    monkeypatch.setenv("ENABLE_SPREAD_SAMPLING", "true")
    monkeypatch.setattr(daily_ops, "SHARED_READ_ONLY", True)
    assert daily_ops.sample_spreads_enabled() is False
    monkeypatch.setattr(daily_ops, "SHARED_READ_ONLY", False)
    assert daily_ops.sample_spreads_enabled() is True


def test_crypto_samples_not_written_in_a_subscriber_instance(tmp_path, monkeypatch):
    from crypto import charges

    spread, funding = tmp_path / "spread.jsonl", tmp_path / "funding.jsonl"
    monkeypatch.setattr(charges, "_SAMPLES_PATH", spread)
    monkeypatch.setattr(charges, "_FUNDING_SAMPLES_PATH", funding)
    monkeypatch.setattr(charges, "CRYPTO_SHARED", tmp_path)

    monkeypatch.setattr(charges, "SHARED_READ_ONLY", True)
    charges.sample_spread("BTCUSD", _BOOK)
    charges.sample_funding_rate("BTCUSD", 0.01)
    assert not spread.exists() and not funding.exists()

    monkeypatch.setattr(charges, "SHARED_READ_ONLY", False)
    charges.sample_spread("BTCUSD", _BOOK)
    charges.sample_funding_rate("BTCUSD", 0.01)
    assert len(spread.read_text(encoding="utf-8").splitlines()) == 1
    assert len(funding.read_text(encoding="utf-8").splitlines()) == 1


def test_subscriber_instance_cannot_turn_the_recorders_back_on(tmp_path):
    home = tmp_path / "t2"
    home.mkdir()
    r = run(
        home,
        """
        from index_ai import daily_ops, market_log
        from crypto import charges
        result = {
            "log": market_log.enabled(),
            "spreads": daily_ops.sample_spreads_enabled(),
            "crypto_ro": charges.SHARED_READ_ONLY,
        }
        """,
        ENABLE_MARKET_LOG="true",
        ENABLE_SPREAD_SAMPLING="true",
    )
    assert r == {"log": False, "spreads": False, "crypto_ro": True}

    # control: with no TENANT_HOME (Richard's instance) the same toggles record as today
    r = run(
        None,
        """
        from index_ai import daily_ops, market_log
        result = {"log": market_log.enabled(), "spreads": daily_ops.sample_spreads_enabled()}
        """,
        ENABLE_MARKET_LOG="true",
        ENABLE_SPREAD_SAMPLING="true",
    )
    assert r == {"log": True, "spreads": True}

