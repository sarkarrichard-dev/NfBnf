"""Remove the phantom crypto trades created by the 2026-10-26 replay bug.

After a long outage, smc_retest_4h / alphatrend_4h replayed days of missed 4h bars as if they were live (fixed in
crypto/strategies, see tests/test_crypto_catchup.py). That wrote journal rows for trades that never existed (an entry from
21 Oct "taken" on 26 Oct, over and over) and left phantom positions open. A phantom is recognisable because the signal bar
(``entry_time``) is far older than the moment the lane opened the position (``opened_at``): a real trade of these strategies
opens within a few hours of its signal bar.

  python -m scripts.repair_crypto_replay            # dry run: shows what would change, touches nothing
  python -m scripts.repair_crypto_replay --apply    # backs both files up, then removes the phantoms

Stop the server first (it rewrites crypto_state.json every scan); --apply refuses while it answers, unless --force.
"""

from __future__ import annotations

import json
import shutil
import sys
import urllib.request
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from crypto import journal
from index_ai.atomic_io import atomic_write_json

STRATEGIES = frozenset({"smc_retest_4h", "alphatrend_4h"})  # the two that replay history; others are never touched
MAX_GAP_H = 72.0  # signal bar -> lane open; real trades are within hours (the longest seen in the whole journal: 2h)


def _t(raw: Any) -> datetime | None:
    if not raw:
        return None
    try:
        t = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def is_phantom(strategy: Any, entry_time: Any, opened_at: Any) -> bool:
    a, b = _t(entry_time), _t(opened_at)
    return bool(strategy in STRATEGIES and a and b and (b - a).total_seconds() > MAX_GAP_H * 3600.0)


def plan(rows: list[dict[str, Any]], state: dict[str, Any]) -> dict[str, Any]:
    """What to remove: journal rows, and (slot key) positions in the lane state."""
    bad_rows = [r for r in rows if is_phantom(r.get("strategy"), r.get("entry_time"), r.get("opened_at"))]
    bad_slots = []
    for key, slot in state.items():
        if not isinstance(slot, dict):
            continue
        pos = slot.get("position") or {}
        spos = (slot.get("strategy") or {}).get("position") or {}
        strat = key.split(":", 1)[0]
        if pos and is_phantom(strat, pos.get("entry_time"), pos.get("opened_at")):
            bad_slots.append(key)
        elif spos and not pos and strat in STRATEGIES and _stale_strategy_only(spos, key, state):
            bad_slots.append(key)
    return {
        "rows": bad_rows,
        "slots": sorted(set(bad_slots)),
        "pnl_usd": round(sum(float(r.get("pnl_usd") or 0) for r in bad_rows), 2),
    }


def _stale_strategy_only(spos: dict[str, Any], key: str, state: dict[str, Any]) -> bool:
    """A strategy-side position with no lane position (the lane rejected the entry mid-loop). Phantom when its
    entry is far older than the cursor the strategy has reached."""
    last = _t(((state.get(key) or {}).get("strategy") or {}).get("last_ts"))
    entry = _t(spos.get("entry_time"))
    return bool(last and entry and (last - entry).total_seconds() > MAX_GAP_H * 3600.0)


def apply(rows: list[dict[str, Any]], state: dict[str, Any], found: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    bad = {id(r) for r in found["rows"]}
    kept = [r for r in rows if id(r) not in bad]
    for key in found["slots"]:
        state[key]["position"] = None
        if isinstance(state[key].get("strategy"), dict):
            state[key]["strategy"]["position"] = None
    return kept, state


def _read_rows(path: Path) -> list[dict[str, Any]]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                rows.append(json.loads(line))
            except ValueError:
                rows.append({"_unparsed": line})  # never drop a line we could not read
    return rows


def _write_rows(path: Path, rows: list[dict[str, Any]]) -> None:
    tmp = path.with_suffix(".jsonl.tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(r["_unparsed"] + "\n" if "_unparsed" in r else json.dumps(r, default=str) + "\n")
    tmp.replace(path)


def _server_is_up() -> bool:
    try:
        urllib.request.urlopen("http://127.0.0.1:8000/api/health", timeout=2)
        return True
    except Exception:
        return False


def main(argv: list[str]) -> int:
    do_apply, force = "--apply" in argv, "--force" in argv
    rows = _read_rows(journal.JOURNAL_PATH) if journal.JOURNAL_PATH.is_file() else []
    state = journal.load_state()
    found = plan(rows, state)
    print(f"journal rows: {len(rows)} | phantom rows: {len(found['rows'])} | pnl they booked: {found['pnl_usd']:+,.2f} USD")
    by = Counter(
        (r.get("strategy"), r.get("asset"), str(r.get("entry_time"))[:16], r.get("entry_price")) for r in found["rows"]
    )
    for (strat, asset, et, px), n in sorted(by.items()):
        print(f"   {n:3d} x {strat} {asset}  signal {et} @ {px}")
    print(f"phantom open positions: {found['slots'] or 'none'}")
    if not do_apply:
        print("dry run: nothing changed. Re-run with --apply (server stopped) to remove them.")
        return 0
    if not (found["rows"] or found["slots"]):
        print("nothing to repair.")
        return 0
    if _server_is_up() and not force:
        print("REFUSING: the server is running and rewrites crypto_state.json every scan. Stop it first (or --force).")
        return 2
    backup = journal.CRYPTO_MEMORY / "backups" / f"crypto-replay-repair-{datetime.now():%Y%m%d-%H%M%S}"
    backup.mkdir(parents=True, exist_ok=True)
    for p in (journal.JOURNAL_PATH, journal.STATE_PATH):
        if p.is_file():
            shutil.copy2(p, backup / p.name)
    kept, new_state = apply(rows, state, found)
    _write_rows(journal.JOURNAL_PATH, kept)
    atomic_write_json(journal.STATE_PATH, new_state)
    print(f"done. removed {len(found['rows'])} rows and cleared {len(found['slots'])} positions. Backup: {backup}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
