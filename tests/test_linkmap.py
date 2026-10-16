"""Link map: seed integrity, propagation direction, price-check maths, API shape."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from investing.api import router
from investing.linkmap import graph, validate


@pytest.fixture(scope="module")
def g():
    return graph.load()


def test_seed_is_consistent(g):
    assert graph.check(g) == []
    assert len(g.nodes) > 100 and len(g.links) > 50 and len(g.effects) > 100


def test_parse_rejects_bad_sign():
    with pytest.raises(ValueError, match="line 1"):
        graph.parse("L A > B | x | 2 | k | n")


def test_company_supplier_rises_with_customer(g):
    rows = {r["symbol"]: r for r in graph.company_impact(g, "MARUTI")["impact"]}
    assert rows["MOTHERSON"]["direction"] == "up"
    assert rows["MOTHERSON"]["score"] > rows["MRF"]["score"] > 0
    assert rows["MOTHERSON"]["hops"] == 1


def test_second_hop_is_weaker_than_first(g):
    rows = {r["symbol"]: r for r in graph.company_impact(g, "BAJAJ-AUTO", hops=2)["impact"]}
    assert rows["ENDURANCE"]["hops"] == 1
    # Bajaj Auto -> Bajaj Finserv -> Bajaj Finance
    assert rows["BAJFINANCE"]["hops"] == 2
    assert 0 < rows["BAJFINANCE"]["score"] < rows["BAJAJFINSV"]["score"]


def test_sector_rally_signs(g):
    out = graph.sector_impact(g, "Oil & Gas - Upstream")
    rows = {r["symbol"]: r for r in out["impact"]}
    assert rows["INDIGO"]["direction"] == "down"
    assert rows["ASIANPAINT"]["direction"] == "down"
    assert "ONGC" not in rows  # members are listed separately, not as "impacted"
    assert {m["symbol"] for m in out["members"]} >= {"ONGC", "OIL"}


def test_driver_and_its_mirror_flip(g):
    up = {r["symbol"]: r["score"] for r in graph.driver_impact(g, "crude_up")["impact"]}
    down = {r["symbol"]: r["score"] for r in graph.driver_impact(g, "crude_down")["impact"]}
    assert up["ONGC"] > 0 > up["BPCL"]
    assert down["ONGC"] == -up["ONGC"] and down["BPCL"] == -up["BPCL"]


def test_unknown_names_raise(g):
    with pytest.raises(KeyError):
        graph.company_impact(g, "NOPE")
    with pytest.raises(KeyError):
        graph.sector_impact(g, "Nope")
    with pytest.raises(KeyError):
        graph.driver_impact(g, "nope")


def test_search_prefers_symbol_prefix(g):
    assert graph.search(g, "maru")[0]["symbol"] == "MARUTI"
    assert graph.search(g, "") == []


# ---------------------------------------------------------------- validation maths


def _series(vals):
    return pd.Series(vals, index=pd.bdate_range("2024-01-01", periods=len(vals)))


def test_evaluate_confirms_a_real_link():
    rng = np.random.default_rng(1)
    x = _series(rng.normal(0, 0.01, 400))
    y = 0.7 * x + _series(rng.normal(0, 0.005, 400))
    res = validate.evaluate(x, y, +1, min_n=120)
    assert res["verdict"] == "CONFIRMED" and res["corr"] > 0.7


def test_evaluate_flags_wrong_sign_and_noise():
    rng = np.random.default_rng(2)
    x = _series(rng.normal(0, 0.01, 400))
    y = 0.7 * x + _series(rng.normal(0, 0.005, 400))
    assert validate.evaluate(x, y, -1, min_n=120)["verdict"] == "CONTRADICTED"
    noise = _series(rng.normal(0, 0.01, 400))
    assert validate.evaluate(x, noise, +1, min_n=120)["verdict"] == "NOT_SUPPORTED"
    assert validate.evaluate(x.iloc[:30], y.iloc[:30], +1, min_n=120)["verdict"] == "INSUFFICIENT"


def test_run_with_fake_provider(g):
    rng = np.random.default_rng(3)
    idx = pd.bdate_range("2023-01-02", periods=600)
    market = rng.normal(0, 0.008, 600)
    prices: dict[str, pd.Series] = {}

    def mk(returns):
        return pd.Series(100 * np.cumprod(1 + returns), index=idx)

    prices["^NSEI"] = mk(market)
    maruti = rng.normal(0, 0.012, 600)
    for sym in g.nodes:
        prices[validate.ticker_for(sym)] = mk(market + rng.normal(0, 0.012, 600))
    prices["MARUTI.NS"] = mk(market + maruti)
    prices["MOTHERSON.NS"] = mk(market + 0.8 * maruti + rng.normal(0, 0.004, 600))

    res = validate.run(g, lambda tickers, days: prices)
    assert res["links"]["MARUTI>MOTHERSON"]["verdict"] == "CONFIRMED"
    assert res["links"]["MARUTI>MRF"]["verdict"] in {"NOT_SUPPORTED", "MODERATE"}


# ---------------------------------------------------------------- API


@pytest.fixture()
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(validate, "validation_path", lambda: tmp_path / "validation.json")
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_api_roundtrip(client):
    meta = client.get("/api/investing/linkmap/meta").json()
    assert meta["counts"]["stocks"] > 100 and meta["validation"] is None
    r = client.get("/api/investing/linkmap/company", params={"symbol": "maruti"}).json()
    assert r["symbol"] == "MARUTI" and r["impact"][0]["symbol"] == "MOTHERSON"
    assert client.get("/api/investing/linkmap/company", params={"symbol": "zzz"}).status_code == 404
    s = client.get("/api/investing/linkmap/sector", params={"name": "Real Estate"}).json()
    assert s["impact"]
    d = client.get("/api/investing/linkmap/driver", params={"id": "rupee_weaker"}).json()
    assert d["impact"] and client.get("/api/investing/linkmap/driver", params={"id": "x"}).status_code == 404


def test_api_overlays_saved_validation(client):
    validate.save_validation(
        {"generated": "now", "links": {"MARUTI>MOTHERSON": {"verdict": "CONFIRMED", "n": 500}}, "effects": {}}
    )
    r = client.get("/api/investing/linkmap/company", params={"symbol": "MARUTI"}).json()
    row = next(x for x in r["impact"] if x["symbol"] == "MOTHERSON")
    assert row["check"]["verdict"] == "CONFIRMED"
    assert client.get("/api/investing/linkmap/meta").json()["validation"]["links_checked"] == 1


def test_named_link_beats_blanket_sector_link(g):
    rows = {r["symbol"]: r for r in graph.company_impact(g, "MARUTI")["impact"]}
    assert rows["MOTHERSON"]["why"].startswith("supplier")
    assert rows["MOTHERSON"]["score"] > rows["BALKRISIND"]["score"]  # BALKRISIND: sector link only
    assert rows["BALKRISIND"]["strength"] != "strong"


# ---------------------------------------------------------------- prices

from investing.linkmap import prices


def _bars(n, start=100.0, step=1.0):
    return [(f"2026-09-{(i % 28) + 1:02d}", start + i * step) for i in range(n)]


def test_summarize_changes_and_series():
    s = prices.summarize(_bars(70))
    assert s["last"] == 169.0
    assert s["chg_1d"] == round((169 / 168 - 1) * 100, 2)
    assert s["chg_5d"] == round((169 / 164 - 1) * 100, 2)
    assert s["chg_1m"] == round((169 / 148 - 1) * 100, 2)
    assert len(s["series"]) == prices.SERIES_POINTS
    assert "error" in prices.summarize(_bars(1))
    assert prices.summarize(_bars(3))["chg_5d"] is None


@pytest.fixture()
def price_cache(monkeypatch, tmp_path):
    monkeypatch.setattr(prices, "cache_path", lambda: tmp_path / "pc.json")
    return tmp_path


def test_get_prices_caches_and_isolates_errors(price_cache):
    calls = []

    def fetch(sym):
        calls.append(sym)
        if sym == "BAD":
            raise LookupError("no id")
        return _bars(30)

    now = [1000.0]
    out = prices.get_prices(["maruti", "BAD", "MARUTI"], fetch=fetch, clock=lambda: now[0])
    assert calls == ["MARUTI", "BAD"]  # de-duplicated, upper-cased
    assert out["prices"]["MARUTI"]["last"] == 129.0 and out["prices"]["BAD"]["error"] == "no id"
    prices.get_prices(["MARUTI"], fetch=fetch, clock=lambda: now[0] + 5)
    assert calls == ["MARUTI", "BAD"]  # served from cache
    now[0] += prices.TTL_SEC + 1
    prices.get_prices(["MARUTI"], fetch=fetch, clock=lambda: now[0])
    assert calls == ["MARUTI", "BAD", "MARUTI"]  # expired -> refetched


def test_get_prices_budget_leaves_pending(price_cache):
    t = [0.0]

    def fetch(sym):
        t[0] += 10  # each fetch "takes" 10s
        return _bars(30)

    out = prices.get_prices(["A", "B", "C", "D"], fetch=fetch, budget_sec=25, clock=lambda: t[0])
    assert set(out["prices"]) == {"A", "B", "C"} and out["pending"] == ["D"]


def test_bars_from_frame_uses_ist_dates():
    import pandas as pd

    # 18:30 UTC on the 14th is midnight IST on the 15th
    frame = pd.DataFrame({"datetime": pd.to_datetime(["2026-10-14 18:30", "2026-10-15 18:30"]), "close": [10.0, 11.0]})
    assert prices._bars_from_frame(frame) == [("2026-10-15", 10.0), ("2026-10-16", 11.0)]


def test_prices_endpoint(client, monkeypatch, price_cache):
    monkeypatch.setattr(prices, "availability", lambda: None)
    monkeypatch.setattr(prices, "dhan_fetch", lambda sym: _bars(30))
    r = client.get("/api/investing/linkmap/prices", params={"symbols": "MARUTI,MRF"}).json()
    assert r["available"] and set(r["prices"]) == {"MARUTI", "MRF", "NIFTY", "BANKNIFTY", "SENSEX"}
    monkeypatch.setattr(prices, "availability", lambda: "no creds")
    off = client.get("/api/investing/linkmap/prices", params={"symbols": "MARUTI"}).json()
    assert off == {"available": False, "reason": "no creds", "prices": {}, "pending": []}
