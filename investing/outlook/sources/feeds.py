"""Load sources.txt into live RssSource objects."""

from __future__ import annotations

from pathlib import Path

from investing.outlook.sources.rss import RssSource

SOURCES_PATH = Path(__file__).resolve().parent.parent / "sources.txt"


def load_sources(path: Path = SOURCES_PATH) -> list[RssSource]:
    out = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in line.split("|")]
        if len(parts) < 2:
            continue
        out.append(RssSource(parts[0], parts[1], parts[2] if len(parts) > 2 else "IN"))
    return out
