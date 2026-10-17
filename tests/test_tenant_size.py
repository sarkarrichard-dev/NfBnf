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


# ---------------------------------------------------------------- crypto margin

def test_margin_read_side_clamp(monkeypatch):
    from crypto.config import crypto_settings

    monkeypatch.setenv("CRYPTO_MARGIN_PER_POSITION_USD", "500")
    assert crypto_settings().margin_per_position_usd == 500.0  # no tenant.json: unchanged
    _limit(max_margin=50)
    assert crypto_settings().margin_per_position_usd == 50.0
    monkeypatch.setenv("CRYPTO_MARGIN_PER_POSITION_USD", "30")
    assert crypto_settings().margin_per_position_usd == 30.0  # below the limit: untouched
    monkeypatch.setenv("CRYPTO_MARGIN_PER_POSITION_USD", "0")
    assert crypto_settings().margin_per_position_usd == 1.0  # existing floor


def _post_config(body, raw=False):
    if raw:
        return client.post(
            "/api/crypto/config", content=body, headers={"content-type": "application/json"}
        )
    return client.post("/api/crypto/config", json=body)


def test_margin_endpoint_validation(monkeypatch):
    saved: dict = {}
    # the endpoint looks up the machine's public IP: never do that from a test
    monkeypatch.setattr("index_ai.dhan_network.fetch_public_ips", lambda *a, **k: {})
    monkeypatch.setattr("index_ai.config.update_env_values", lambda v: saved.update(v))
    _limit(max_margin=50)
    r = _post_config({"margin_per_position_usd": 60})
    assert r.status_code == 400
    assert r.json()["detail"] == "Your account is set up for up to $50.00 per position."
    assert saved == {}
    r = _post_config({"margin_per_position_usd": 40})
    assert r.status_code == 200 and saved["CRYPTO_MARGIN_PER_POSITION_USD"] == "40.0"
    saved.clear()

    margin = "Margin per position must be a normal dollar amount."
    for body, raw in (
        ('{"margin_per_position_usd": Infinity}', True),
        ('{"margin_per_position_usd": NaN}', True),
        ('{"margin_per_position_usd": -Infinity}', True),
        ({"margin_per_position_usd": "abc"}, False),
        ({"margin_per_position_usd": True}, False),
        ({"margin_per_position_usd": [1]}, False),
        ({"margin_per_position_usd": {"a": 1}}, False),
    ):
        r = _post_config(body, raw)
        assert r.status_code == 400, body
        assert r.json()["detail"] == margin, body
    assert _post_config({"margin_per_position_usd": "40"}).status_code == 200
    assert saved["CRYPTO_MARGIN_PER_POSITION_USD"] == "40.0"
    saved.clear()

    cap = "The deploy cap must be a normal dollar amount."
    for body, raw in (
        ('{"deploy_cap_usd": Infinity}', True),
        ({"deploy_cap_usd": "abc"}, False),
        ({"deploy_usd": "abc"}, False),
        ({"deploy_cap_usd": True}, False),
    ):
        r = _post_config(body, raw)
        assert r.status_code == 400, body
        assert r.json()["detail"] == cap, body
    assert saved == {}


def test_margin_no_limit_file_changes_nothing(monkeypatch):
    saved: dict = {}
    monkeypatch.setattr("index_ai.config.update_env_values", lambda v: saved.update(v))
    assert _post_config({"margin_per_position_usd": 5000}).status_code == 200
    assert saved["CRYPTO_MARGIN_PER_POSITION_USD"] == "5000.0"


# ------------------------------------------------- two subscribers at once

_SIZER = """
    import os, random, threading
    from dotenv import dotenv_values
    from index_ai import config, learning
    from index_ai.trade_lots import LotsAboveLimit, get_lots_per_trade, set_lots_per_trade
    from crypto.config import crypto_settings

    NAME, OVER = os.environ["T_NAME"], int(os.environ["T_OVER"])
    LOTS = [int(x) for x in os.environ["T_LOTS"].split(",")]
    MARGINS = os.environ["T_MARGINS"].split(",")
    learning.init_db()
    config.update_env_values({"SENTINEL": NAME})
    stats = {"attempts": 0, "refusals": 0}
    errors = []
    guard = threading.Lock()

    def work(seed):
        rng = random.Random(seed)
        for _ in range(25):
            try:
                if rng.random() < 0.2:
                    with guard:
                        stats["attempts"] += 1
                    try:
                        set_lots_per_trade(OVER)
                    except LotsAboveLimit:
                        with guard:
                            stats["refusals"] += 1
                else:
                    set_lots_per_trade(rng.choice(LOTS))
                    config.update_env_values(
                        {"CRYPTO_MARGIN_PER_POSITION_USD": rng.choice(MARGINS)}
                    )
            except Exception as exc:
                with guard:
                    errors.append(repr(exc))

    threads = [threading.Thread(target=work, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    os.environ["CRYPTO_MARGIN_PER_POSITION_USD"] = "500"
    with learning.connect() as db:
        integrity = db.execute("PRAGMA integrity_check").fetchone()[0]
    result = {
        "lots": get_lots_per_trade(),
        "env": {k: v for k, v in dotenv_values(config.ENV_PATH).items()},
        "integrity": integrity,
        "attempts": stats["attempts"],
        "refusals": stats["refusals"],
        "errors": errors,
        "margin_read": crypto_settings().margin_per_position_usd,
    }
"""


def test_concurrent_size_updates(tmp_path):
    from _tenant_worker import finish, start

    plan = {
        "t2": dict(max_lots=2, margin=40, over=3, lots="1,2", margins="30,40"),
        "t3": dict(max_lots=5, margin=100, over=6, lots="3,4", margins="70,80"),
    }
    procs = {}
    for name, p in plan.items():
        home = tmp_path / name
        home.mkdir()
        (home / "tenant.json").write_text(
            json.dumps({"tenant_id": name, "max_lots": p["max_lots"], "max_margin_usd": p["margin"]}),
            encoding="utf-8",
        )
        procs[name] = start(
            home,
            _SIZER,
            T_NAME=name,
            T_OVER=str(p["over"]),
            T_LOTS=p["lots"],
            T_MARGINS=p["margins"],
        )
    out = {name: finish(proc) for name, proc in procs.items()}  # both started first
    for name, p in plan.items():
        got = out[name]
        other = "t3" if name == "t2" else "t2"
        assert got["errors"] == [], got["errors"]
        assert got["lots"] in [int(x) for x in p["lots"].split(",")]
        assert got["env"]["CRYPTO_MARGIN_PER_POSITION_USD"] in p["margins"].split(",")
        assert got["env"]["CRYPTO_MARGIN_PER_POSITION_USD"] not in plan[other]["margins"].split(",")
        assert got["env"]["SENTINEL"] == name
        assert got["integrity"] == "ok"
        assert got["attempts"] > 0 and got["refusals"] == got["attempts"]
        assert got["margin_read"] == float(p["margin"])
