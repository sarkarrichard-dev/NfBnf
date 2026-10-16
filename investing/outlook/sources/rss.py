"""RSS / Atom headlines over plain HTTP — no API key. Works for Google News searches and
most Indian business feeds. Hardened for untrusted XML: size cap, no DOCTYPE/ENTITY."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Callable
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

from investing.outlook.models import NewsItem, now_iso

MAX_BYTES = 2_000_000
_ATOM = "{http://www.w3.org/2005/Atom}"
_TAGS = re.compile(r"<[^>]+>")


def _text(el: ET.Element | None) -> str:
    return "" if el is None else "".join(el.itertext()).strip()


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", _TAGS.sub(" ", s)).strip()


def _when(raw: str) -> str:
    if raw:
        try:
            d = parsedate_to_datetime(raw)
        except (TypeError, ValueError):
            try:
                d = datetime.fromisoformat(raw)
            except ValueError:
                return now_iso()
        return (d if d.tzinfo else d.replace(tzinfo=UTC)).astimezone(UTC).isoformat(timespec="seconds")
    return now_iso()


def parse_feed(xml_bytes: bytes, source: str, region: str = "IN") -> list[NewsItem]:
    if len(xml_bytes) > MAX_BYTES:
        raise ValueError("feed too large")
    head = xml_bytes[:4096].lower()
    if b"<!doctype" in head or b"<!entity" in head:
        raise ValueError("feed rejected: DOCTYPE/ENTITY declarations are not allowed")
    root = ET.fromstring(xml_bytes)
    out: list[NewsItem] = []
    for it in root.iter("item"):  # RSS 2.0
        title, link = _clean(_text(it.find("title"))), _text(it.find("link"))
        if title:
            out.append(NewsItem(NewsItem.make_id(link, title), source, title, link,
                                _when(_text(it.find("pubDate"))), _clean(_text(it.find("description")))[:400], region))
    for it in root.iter(f"{_ATOM}entry"):  # Atom
        title = _clean(_text(it.find(f"{_ATOM}title")))
        link_el = it.find(f"{_ATOM}link")
        link = link_el.get("href", "") if link_el is not None else ""
        if title:
            out.append(NewsItem(NewsItem.make_id(link, title), source, title, link,
                                _when(_text(it.find(f"{_ATOM}updated")) or _text(it.find(f"{_ATOM}published"))),
                                _clean(_text(it.find(f"{_ATOM}summary")))[:400], region))
    return out


def _http_get(url: str) -> bytes:
    import httpx

    r = httpx.get(url, timeout=15, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0 (outlook-feed)"})
    r.raise_for_status()
    return r.content


class RssSource:
    def __init__(self, name: str, url: str, region: str = "IN", get: Callable[[str], bytes] | None = None) -> None:
        self.name, self.url, self.region = name, url, region
        self._get = get or _http_get

    def fetch(self) -> list[NewsItem]:
        return parse_feed(self._get(self.url), self.name, self.region)
