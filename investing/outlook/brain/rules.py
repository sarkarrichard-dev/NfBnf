"""BRAIN, no-key mode — keyword rules that turn a headline into signals.

Crude on purpose: it recognises named companies, sectors and macro drivers and whether the
sentence sounds good or bad. It runs with no API key and is the fallback when the LLM tagger
is off or fails. The LLM tagger (llm.py) is the smarter replacement for the same job."""

from __future__ import annotations

import re

from investing.linkmap.extract import _norm
from investing.linkmap.graph import Graph
from investing.outlook.models import NewsItem, Signal

POS = re.compile(
    r"\b(surge[sd]?|jump(s|ed)?|soar(s|ed)?|rall(y|ies|ied)|gain(s|ed)?|rise[sn]?|rose|climb(s|ed)?|"
    r"beat(s)?|strong|record|growth|upgrade[sd]?|boost(s|ed)?|win(s)?|bags?|order win|profit up|"
    r"outperform|bullish|higher|up \d)\b", re.IGNORECASE)
NEG = re.compile(
    r"\b(fall(s|en)?|fell|drop(s|ped)?|slump(s|ed)?|plunge[sd]?|tumble[sd]?|slide[sd]?|decline[sd]?|"
    r"miss(es|ed)?|weak|downgrade[sd]?|cut(s)?|loss(es)?|probe|fraud|ban(s|ned)?|penalty|recall|"
    r"bearish|lower|crash(es|ed)?|selloff|sell-off|warning|concern(s)?|down \d)\b", re.IGNORECASE)

# sector name -> headline pattern (only sectors present in the graph are used)
SECTOR_ALIASES = {
    "FMCG": r"\bfmcg\b|consumer goods|packaged food",
    "Autos": r"auto sales|passenger vehicles?|two-wheelers?|carmakers?|automobile",
    "IT": r"\bit services\b|\bit (sector|stocks)\b|software services|tech(nology)? stocks",
    "Banks": r"\bbanks?\b|banking (sector|stocks)",
    "NBFC & Finance": r"\bnbfcs?\b|housing finance",
    "Pharma & Healthcare": r"\bpharma\b|drug ?makers?|hospitals?",
    "Metals & Mining": r"\bmetals?\b (stocks|sector|prices)|\bsteel\b|aluminium|iron ore",
    "Oil & Gas - OMC & Gas": r"\bomcs?\b|oil marketing|fuel retail|\bcng\b",
    "Oil & Gas - Upstream": r"upstream|oil producers|\bongc\b",
    "Real Estate": r"real estate|realty|housing (sales|demand)",
    "Power & Utilities": r"power (demand|sector|stocks)|electricity demand",
    "Defence": r"defen[cs]e (stocks|sector|orders|exports)",
    "Telecom": r"\btelecom\b|tariff hike",
    "Cement & Building Materials": r"\bcement\b",
    "Capital Goods": r"capital goods|infra(structure)? (stocks|capex|spending)",
    "Paints & Chemicals": r"\bpaints?\b|specialty chemicals",
    "Agro & Fertilisers": r"fertili[sz]er|agrochemical",
    "Consumer & Travel": r"\bairlines?\b|aviation|retail demand",
    "Capital Markets & Insurance": r"\binsurers?\b|\bbrokerages?\b|asset managers?",
    "Infra & Logistics": r"\bports?\b|logistics|railways?",
}

# (driver when it goes UP, driver when it goes DOWN or None, subject pattern)
DRIVER_RULES = [
    ("crude_up", "crude_down", r"\b(crude|brent|wti|oil prices?)\b"),
    ("rupee_weaker", "rupee_stronger", r"\brupee\b|\binr\b"),
    ("steel_up", None, r"\bsteel prices?\b"),
    ("aluminium_up", None, r"\baluminium\b"),
    ("copper_up", None, r"\bcopper\b"),
    ("gold_up", None, r"\bgold\b"),
    ("us_it_demand_up", None, r"\bnasdaq\b|accenture|ai spending|us tech spending"),
    ("govt_capex_up", None, r"\bcapex\b|infrastructure spending|budget allocation"),
    ("power_demand_up", None, r"power demand|electricity demand|heatwave"),
    ("housing_demand_up", None, r"housing (sales|demand)|home sales"),
    ("monsoon_good", None, r"\bmonsoon\b"),
]
RATE_CUT = re.compile(r"\b(rate cuts?|cuts? (repo )?rates?|repo rate cut|yields? (fall|drop|ease))\b", re.IGNORECASE)
GEOPOLITICS = re.compile(r"\b(war|conflict|missile|border clash|tensions? (rise|escalate|mount)s?)\b", re.IGNORECASE)
PEACE = re.compile(r"\b(ceasefire|peace|de-escalat\w*|tensions? eas\w*)\b", re.IGNORECASE)
WEAK_RUPEE = re.compile(r"\b(weaken\w*|slump\w*|fall\w*|record low|depreciat\w*|slide\w*|lower)\b", re.IGNORECASE)
STRONG_RUPEE = re.compile(r"\b(strengthen\w*|gain\w*|rise\w*|rall\w*|appreciat\w*|recover\w*)\b", re.IGNORECASE)
GOOD_MONSOON = re.compile(r"\b(above[- ]normal|good|surplus|healthy|strong|early|bountiful)\b", re.IGNORECASE)


def _sentiment(text: str) -> int:
    return len(POS.findall(text)) - len(NEG.findall(text))


def _mag(text: str, score: int) -> int:
    return 2 if abs(score) >= 2 or len(POS.findall(text)) + len(NEG.findall(text)) >= 3 else 1


class RulesTagger:
    mode = "rules"

    def __init__(self, graph: Graph) -> None:
        self.g = graph
        self.sectors = {
            name: re.compile(pat, re.IGNORECASE) for name, pat in SECTOR_ALIASES.items() if name in set(graph.sectors)
        }
        self.drivers = [(u, d, re.compile(p, re.IGNORECASE)) for u, d, p in DRIVER_RULES if u in graph.drivers]
        # company -> match on its normalised full name or (4+ letter) symbol as a whole word
        self.names = []
        for n in graph.nodes.values():
            alias = _norm(n.name)
            if len(alias) >= 5:
                self.names.append((n.symbol, re.compile(rf"\b{re.escape(alias)}\b")))
            if len(n.symbol) >= 4 and n.symbol.isalpha():
                self.names.append((n.symbol, re.compile(rf"\b{n.symbol}\b")))

    def tag(self, item: NewsItem) -> list[Signal]:
        text = f"{item.title}. {item.summary}"
        norm_text = " ".join(re.sub(r"[^a-z0-9& ]+", " ", text.lower()).split())
        reason = item.title[:140]
        out: list[Signal] = []

        def emit(kind: str, entity: str, direction: int, mag: int) -> None:
            out.append(Signal(item.id, "news", kind, entity, direction, mag, reason, "rules", item.published))

        score = _sentiment(item.title)  # headline only: summaries are noisy
        if score:
            seen: set[str] = set()
            for sym, pat in self.names:
                if sym not in seen and (pat.search(norm_text) or pat.search(text)):
                    seen.add(sym)
                    emit("company", sym, 1 if score > 0 else -1, _mag(item.title, score))
            for sec, pat in self.sectors.items():
                if pat.search(text):
                    emit("sector", sec, 1 if score > 0 else -1, _mag(item.title, score))

        title = item.title
        for up, down, pat in self.drivers:
            if not pat.search(text):
                continue
            if up == "rupee_weaker":
                weak, strong = len(WEAK_RUPEE.findall(title)), len(STRONG_RUPEE.findall(title))
                if weak != strong:
                    emit("driver", up if weak > strong else down, 1, 2)
            elif up == "monsoon_good":
                if GOOD_MONSOON.search(title):
                    emit("driver", up, 1, 2)
            else:
                s = _sentiment(title)
                if s > 0:
                    emit("driver", up, 1, _mag(title, s))
                elif s < 0 and down:
                    emit("driver", down, 1, _mag(title, s))
        if "rates_down" in self.g.drivers and RATE_CUT.search(title):
            emit("driver", "rates_down", 1, 2)
        if "geopolitical_tension" in self.g.drivers and GEOPOLITICS.search(title) and not PEACE.search(title):
            emit("driver", "geopolitical_tension", 1, 2)
        return out
