"""In a subscriber's instance (TENANT_HOME set) the big shared market-data logs are read-only,
enforced in code: the dashboard feature toggles (ENABLE_MARKET_LOG / ENABLE_SPREAD_SAMPLING) must
not be able to turn them back on. Richard's own instance (SHARED_READ_ONLY False) is unchanged.

Writer tests run in-process on tmp paths; nothing here touches the real memory/ folder.
"""

from __future__ import annotations

import sys
import types
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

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



def _frame(tz, start=datetime(2026, 6, 3, 9, 15)):
    return pd.DataFrame(
        [
            {
                "datetime": (start + timedelta(minutes=5 * i)).replace(tzinfo=tz),
                "open": 100 + i,
                "high": 101 + i,
                "low": 99 + i,
                "close": 100.5 + i,
                "volume": 100,
            }
            for i in range(5)
        ]
    )


def test_candle_cache_writes_nothing_in_a_subscriber_instance(tmp_path, monkeypatch):
    from index_ai import candle_cache

    root = tmp_path / "candles"
    monkeypatch.setattr(candle_cache, "CACHE_ROOT", root)
    monkeypatch.setattr(candle_cache, "META_PATH", root / "meta.json")
    frame = _frame(ZoneInfo("Asia/Kolkata"))

    monkeypatch.setattr(candle_cache, "SHARED_READ_ONLY", True)
    assert candle_cache.save_session_day("NIFTY", "5", date(2026, 6, 3), frame) == 0
    candle_cache._touch_meta("NIFTY", "5", {"2026-06-03": 5})
    assert not root.exists()

    monkeypatch.setattr(candle_cache, "SHARED_READ_ONLY", False)  # control
    assert candle_cache.save_session_day("NIFTY", "5", date(2026, 6, 3), frame) == 5
    candle_cache._touch_meta("NIFTY", "5", {"2026-06-03": 5})
    assert (root / "meta.json").is_file()


def test_crypto_candle_cache_writes_nothing_in_a_subscriber_instance(tmp_path, monkeypatch):
    from crypto import candle_cache

    root = tmp_path / "crypto_candles"
    monkeypatch.setattr(candle_cache, "CACHE_ROOT", root)
    frame = _frame(timezone.utc)

    monkeypatch.setattr(candle_cache, "SHARED_READ_ONLY", True)
    assert candle_cache.save_days("BTCUSD", "5m", frame) == 0
    assert not root.exists()

    monkeypatch.setattr(candle_cache, "SHARED_READ_ONLY", False)  # control
    assert candle_cache.save_days("BTCUSD", "5m", frame) == 5
    assert root.exists()


def test_backup_refuses_in_a_subscriber_instance(monkeypatch):
    from index_ai import cloud_backup

    class _Boom(types.ModuleType):
        def client(self, *a, **k):
            pytest.fail("a subscriber instance must never open an S3 client")

    monkeypatch.setitem(sys.modules, "boto3", _Boom("boto3"))
    monkeypatch.setenv("ENABLE_S3_BACKUP", "true")
    monkeypatch.setenv("S3_BACKUP_BUCKET", "x")
    monkeypatch.setattr(cloud_backup, "SHARED_READ_ONLY", True)
    out = cloud_backup.run_backup()
    assert out["uploaded"] == 0 and "extra subscriber" in out["skipped"]


def test_outlook_refresh_refused_in_a_subscriber_instance(tmp_path, monkeypatch):
    from investing.api import router
    from investing.outlook import api as outlook_api
    from investing.outlook.store import Store

    st = Store(tmp_path / "api.sqlite")
    monkeypatch.setattr(outlook_api, "_store", lambda: st)
    monkeypatch.setattr(outlook_api, "_sources", lambda: [])
    monkeypatch.setattr(outlook_api, "_brain", lambda: (None, "rules"))
    monkeypatch.setattr(outlook_api, "SHARED_READ_ONLY", True)
    monkeypatch.setattr(outlook_api, "_beat", lambda: pytest.fail("no refresh in a subscriber"))
    app = FastAPI()
    app.include_router(router)
    client = TestClient(app)

    r = client.post("/api/investing/outlook/beat")
    assert r.status_code == 409
    assert r.json()["detail"] == "The market outlook is refreshed by the main instance only."
    assert client.get("/api/investing/outlook/health").status_code == 200  # reads stay open
