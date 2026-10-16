"""BONES — one SQLite file holding everything the outlook system remembers.

Items (headlines), signals (what the brain made of them), quarterly results,
heartbeats (one row per pipeline run) and the hint log the scoreboard grades.
Synchronous by design: call it from threads (``asyncio.to_thread``) or the CLI,
never straight from an ``async def`` handler.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterable
from pathlib import Path

from investing.outlook.models import NewsItem, Signal, now_iso

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
  id TEXT PRIMARY KEY, source TEXT, title TEXT, url TEXT, published TEXT,
  summary TEXT, region TEXT, fetched_at TEXT, tagged INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS signals (
  id INTEGER PRIMARY KEY AUTOINCREMENT, item_id TEXT, kind TEXT, entity_kind TEXT,
  entity TEXT, direction INTEGER, magnitude INTEGER, reason TEXT, tagger TEXT, ts TEXT);
CREATE INDEX IF NOT EXISTS signals_ts ON signals(ts);
CREATE TABLE IF NOT EXISTS results (
  symbol TEXT PRIMARY KEY, period TEXT, payload TEXT, score REAL, label TEXT, ts TEXT);
CREATE TABLE IF NOT EXISTS beats (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, payload TEXT);
CREATE TABLE IF NOT EXISTS hints (
  day TEXT, symbol TEXT, lean REAL, label TEXT, PRIMARY KEY (day, symbol));
"""


def db_path() -> Path:
    from index_ai.config import MEMORY_DIR

    return MEMORY_DIR / "linkmap" / "outlook.sqlite"


class Store:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or db_path()
        self._lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            c.executescript(SCHEMA)

    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.path, timeout=10)
        c.row_factory = sqlite3.Row
        return c

    # ---- items
    def add_items(self, items: Iterable[NewsItem]) -> int:
        """Insert unseen items; returns how many were new."""
        new = 0
        with self._lock, self._conn() as c:
            for it in items:
                cur = c.execute(
                    "INSERT OR IGNORE INTO items (id,source,title,url,published,summary,region,fetched_at)"
                    " VALUES (?,?,?,?,?,?,?,?)",
                    (it.id, it.source, it.title, it.url, it.published, it.summary, it.region, now_iso()),
                )
                new += cur.rowcount
        return new

    def untagged(self, limit: int = 500) -> list[NewsItem]:
        with self._conn() as c:
            rows = c.execute(
                "SELECT * FROM items WHERE tagged=0 ORDER BY published DESC LIMIT ?", (limit,)
            ).fetchall()
        return [_item(r) for r in rows]

    def mark_tagged(self, ids: Iterable[str]) -> None:
        with self._lock, self._conn() as c:
            c.executemany("UPDATE items SET tagged=1 WHERE id=?", [(i,) for i in ids])

    def recent_items(self, limit: int = 50) -> list[dict]:
        with self._conn() as c:
            rows = c.execute(
                "SELECT * FROM items ORDER BY published DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def items_by_ids(self, ids: Iterable[str]) -> dict[str, dict]:
        ids = list(ids)
        if not ids:
            return {}
        with self._conn() as c:
            rows = c.execute(
                f"SELECT * FROM items WHERE id IN ({','.join('?' * len(ids))})", ids
            ).fetchall()
        return {r["id"]: dict(r) for r in rows}

    # ---- signals
    def add_signals(self, signals: Iterable[Signal]) -> int:
        n = 0
        with self._lock, self._conn() as c:
            for s in signals:
                c.execute(
                    "INSERT INTO signals (item_id,kind,entity_kind,entity,direction,magnitude,reason,tagger,ts)"
                    " VALUES (?,?,?,?,?,?,?,?,?)",
                    (s.item_id, s.kind, s.entity_kind, s.entity, s.direction, s.magnitude, s.reason, s.tagger, s.ts),
                )
                n += 1
        return n

    def signals_since(self, ts_iso: str) -> list[Signal]:
        with self._conn() as c:
            rows = c.execute("SELECT * FROM signals WHERE ts>=? ORDER BY ts DESC", (ts_iso,)).fetchall()
        return [
            Signal(r["item_id"], r["kind"], r["entity_kind"], r["entity"], r["direction"],
                   r["magnitude"], r["reason"], r["tagger"], r["ts"])
            for r in rows
        ]

    # ---- results
    def get_result(self, symbol: str) -> dict | None:
        with self._conn() as c:
            r = c.execute("SELECT * FROM results WHERE symbol=?", (symbol,)).fetchone()
        return None if r is None else {**dict(r), "payload": json.loads(r["payload"])}

    def put_result(self, symbol: str, period: str, payload: dict, score: float, label: str) -> None:
        with self._lock, self._conn() as c:
            c.execute(
                "INSERT OR REPLACE INTO results (symbol,period,payload,score,label,ts) VALUES (?,?,?,?,?,?)",
                (symbol, period, json.dumps(payload), score, label, now_iso()),
            )

    # ---- heartbeats
    def record_beat(self, summary: dict) -> None:
        with self._lock, self._conn() as c:
            c.execute("INSERT INTO beats (ts,payload) VALUES (?,?)", (now_iso(), json.dumps(summary)))

    def last_beat(self) -> dict | None:
        with self._conn() as c:
            r = c.execute("SELECT * FROM beats ORDER BY id DESC LIMIT 1").fetchone()
        return None if r is None else {"ts": r["ts"], **json.loads(r["payload"])}

    def counts(self) -> dict:
        with self._conn() as c:
            return {
                t: c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                for t in ("items", "signals", "results", "beats", "hints")
            }

    # ---- hint log (scoreboard)
    def log_hint(self, day: str, symbol: str, lean: float, label: str) -> None:
        with self._lock, self._conn() as c:
            c.execute("INSERT OR IGNORE INTO hints VALUES (?,?,?,?)", (day, symbol, lean, label))

    def hints(self) -> list[dict]:
        with self._conn() as c:
            return [dict(r) for r in c.execute("SELECT * FROM hints ORDER BY day").fetchall()]


def _item(r: sqlite3.Row) -> NewsItem:
    return NewsItem(r["id"], r["source"], r["title"], r["url"], r["published"], r["summary"], r["region"])
