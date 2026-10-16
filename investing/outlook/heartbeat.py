"""HEARTBEAT — one pass of the pipeline, and the health readout.

    sources -> store (dedupe) -> brain (tag) -> signals -> results -> hint log -> beat record

Every stage is isolated: a dead feed, a bad LLM reply or a missing results page is recorded in the
beat summary and the rest carries on. Run it from the CLI (``scripts/outlook_beat.py``) or the
dashboard's "Run heartbeat" button; nothing here starts a background thread on its own."""

from __future__ import annotations

import time
from collections.abc import Sequence
from datetime import UTC, datetime

from investing.linkmap import graph as lm
from investing.outlook import outlook, scoreboard
from investing.outlook.brain.llm import LlmTagger
from investing.outlook.brain.results import score_result
from investing.outlook.brain.rules import RulesTagger
from investing.outlook.models import Signal, now_iso, parse_iso
from investing.outlook.sources.base import ResultsProvider, Source
from investing.outlook.store import Store

STALE_AFTER_SEC = 6 * 3600


def run_once(
    store: Store,
    g: lm.Graph,
    sources: Sequence[Source],
    *,
    llm: LlmTagger | None = None,
    results: ResultsProvider | None = None,
    watch: Sequence[str] = (),
) -> dict:
    t0 = time.monotonic()
    summary: dict = {"sources": {}, "brain": "llm" if llm else "rules", "tagged": 0, "signals": 0,
                     "llm_fallbacks": 0, "results": {}}

    # blood in
    for src in sources:
        try:
            items = src.fetch()
            summary["sources"][src.name] = {"ok": True, "items": len(items), "new": store.add_items(items)}
        except Exception as exc:  # noqa: BLE001 - one dead feed must not stop the beat
            summary["sources"][src.name] = {"ok": False, "error": str(exc)[:160] or exc.__class__.__name__}

    # brain
    rules = RulesTagger(g)
    done, sigs = [], []
    for item in store.untagged():
        tagged: list[Signal] | None = None
        if llm is not None:
            try:
                tagged = llm.tag(item)
            except Exception:  # noqa: BLE001 - fall back to rules, never stall
                tagged = None
            if tagged is None:
                summary["llm_fallbacks"] += 1
        sigs.extend(tagged if tagged is not None else rules.tag(item))
        done.append(item.id)
    summary["signals"] = store.add_signals(sigs)
    store.mark_tagged(done)
    summary["tagged"] = len(done)

    # quarterly results for the watch list
    if results is not None:
        for sym in watch:
            try:
                m = results.fetch(sym)
                if m is None:
                    summary["results"][sym] = "no data"
                    continue
                prev = store.get_result(sym)
                score, label, reasons = score_result(m)
                store.put_result(sym, m.period, {**m.__dict__, "reasons": reasons}, score, label)
                if (prev is None or prev["period"] != m.period) and abs(score) >= 0.25:
                    # a new quarter is news; a repeat of the same one isn't
                    store.add_signals([Signal(f"result:{sym}:{m.period}", "result", "company", sym,
                                              1 if score > 0 else -1, 3 if abs(score) >= 0.6 else 2,
                                              f"{label} quarter ({m.period}): " + "; ".join(reasons),
                                              "results", now_iso())])
                summary["results"][sym] = label
            except Exception as exc:  # noqa: BLE001
                summary["results"][sym] = f"error: {str(exc)[:80]}"

    # grade yourself later: log today's hint for each watched stock
    for sym in watch:
        try:
            o = outlook.stock_outlook(store, g, sym)
            scoreboard.log_hint(store, datetime.now(UTC).date().isoformat(), sym, o["lean"], o["label"])
        except KeyError:
            continue

    summary["seconds"] = round(time.monotonic() - t0, 2)
    store.record_beat(summary)
    return summary


def health(store: Store, brain_mode: str, source_names: Sequence[str]) -> dict:
    """Is the body alive? Last beat, per-source status, brain mode and row counts."""
    beat = store.last_beat()
    age = None if beat is None else int((datetime.now(UTC) - parse_iso(beat["ts"])).total_seconds())
    srcs = {}
    for name in source_names:
        s = (beat or {}).get("sources", {}).get(name)
        srcs[name] = "never" if s is None else "ok" if s.get("ok") else "failed"
    status = "never_run" if beat is None else "stale" if age is not None and age > STALE_AFTER_SEC else "alive"
    return {"status": status, "last_beat": beat, "age_sec": age, "brain": brain_mode, "sources": srcs,
            "sources_ok": sum(v == "ok" for v in srcs.values()), "sources_total": len(srcs),
            "counts": store.counts()}
