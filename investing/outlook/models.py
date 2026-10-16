"""SKELETON — the shapes everything else passes around. No logic, no I/O."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def parse_iso(s: str) -> datetime:
    d = datetime.fromisoformat(s)
    return d if d.tzinfo else d.replace(tzinfo=UTC)


@dataclass(frozen=True)
class NewsItem:
    """One headline from any source. ``published`` is ISO-8601 UTC."""

    id: str
    source: str
    title: str
    url: str
    published: str
    summary: str = ""
    region: str = "IN"  # IN = domestic, INTL = international

    @staticmethod
    def make_id(url: str, title: str) -> str:
        return hashlib.sha1(f"{url}|{title}".encode()).hexdigest()[:20]


@dataclass(frozen=True)
class Signal:
    """A claim that something is good (+1) or bad (-1) for a company, sector or macro driver."""

    item_id: str
    kind: str  # "news" | "result"
    entity_kind: str  # "company" | "sector" | "driver"
    entity: str  # NSE symbol | sector name | driver id
    direction: int  # +1 / -1
    magnitude: int  # 1..3
    reason: str
    tagger: str  # "rules" | "llm" | "results"
    ts: str  # when the underlying event happened (drives decay)


@dataclass(frozen=True)
class ResultMetrics:
    """Quarterly numbers, already reduced to growth rates (fractions, 0.12 = +12%)."""

    symbol: str
    period: str  # e.g. "2026-09-30"
    rev_yoy: float | None = None
    rev_qoq: float | None = None
    profit_yoy: float | None = None
    profit_qoq: float | None = None
    margin_change_pp: float | None = None  # operating margin change vs a year ago, in points
