"""The tightened / stopped day is shown to the subscriber in plain words (D-05, ISOL-04).

The words come from the risk manager's own numbers; nothing here changes how the risk
manager decides. conftest points the database and tenant files at tmp_path.
"""

from __future__ import annotations

import pytest

from index_ai import risk_manager, tenant


@pytest.fixture
def day(monkeypatch):
    """day(lots, india_pnl): set the configured lots and today's live India P&L (rupees)."""
    from index_ai.learning import init_db
    from index_ai.trade_lots import set_lots_per_trade

    init_db()
    monkeypatch.setenv("CRYPTO_USDINR", "88")
    # never read the real crypto journal
    monkeypatch.setattr(risk_manager, "_crypto_live_usd_today", lambda: 0.0)

    def _set(lots: int, india_pnl: float = 0.0):
        set_lots_per_trade(lots)
        monkeypatch.setattr("index_ai.learning.today_live_realized_pnl", lambda: india_pnl)

    return _set


# (configured lots, India P&L today, expected level)
CASES = [
    (3, 0, "normal"),
    (3, -14_000, "tightened"),
    (1, -5_000, "tightened"),
    (3, -27_000, "stopped"),
]


def test_normal_day_has_no_notice(day):
    day(3, 0)
    n = tenant.exposure_notice()
    assert n["level"] == "normal"
    assert n["headline"] is None and n["detail"] is None
    assert n["configured_lots"] == 3 and n["effective_lots"] == 3
    assert not [x for x in tenant.status()["notices"] if x["level"] in ("tightened", "stopped")]


def test_tightened_day_is_shown_plainly(day):
    day(3, -14_000)
    n = tenant.exposure_notice()
    assert n["level"] == "tightened"
    assert n["headline"] == "New India trades are 1 lot today instead of 3."
    for piece in ("₹14,000", "₹27,000", "more than half", "tomorrow"):
        assert piece in n["detail"]
    assert n["configured_lots"] == 3 and n["effective_lots"] == 1
    assert n["lost_rupees"] == 14_000.0 and n["limit_rupees"] == 27_000.0
    assert n["used_pct"] == 51.9
    shown = [x for x in tenant.status()["notices"] if x["level"] == "tightened"]
    assert shown == [{"level": "tightened", "headline": n["headline"], "detail": n["detail"]}]


def test_tightened_at_one_lot_does_not_claim_a_cut(day):
    day(1, -5_000)
    n = tenant.exposure_notice()
    assert n["level"] == "tightened"
    assert n["headline"] == "More than half of today's safety limit is used."
    assert "already at the smallest size" in n["detail"]
    assert n["effective_lots"] == 1
    assert "instead of" not in n["headline"] and "instead of" not in n["detail"]


def test_stopped_day_is_shown_as_stopped(day):
    day(3, -27_000)
    n = tenant.exposure_notice()
    assert n["level"] == "stopped"
    assert n["headline"] == "New trades are stopped for today."
    for piece in ("keep their stops", "close them yourself", "tomorrow"):
        assert piece in n["detail"]
    assert [x for x in tenant.status()["notices"] if x["level"] == "stopped"]


@pytest.mark.parametrize("lots,pnl,level", CASES)
def test_effective_lots_match_the_order_path(day, lots, pnl, level):
    day(lots, pnl)
    n = tenant.exposure_notice()
    assert n["level"] == level
    assert n["effective_lots"] == risk_manager.india_lots(lots)


def test_read_failure_never_raises(day, monkeypatch):
    day(3, -14_000)

    def boom():
        raise RuntimeError("db locked")

    monkeypatch.setattr(risk_manager, "account_day", boom)
    n = tenant.exposure_notice()
    assert n["level"] == "normal"
    assert n["headline"] is None and n["detail"] is None
    for key in ("configured_lots", "effective_lots", "lost_rupees", "limit_rupees", "used_pct"):
        assert n[key] is None
    assert tenant.status()["exposure"]["level"] == "normal"


@pytest.mark.parametrize("lots,pnl,level", CASES)
def test_no_jargon_in_any_notice(day, lots, pnl, level):
    day(lots, pnl)
    n = tenant.exposure_notice()
    text = f"{n['headline'] or ''} {n['detail'] or ''}"
    assert "TIGHTENED" not in text and "STOPPED" not in text
    low = text.lower()
    for word in ("kill switch", "ceiling", "budget", "tenant"):
        assert word not in low


def test_status_route_carries_exposure(day):
    from fastapi.testclient import TestClient

    from index_ai.server import app

    day(3, -14_000)
    body = TestClient(app).get("/api/tenant/status").json()
    assert body["exposure"]["level"] == "tightened"
    assert any(x["level"] == "tightened" for x in body["notices"])
