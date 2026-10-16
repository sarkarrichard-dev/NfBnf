"""BLOOD VESSELS — what a data source must look like. Add a source by satisfying this."""

from __future__ import annotations

from typing import Protocol

from investing.outlook.models import NewsItem, ResultMetrics


class Source(Protocol):
    name: str

    def fetch(self) -> list[NewsItem]:
        """Latest headlines. May raise; the heartbeat isolates failures per source."""


class ResultsProvider(Protocol):
    def fetch(self, symbol: str) -> ResultMetrics | None:
        """Most recent quarterly result as growth rates, or None if unavailable."""
