"""Link map extraction: quote verification, name resolution, direction, dedupe, apply."""

from __future__ import annotations

import json

import pytest

from investing.linkmap import extract, graph


@pytest.fixture(scope="module")
def g():
    return graph.load()


DOC = (
    "Our largest customer, Maruti Suzuki India Limited, accounted for 31% of revenue.\n"
    "We also supply to Mahindra & Mahindra. Bharat Forge Ltd is a key supplier of forgings."
)


def _reply(items):
    return "Here you go:\n```json\n" + json.dumps(items) + "\n```"


def fake_ask(items, calls=None):
    def ask(system, prompt, *, max_tokens=0):
        if calls is not None:
            calls.append(prompt)
        return _reply(items) if items is not None else None

    return ask


def test_resolver_handles_legal_suffixes_and_ampersands(g):
    r = extract.build_resolver(g)
    assert r("Maruti Suzuki India Limited") == "MARUTI"
    assert r("Mahindra & Mahindra") == "M&M"
    assert r("Bharat Forge Ltd") == "BHARATFORG"
    assert r("Some Private Co") is None


def test_extract_keeps_verified_quotes_and_drops_invented_ones(g):
    items = [
        {"counterparty": "Maruti Suzuki India Limited", "relation": "customer", "materiality": "major",
         "share_pct": 31, "quote": "Our largest customer, Maruti Suzuki India Limited, accounted for 31% of revenue."},
        {"counterparty": "Tata Motors", "relation": "customer", "materiality": "major", "share_pct": None,
         "quote": "Tata Motors is our biggest customer by far and always will be."},  # not in the doc
        {"counterparty": "Bharat Forge Ltd", "relation": "supplier", "materiality": "named",
         "share_pct": None, "quote": "Bharat Forge Ltd is a key supplier of forgings."},
        {"counterparty": "X", "relation": "friend", "quote": "We also supply to Mahindra & Mahindra."},
    ]
    cands, failed = extract.extract_text("MOTHERSON", DOC, g, fake_ask(items))
    assert failed == 0
    by = {c["symbol"]: c for c in cands}
    assert set(by) == {"MARUTI", "BHARATFORG"}
    assert by["MARUTI"]["strength"] == 3  # 31% of revenue
    assert by["BHARATFORG"]["strength"] == 2  # named only


def test_failed_llm_calls_are_counted_not_swallowed(g):
    cands, failed = extract.extract_text("MOTHERSON", DOC, g, fake_ask(None))
    assert cands == [] and failed == 1


def test_direction_of_implied_links():
    base = {"owner": "MOTHERSON", "symbol": "MARUTI", "strength": 3}
    assert extract.to_links({**base, "relation": "customer"}) == [("MARUTI", "MOTHERSON")]
    assert extract.to_links({**base, "relation": "supplier"}) == [("MOTHERSON", "MARUTI")]
    assert set(extract.to_links({**base, "relation": "group"})) == {
        ("MOTHERSON", "MARUTI"),
        ("MARUTI", "MOTHERSON"),
    }
    assert extract.to_links({**base, "symbol": None, "relation": "customer"}) == []


def test_long_text_is_chunked_with_overlap():
    text = "a" * 30_000
    parts = extract.chunks(text)
    assert len(parts) == 3 and all(len(p) <= extract.CHUNK_CHARS for p in parts)
    assert extract.chunks("   ") == []


def test_parse_reply_is_tolerant():
    assert extract.parse_reply("no json here") == []
    assert extract.parse_reply("[not valid") == []
    assert extract.parse_reply('x [{"a": 1}, 5] y') == [{"a": 1}]


@pytest.fixture()
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setattr(extract, "candidates_path", lambda: tmp_path / "mem" / "candidates.jsonl")
    d = tmp_path / "filings" / "MOTHERSON"
    d.mkdir(parents=True)
    (d / "concall.txt").write_text(DOC, encoding="utf-8")
    (tmp_path / "filings" / "NOTASYMBOL").mkdir()
    return tmp_path


ITEMS = [
    {"counterparty": "Maruti Suzuki India Limited", "relation": "customer", "materiality": "major",
     "share_pct": 31, "quote": "Our largest customer, Maruti Suzuki India Limited, accounted for 31% of revenue."},
]


def test_process_dir_is_incremental(sandbox, g):
    root = sandbox / "filings"
    first = extract.process_dir(root, g, fake_ask(ITEMS))
    assert first["docs"] == 1 and first["candidates"] == 1 and first["unknown_owner"] == ["NOTASYMBOL"]
    calls: list[str] = []
    second = extract.process_dir(root, g, fake_ask(ITEMS, calls))
    assert second["docs"] == 0 and second["skipped"] == 1 and calls == []  # unchanged doc not re-read
    assert len(extract.load_candidates()) == 1


def test_failed_doc_is_retried(sandbox, g):
    root = sandbox / "filings"
    assert extract.process_dir(root, g, fake_ask(None))["failed_calls"] == 1
    assert extract.process_dir(root, g, fake_ask(ITEMS))["candidates"] == 1


def test_review_apply_and_merge_override(sandbox, g, tmp_path):
    cands = extract.extract_text("MOTHERSON", DOC, g, fake_ask(ITEMS), doc="concall.txt")[0]
    rows = extract.review(g, cands)
    # Maruti is a customer of Motherson -> L MARUTI > MOTHERSON, which the seed already has
    assert [r["status"] for r in rows] == ["backs_seed"]

    out = tmp_path / "sourced.txt"
    assert extract.apply(rows, path=out) == 1
    assert extract.apply(rows, path=out) == 0  # idempotent
    line = out.read_text().strip()
    assert line.startswith("L MARUTI > MOTHERSON | + | 3 | sourced:customer | ")

    merged = graph.parse((graph.SEED_PATH).read_text(encoding="utf-8"))
    graph.merge_sourced(merged, graph.parse(line))
    assert graph.check(merged) == []
    lk = next(x for x in merged.links if (x.src, x.dst) == ("MARUTI", "MOTHERSON"))
    assert lk.kind == "sourced:customer" and lk.strength == 3


def test_unresolved_counterparty_is_flagged(g):
    cand = [{"owner": "MOTHERSON", "symbol": None, "counterparty": "Acme", "relation": "customer",
             "strength": 2, "quote": "q" * 20, "doc": "d"}]
    assert extract.review(g, cand)[0]["status"] == "unresolved"
