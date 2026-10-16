"""Outlook system: sources, store, brain (rules / LLM / results / propagation), heartbeat, API."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from investing.api import router
from investing.linkmap import graph
from investing.outlook import api as outlook_api
from investing.outlook import heartbeat, outlook, scoreboard
from investing.outlook.brain import propagate
from investing.outlook.brain.llm import LlmTagger
from investing.outlook.brain.results import score_result
from investing.outlook.brain.rules import RulesTagger
from investing.outlook.models import NewsItem, ResultMetrics, Signal
from investing.outlook.sources import feeds, rss
from investing.outlook.sources.results import metrics_from_income_stmt
from investing.outlook.store import Store

NOW = datetime(2026, 10, 16, 12, tzinfo=UTC)
TS = "2026-10-16T08:00:00+00:00"


@pytest.fixture(scope="module")
def g():
    return graph.load()


@pytest.fixture()
def store(tmp_path):
    return Store(tmp_path / "o.sqlite")


def item(title, iid=None, ts=TS, summary="", region="IN"):
    return NewsItem(iid or NewsItem.make_id("u", title), "t", title, "http://x/" + (iid or "1"), ts, summary, region)


# ---------------------------------------------------------------- sources


def test_rss_and_atom_parse_and_clean_markup():
    rss_xml = (b"<rss><channel><item><title>Crude <b>jumps</b></title><link>http://a</link>"
               b"<pubDate>Fri, 16 Oct 2026 10:00:00 GMT</pubDate><description>&lt;p&gt;Brent up&lt;/p&gt;</description>"
               b"</item></channel></rss>")
    (a,) = rss.parse_feed(rss_xml, "s", "INTL")
    assert a.title == "Crude jumps" and a.published == "2026-10-16T10:00:00+00:00" and a.region == "INTL"
    atom = (b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Rupee slides</title>'
            b'<link href="http://b"/><updated>2026-10-16T09:00:00Z</updated></entry></feed>')
    (b,) = rss.parse_feed(atom, "s")
    assert b.title == "Rupee slides" and b.url == "http://b" and b.published.startswith("2026-10-16T09:00")


def test_rss_rejects_entity_bombs_and_huge_feeds():
    with pytest.raises(ValueError, match="DOCTYPE"):
        rss.parse_feed(b'<!DOCTYPE x [<!ENTITY a "b">]><rss/>', "s")
    with pytest.raises(ValueError, match="too large"):
        rss.parse_feed(b"x" * (rss.MAX_BYTES + 1), "s")


def test_shipped_sources_file_loads():
    srcs = feeds.load_sources()
    assert len(srcs) >= 10 and all(s.url.startswith("https://") for s in srcs)


# ---------------------------------------------------------------- store


def test_store_dedupes_and_tracks_tagging(store):
    a = item("one", "a")
    assert store.add_items([a, a]) == 1 and store.add_items([a]) == 0
    assert [i.id for i in store.untagged()] == ["a"]
    store.mark_tagged(["a"])
    assert store.untagged() == [] and store.counts()["items"] == 1


# ---------------------------------------------------------------- brain: rules


@pytest.mark.parametrize(
    ("title", "kind", "entity", "direction"),
    [
        ("Maruti Suzuki shares surge after strong Q2 results", "company", "MARUTI", 1),
        ("FMCG demand weak, volumes slump in rural India", "sector", "FMCG", -1),
        ("Crude oil prices jump as Brent climbs on supply fears", "driver", "crude_up", 1),
        ("Crude prices tumble on demand worries", "driver", "crude_down", 1),
        ("Rupee slides to record low against dollar", "driver", "rupee_weaker", 1),
        ("Rupee strengthens as inflows return", "driver", "rupee_stronger", 1),
        ("RBI cuts repo rate by 25 bps", "driver", "rates_down", 1),
        ("Border tensions rise, missile test reported", "driver", "geopolitical_tension", 1),
    ],
)
def test_rules_tagger(g, title, kind, entity, direction):
    sigs = RulesTagger(g).tag(item(title))
    assert any((s.entity_kind, s.entity, s.direction) == (kind, entity, direction) for s in sigs), sigs


def test_rules_ignore_noise_and_peace(g):
    t = RulesTagger(g)
    assert t.tag(item("Weather pleasant in Mumbai today")) == []
    assert not any(s.entity == "geopolitical_tension" for s in t.tag(item("Ceasefire eases war tensions")))


# ---------------------------------------------------------------- brain: llm


def test_llm_tagger_validates_against_graph(g):
    reply = json.dumps([
        {"entity_kind": "company", "entity": "MARUTI", "direction": 1, "magnitude": 3, "reason": "record sales"},
        {"entity_kind": "company", "entity": "NOTREAL", "direction": 1, "magnitude": 2, "reason": "x"},
        {"entity_kind": "sector", "entity": "Autos", "direction": 5, "magnitude": 2, "reason": "bad dir"},
        {"entity_kind": "driver", "entity": "crude_up", "direction": 1, "magnitude": 9, "reason": "magnitude clamps"},
    ])
    sigs = LlmTagger(g, lambda *a, **k: "```json\n" + reply + "\n```").tag(item("x"))
    assert [(s.entity, s.magnitude, s.tagger) for s in sigs] == [("MARUTI", 3, "llm"), ("crude_up", 1, "llm")]
    assert LlmTagger(g, lambda *a, **k: None).tag(item("x")) is None
    assert LlmTagger(g, lambda *a, **k: "no json at all").tag(item("x")) == []


# ---------------------------------------------------------------- brain: results


def test_result_scoring():
    strong = score_result(ResultMetrics("X", "p", rev_yoy=0.2, rev_qoq=0.08, profit_yoy=0.35, profit_qoq=0.2, margin_change_pp=2))
    poor = score_result(ResultMetrics("X", "p", rev_yoy=-0.1, rev_qoq=-0.1, profit_yoy=-0.4, profit_qoq=-0.3, margin_change_pp=-3))
    mixed = score_result(ResultMetrics("X", "p", rev_yoy=0.05, profit_yoy=0.02))
    assert strong[1] == "strong" and strong[0] > 0.6 and poor[1] == "poor" and mixed[1] == "mixed"
    assert score_result(ResultMetrics("X", "p"))[1] == "mixed"  # no data is not a verdict


def test_metrics_from_income_stmt():
    cols = pd.to_datetime(["2026-09-30", "2026-06-30", "2026-03-31", "2025-12-31", "2025-09-30"])
    stmt = pd.DataFrame(
        {cols[0]: [120.0, 24.0, 12.0], cols[1]: [110.0, 22.0, 10.0], cols[2]: [105.0, 20.0, 9.0],
         cols[3]: [102.0, 19.0, 9.0], cols[4]: [100.0, 18.0, 10.0]},
        index=["Total Revenue", "Operating Income", "Net Income"],
    )
    m = metrics_from_income_stmt("X", stmt)
    assert m.period == "2026-09-30" and m.rev_yoy == pytest.approx(0.2) and m.profit_yoy == pytest.approx(0.2)
    assert m.margin_change_pp == pytest.approx(2.0)
    assert metrics_from_income_stmt("X", pd.DataFrame()) is None


# ---------------------------------------------------------------- propagation


def sig(kind, entity_kind, entity, direction=1, mag=3, age_h=0, iid="i"):
    ts = (NOW - timedelta(hours=age_h)).isoformat(timespec="seconds")
    return Signal(iid, kind, entity_kind, entity, direction, mag, "because", "rules", ts)


def test_good_news_reaches_suppliers_and_bad_news_reverses(g):
    up = propagate.aggregate(propagate.contributions(g, [sig("news", "company", "MARUTI")], NOW))
    assert up["MARUTI"]["lean"] > up["MOTHERSON"]["lean"] > 0
    assert {c.kind for c in up["MOTHERSON"]["contributions"]} == {"partner"}
    down = propagate.aggregate(propagate.contributions(g, [sig("news", "company", "MARUTI", -1)], NOW))
    assert down["MOTHERSON"]["lean"] < 0 and down["MOTHERSON"]["label"] == "lean negative"


def test_sector_and_driver_signals(g):
    fm = propagate.aggregate(propagate.contributions(g, [sig("news", "sector", "FMCG", -1)], NOW))
    assert all(fm[s]["lean"] < 0 for s in g.members("FMCG"))
    crude = propagate.aggregate(propagate.contributions(g, [sig("news", "driver", "crude_up")], NOW))
    assert crude["ONGC"]["lean"] > 0 > crude["BPCL"]["lean"]


def test_old_news_decays_but_results_last_longer(g):
    fresh = propagate.decay(sig("news", "company", "MARUTI"), NOW)
    old_news = propagate.decay(sig("news", "company", "MARUTI", age_h=24 * 6), NOW)
    old_result = propagate.decay(sig("result", "company", "MARUTI", age_h=24 * 6), NOW)
    assert fresh == pytest.approx(1.0) and old_news == pytest.approx(0.25, abs=0.01) and old_result > 0.8


def test_many_weak_items_cannot_outvote_one_strong(g):
    weak = [sig("news", "sector", "Autos", -1, 1, iid=f"w{i}") for i in range(3)]
    strong = [sig("result", "company", "MOTHERSON", 1, 3, iid="r")]
    agg = propagate.aggregate(propagate.contributions(g, weak + strong, NOW))
    assert -1 <= agg["MOTHERSON"]["lean"] <= 1


# ---------------------------------------------------------------- heartbeat


class FakeSource:
    def __init__(self, name, items=None, boom=False):
        self.name, self._items, self._boom = name, items or [], boom

    def fetch(self):
        if self._boom:
            raise OSError("feed down")
        return self._items


class FakeResults:
    def fetch(self, symbol):
        return ResultMetrics(symbol, "2026-09-30", rev_yoy=0.2, profit_yoy=0.4, profit_qoq=0.2, rev_qoq=0.1)


def test_heartbeat_isolates_failures_and_fills_the_store(g, store):
    good = FakeSource("good", [item("Maruti Suzuki shares surge after strong Q2 results", "a"), item("Weather nice", "b")])
    s = heartbeat.run_once(store, g, [FakeSource("dead", boom=True), good])
    assert s["sources"]["dead"] == {"ok": False, "error": "feed down"}
    assert s["sources"]["good"] == {"ok": True, "items": 2, "new": 2}
    assert s["tagged"] == 2 and s["signals"] >= 1 and s["brain"] == "rules"
    again = heartbeat.run_once(store, g, [good])
    assert again["sources"]["good"]["new"] == 0 and again["tagged"] == 0  # nothing re-processed
    h = heartbeat.health(store, "rules", ["dead", "good", "never_seen"])
    assert h["status"] == "alive"
    assert h["sources"]["good"] == "ok" and h["sources"]["never_seen"] == "never"
    assert h["sources"]["dead"] == "never"  # health reads the latest beat, which didn't run it
    assert heartbeat.health(store, "rules", ["dead"])["sources"]["dead"] == "never"
    heartbeat.run_once(store, g, [FakeSource("dead", boom=True)])
    assert heartbeat.health(store, "rules", ["dead"])["sources"]["dead"] == "failed"


def test_llm_failure_falls_back_to_rules(g, store):
    flaky = LlmTagger(g, lambda *a, **k: None)
    s = heartbeat.run_once(store, g, [FakeSource("s", [item("Maruti Suzuki shares surge on strong sales", "a")])], llm=flaky)
    assert s["llm_fallbacks"] == 1 and s["signals"] >= 1


def test_results_become_a_signal_once_per_quarter(g, store):
    heartbeat.run_once(store, g, [], results=FakeResults(), watch=["TCS"])
    heartbeat.run_once(store, g, [], results=FakeResults(), watch=["TCS"])
    assert store.counts()["signals"] == 1  # second beat saw the same quarter
    assert store.get_result("TCS")["label"] in {"strong", "good"}
    o = outlook.stock_outlook(store, g, "TCS", datetime.now(UTC))
    assert o["lean"] > 0 and o["result"]["period"] == "2026-09-30"


def test_never_run_health(store):
    h = heartbeat.health(store, "rules", ["a", "b"])
    assert h["status"] == "never_run" and h["sources_ok"] == 0 and h["sources_total"] == 2


# ---------------------------------------------------------------- outlook + scoreboard


def test_stock_and_sector_outlook(g, store):
    store.add_items([item("Maruti Suzuki shares surge after strong Q2 results", "a", ts=NOW.isoformat())])
    heartbeat.run_once(store, g, [])
    o = outlook.stock_outlook(store, g, "motherson", NOW)
    assert o["label"] == "lean positive" and o["reasons"][0]["title"].startswith("Maruti") and o["by_kind"]["partner"] > 0
    assert outlook.stock_outlook(store, g, "HDFCBANK", NOW)["label"] == "no signals"
    sec = outlook.sector_outlook(store, g, "Auto Ancillaries & Tyres", NOW)
    assert sec["covered"] > 0 and sec["lean"] > 0
    with pytest.raises(KeyError):
        outlook.stock_outlook(store, g, "NOPE", NOW)


def test_scoreboard_grades_hints_against_later_prices(store):
    for i, (sym, label) in enumerate([("UP", "lean positive"), ("DN", "lean negative"), ("UP", "lean negative")]):
        scoreboard.log_hint(store, f"2026-09-{10 + i:02d}", sym, 0.5, label)
    scoreboard.log_hint(store, "2026-09-20", "UP", 0.0, "neutral")  # no call made -> not logged
    scoreboard.log_hint(store, "2026-10-15", "UP", 0.5, "lean positive")  # too recent to grade

    def bars(sym):
        step = 1.0 if sym == "UP" else -1.0
        return [(f"2026-09-{d:02d}", 100 + step * d) for d in range(1, 29)]

    r = scoreboard.evaluate(store, bars, 5, today=datetime(2026, 10, 16, tzinfo=UTC).date())
    assert r["graded"] == 3 and r["pending"] == 1 and r["verdict"] == "collecting"
    assert r["by_label"]["lean positive"] == {"n": 1, "hit_rate": 1.0}
    assert r["by_label"]["lean negative"] == {"n": 2, "hit_rate": 0.5}


# ---------------------------------------------------------------- API


@pytest.fixture()
def client(monkeypatch, tmp_path):
    st = Store(tmp_path / "api.sqlite")
    monkeypatch.setattr(outlook_api, "_store", lambda: st)
    monkeypatch.setattr(outlook_api, "_sources", lambda: [FakeSource("fake", [item("Maruti Suzuki shares surge after strong Q2 results", "a", ts=datetime.now(UTC).isoformat())])])
    monkeypatch.setattr(outlook_api, "_brain", lambda: (None, "rules"))
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_api_flow(client):
    base = "/api/investing/outlook"
    h = client.get(f"{base}/health").json()
    assert h["status"] == "never_run" and h["brain"] == "rules"
    assert client.get(f"{base}/stock", params={"symbol": "MOTHERSON"}).json()["label"] == "no signals"
    beat = client.post(f"{base}/beat").json()
    assert beat["signals"] >= 1
    assert client.get(f"{base}/health").json()["status"] == "alive"
    assert client.get(f"{base}/stock", params={"symbol": "MOTHERSON"}).json()["label"] == "lean positive"
    assert client.get(f"{base}/sector", params={"name": "Autos"}).json()["covered"] >= 1
    assert len(client.get(f"{base}/items").json()["items"]) == 1
    assert client.get(f"{base}/stock", params={"symbol": "ZZZ"}).status_code == 404
    assert client.get(f"{base}/sector", params={"name": "Nope"}).status_code == 404


def test_overlapping_beats_are_refused(client):
    assert outlook_api._beat_lock.acquire(blocking=False)
    try:
        assert client.post("/api/investing/outlook/beat").status_code == 409
    finally:
        outlook_api._beat_lock.release()


def test_llm_only_reads_the_newest_few_per_beat(monkeypatch, store, g):
    monkeypatch.setenv("OUTLOOK_LLM_MAX", "2")
    calls = []

    class Counting:
        mode = "llm"

        def tag(self, it):
            calls.append(it.id)
            return []

    items = [item(f"Maruti Suzuki shares surge on strong sales {i}", f"a{i}") for i in range(5)]
    s_ = heartbeat.run_once(store, g, [FakeSource("s", items)], llm=Counting())
    assert len(calls) == 2
    assert s_["llm_skipped"] == 3 and s_["tagged"] == 5  # the rest went through the keyword rules


def test_llm_switches_off_after_three_failures_in_a_row(monkeypatch, store, g):
    calls = []

    class Dead:
        mode = "llm"

        def tag(self, it):
            calls.append(it.id)
            return None

    items = [item(f"Maruti Suzuki shares surge on strong sales {i}", f"b{i}") for i in range(6)]
    s_ = heartbeat.run_once(store, g, [FakeSource("s", items)], llm=Dead())
    assert len(calls) == 3
    assert s_["llm_fallbacks"] == 3 and s_["tagged"] == 6
