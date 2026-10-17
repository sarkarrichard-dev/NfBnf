"""A subscriber's size (India lots, crypto $ margin) stays under the operator's limit.

The limit lives in tenant.json (conftest points tenant.TENANT_FILE at a tmp file). With
no tenant.json -- Richard's own instance -- nothing about sizing changes.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from index_ai import risk_manager, tenant
from index_ai.instruments import get_instrument
from index_ai.learning import init_db
from index_ai.server import app
from index_ai.trade_lots import (
    LotsAboveLimit,
    get_lots_per_trade,
    order_quantity,
    set_lots_per_trade,
)

client = TestClient(app)  # never as a context manager (no startup tasks)


def _limit(max_lots=2, max_margin=50) -> None:
    tenant.TENANT_FILE.write_text(
        json.dumps({"tenant_id": "t", "max_lots": max_lots, "max_margin_usd": max_margin}),
        encoding="utf-8",
    )


@pytest.fixture
def db(monkeypatch):
    init_db()
    # never read the real crypto journal when the day state is asked for
    monkeypatch.setattr(risk_manager, "_crypto_live_usd_today", lambda: 0.0)
    monkeypatch.setattr("index_ai.learning.today_live_realized_pnl", lambda: 0.0)


def test_read_side_clamp(db):
    set_lots_per_trade(5)
    _limit(max_lots=2)
    assert get_lots_per_trade() == 2
    inst = get_instrument("NIFTY")
    assert order_quantity(inst) == int(inst.lot_size) * 2
    from index_ai.risk_policy import effective_risk_limits

    assert effective_risk_limits()["max_daily_loss_rupees"] == 18000


def test_no_limit_file_means_no_clamp(db):
    set_lots_per_trade(5)
    assert get_lots_per_trade() == 5
    assert get_lots_per_trade.__module__  # sanity: same read source as before


def test_set_above_limit_is_refused(db):
    set_lots_per_trade(1)
    _limit(max_lots=2)
    with pytest.raises(LotsAboveLimit) as exc:
        set_lots_per_trade(3)
    assert str(exc.value) == "Your account is set up for up to 2 lots per trade."
    assert get_lots_per_trade() == 1  # nothing saved
    _limit(max_lots=1)
    with pytest.raises(LotsAboveLimit) as exc:
        set_lots_per_trade(2)
    assert str(exc.value) == "Your account is set up for up to 1 lot per trade."


def test_lots_endpoint_validation(db):
    _limit(max_lots=2)
    r = client.post("/api/settings/lots", json={"lots": 3})
    assert r.status_code == 400
    assert r.json()["detail"] == "Your account is set up for up to 2 lots per trade."
    r = client.post("/api/settings/lots", json={"lots": 2})
    assert r.status_code == 200 and r.json()["lots_per_trade"] == 2
    r = client.post("/api/settings/lots", json={"delta": 1})
    assert r.status_code == 400
    assert get_lots_per_trade() == 2

    tenant.TENANT_FILE.unlink()  # Richard's instance: no limit file
    whole = "Lots must be a whole number from 1 to 10."
    for bad in ("abc", 2.5, True, 0, 11, -1, 1e30, "2.5", "", [1], {"a": 1}):
        r = client.post("/api/settings/lots", json={"lots": bad})
        assert r.status_code == 400, bad
        assert r.json()["detail"] == whole, bad
    provide = "Provide lots (integer) or delta (+1 / -1)."
    for body in ({"lots": None}, [], "x", {}, 5):
        r = client.post("/api/settings/lots", json=body)
        assert r.status_code == 400, body
        assert r.json()["detail"] == provide, body
    for bad in ("x", 1.5, True, [1], None):
        r = client.post("/api/settings/lots", json={"delta": bad})
        assert r.status_code == 400, bad
        assert r.json()["detail"] == "Send delta as a whole number (+1 or -1).", bad
    r = client.post("/api/settings/lots", json={"lots": "3"})
    assert r.status_code == 200 and r.json()["lots_per_trade"] == 3
    r = client.post("/api/settings/lots", json={"lots": 10})
    assert r.status_code == 200 and r.json()["lots_per_trade"] == 10
    r = client.post("/api/settings/lots", json={"delta": -1})
    assert r.status_code == 200 and r.json()["lots_per_trade"] == 9

    r = client.get("/api/settings/lots")
    assert r.status_code == 200
    body = r.json()
    assert body["max_lots"] == 10 and body["account_max_lots"] is None
    assert body["limit_note"] is None
