"""BRAIN, smart mode — an LLM reads the headline and returns structured signals.

Used when a key is set (``index_ai.llm`` accepts GEMINI_API_KEY or ANTHROPIC_API_KEY). Every
entity it returns is checked against the graph; anything it invents is dropped. If the call
fails the caller falls back to the rules tagger, so a bad day at the API never stalls the beat."""

from __future__ import annotations

import json
import re
from collections.abc import Callable

from investing.linkmap.graph import Graph
from investing.outlook.models import NewsItem, Signal

SYSTEM = (
    "You tag financial headlines for an Indian-equities research tool. Reply with a JSON array only. "
    "Never speculate beyond what the headline says."
)

PROMPT = """Headline: {title}
Summary: {summary}
Published: {published}  Region: {region}

Return a JSON array (empty if nothing relevant). Each item:
{{"entity_kind": "company"|"sector"|"driver", "entity": "<exact id from the lists>",
  "direction": 1 or -1, "magnitude": 1-3, "reason": "<one short sentence>"}}

direction: +1 = good for that company/sector (or: that driver event happened), -1 = bad.
For drivers, pick the event that happened (e.g. "crude_up" when crude rises, "crude_down" when it falls)
and use direction 1. magnitude: 3 = major/direct, 2 = notable, 1 = minor.

Companies (NSE symbols): {companies}
Sectors: {sectors}
Drivers: {drivers}
"""


class LlmTagger:
    mode = "llm"

    def __init__(self, graph: Graph, ask: Callable[..., str | None]) -> None:
        self.g, self.ask = graph, ask
        self._lists = {
            "companies": ", ".join(sorted(graph.nodes)),
            "sectors": "; ".join(graph.sectors),
            "drivers": ", ".join(graph.drivers),
        }

    def tag(self, item: NewsItem) -> list[Signal] | None:
        """Signals, or None when the LLM call failed (caller should fall back)."""
        reply = self.ask(
            SYSTEM,
            PROMPT.format(title=item.title, summary=item.summary[:300], published=item.published,
                          region=item.region, **self._lists),
            max_tokens=500,
        )
        if reply is None:
            return None
        m = re.search(r"\[.*\]", reply, re.DOTALL)
        try:
            data = json.loads(m.group(0)) if m else []
        except ValueError:
            return []
        valid = {"company": set(self.g.nodes), "sector": set(self.g.sectors), "driver": set(self.g.drivers)}
        out = []
        for d in data:
            if not isinstance(d, dict):
                continue
            kind, ent = d.get("entity_kind"), d.get("entity")
            if kind not in valid or ent not in valid[kind] or d.get("direction") not in (1, -1):
                continue
            mag = d.get("magnitude")
            out.append(Signal(item.id, "news", kind, ent, d["direction"],
                              mag if mag in (1, 2, 3) else 1, str(d.get("reason", item.title))[:200],
                              "llm", item.published))
        return out
