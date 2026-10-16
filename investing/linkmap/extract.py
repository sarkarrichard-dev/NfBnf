"""Pull supplier/customer/group relationships out of filing text with an LLM.

Pipeline (all local, nothing here touches orders or the journal):

1. ``process_dir`` reads ``<dir>/<SYMBOL>/*.txt|*.pdf`` — concall transcripts,
   annual-report extracts, anything where a company names its customers,
   suppliers or group companies — and asks the LLM for relationships.
2. Every claim must carry a **verbatim quote** that is really in the document.
   Quotes that aren't are dropped, so the model can't invent a link.
3. Counterparty names are resolved to NSE symbols in the graph; unresolved ones
   are kept (with the name) for review rather than guessed.
4. Candidates go to ``memory/linkmap/candidates.jsonl``. ``review`` lists the new
   ones; ``apply`` writes the accepted ones to ``sourced.txt``.

The LLM call is injectable (``ask``) so tests never hit the network; the default
is ``index_ai.llm.ask`` (Gemini free tier or Anthropic, whichever key is set).
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from pathlib import Path

from investing.linkmap.graph import SOURCED_PATH, Graph

CHUNK_CHARS = 12_000
CHUNK_OVERLAP = 600

SYSTEM = (
    "You extract business relationships between listed Indian companies from filing text. "
    "Reply with JSON only. Never infer a relationship that the text does not state."
)

PROMPT = """Company that published this document: {owner} ({owner_name}).

From the text below, list every relationship it states between {owner} and another company:
- "customer": the other company BUYS from {owner}
- "supplier": the other company SUPPLIES {owner}
- "group": parent / subsidiary / associate / same promoter group

Return a JSON array (possibly empty). Each item:
{{"counterparty": "<name as written>", "relation": "customer|supplier|group",
  "materiality": "major|named|minor", "share_pct": <number or null>,
  "quote": "<exact sentence or phrase copied from the text that states it>"}}

materiality: "major" if the text calls it a key/largest/significant relationship or gives a
share of revenue/purchases of 10% or more; "named" if simply named as a customer/supplier;
"minor" if mentioned in passing. The quote MUST be copied word for word from the text.
Skip generic mentions ("our customers include automobile makers") with no company named.

TEXT:
{text}
"""

_SUFFIX = re.compile(
    r"\b(limited|ltd|inc|corp|corporation|pvt|private|plc|company|co|india|industries|the)\b"
)

# source of truth for how relations map to links: (owner, counterparty) -> L src>dst
#   customer: counterparty buys from owner  -> when counterparty does well, OWNER benefits
#   supplier: counterparty supplies owner   -> when OWNER does well, COUNTERPARTY benefits
#   group:    both directions
_STRENGTH = {"major": 3, "named": 2, "minor": 1}


def _norm(s: str) -> str:
    s = re.sub(r"[^a-z0-9& ]+", " ", s.lower())
    s = _SUFFIX.sub(" ", s)
    return " ".join(s.split())


def _squash(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().lower()


def build_resolver(g: Graph) -> Callable[[str], str | None]:
    by_name: dict[str, str] = {}
    for n in g.nodes.values():
        by_name[_norm(n.name)] = n.symbol
        by_name[n.symbol.lower()] = n.symbol
    # first word of a name is a decent alias only when it is long and unique
    firsts: dict[str, list[str]] = {}
    for n in g.nodes.values():
        w = _norm(n.name).split(" ")[0] if _norm(n.name) else ""
        if len(w) >= 5:
            firsts.setdefault(w, []).append(n.symbol)

    def resolve(name: str) -> str | None:
        k = _norm(name)
        if k in by_name:
            return by_name[k]
        w = k.split(" ")[0] if k else ""
        hits = firsts.get(w, [])
        return hits[0] if len(hits) == 1 else None

    return resolve


def chunks(text: str) -> list[str]:
    text = text.strip()
    if len(text) <= CHUNK_CHARS:
        return [text] if text else []
    out, i = [], 0
    while i < len(text):
        out.append(text[i : i + CHUNK_CHARS])
        i += CHUNK_CHARS - CHUNK_OVERLAP
    return out


def parse_reply(reply: str) -> list[dict]:
    """Tolerant JSON-array parse: models wrap answers in prose or code fences."""
    m = re.search(r"\[.*\]", reply, re.DOTALL)
    if not m:
        return []
    try:
        data = json.loads(m.group(0))
    except ValueError:
        return []
    return [d for d in data if isinstance(d, dict)]


def _strength(item: dict) -> int:
    pct = item.get("share_pct")
    if isinstance(pct, (int, float)):
        return 3 if pct >= 10 else 2 if pct >= 3 else 1
    return _STRENGTH.get(str(item.get("materiality")), 1)


def extract_text(
    owner: str,
    text: str,
    g: Graph,
    ask: Callable[..., str | None],
    *,
    doc: str = "",
) -> tuple[list[dict], int]:
    """Candidates found in ``text`` and the number of LLM calls that failed."""
    resolve = build_resolver(g)
    owner = owner.upper()
    owner_name = g.nodes[owner].name if owner in g.nodes else owner
    squashed = _squash(text)
    found: dict[tuple, dict] = {}
    failed = 0
    for chunk in chunks(text):
        reply = ask(SYSTEM, PROMPT.format(owner=owner, owner_name=owner_name, text=chunk), max_tokens=1500)
        if reply is None:
            failed += 1
            continue
        for item in parse_reply(reply):
            rel = str(item.get("relation", "")).lower()
            name = str(item.get("counterparty", "")).strip()
            quote = str(item.get("quote", "")).strip()
            if rel not in ("customer", "supplier", "group") or not name or len(quote) < 15:
                continue
            if _squash(quote) not in squashed:  # the model must not invent evidence
                continue
            sym = resolve(name)
            if sym == owner:
                continue
            cand = {
                "owner": owner,
                "counterparty": name,
                "symbol": sym,
                "relation": rel,
                "strength": _strength(item),
                "quote": quote,
                "doc": doc,
            }
            key = (owner, sym or name.lower(), rel)
            if key not in found or cand["strength"] > found[key]["strength"]:
                found[key] = cand
    return list(found.values()), failed


def to_links(c: dict) -> list[tuple[str, str]]:
    """The directed (src, dst) pairs a candidate implies; empty if the counterparty is unknown."""
    if not c.get("symbol"):
        return []
    o, s = c["owner"], c["symbol"]
    if c["relation"] == "customer":
        return [(s, o)]
    if c["relation"] == "supplier":
        return [(o, s)]
    return [(o, s), (s, o)]


def format_line(c: dict, src: str, dst: str) -> str:
    quote = c["quote"].replace("|", "/").replace("\n", " ")
    doc = c.get("doc") or "filing"
    return f"L {src} > {dst} | + | {c['strength']} | sourced:{c['relation']} | \"{quote}\" ({doc})"


# ---------------------------------------------------------------- files


def read_doc(path: Path) -> str:
    if path.suffix.lower() == ".pdf":
        try:
            from pypdf import PdfReader
        except ImportError as exc:  # pragma: no cover - user's machine
            raise RuntimeError("pypdf is not installed — run: pip install pypdf") from exc
        return "\n".join((pg.extract_text() or "") for pg in PdfReader(str(path)).pages)
    return path.read_text(encoding="utf-8", errors="ignore")


def _digest(path: Path) -> str:
    return hashlib.sha1(path.read_bytes()).hexdigest()


def candidates_path() -> Path:
    from index_ai.config import MEMORY_DIR

    return MEMORY_DIR / "linkmap" / "candidates.jsonl"


def state_path() -> Path:
    return candidates_path().with_name("extract_state.json")


def _load_state() -> dict:
    try:
        return json.loads(state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def load_candidates() -> list[dict]:
    p = candidates_path()
    if not p.is_file():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
    return out


def process_dir(
    root: Path,
    g: Graph,
    ask: Callable[..., str | None],
    *,
    limit_docs: int | None = None,
) -> dict:
    """Extract from every new document under ``root/<SYMBOL>/``; returns a summary."""
    state = _load_state()
    summary = {"docs": 0, "skipped": 0, "unknown_owner": [], "failed_calls": 0, "candidates": 0}
    new: list[dict] = []
    for owner_dir in sorted(p for p in root.iterdir() if p.is_dir()):
        owner = owner_dir.name.upper()
        if owner not in g.nodes:
            summary["unknown_owner"].append(owner_dir.name)
            continue
        for f in sorted(owner_dir.iterdir()):
            if f.suffix.lower() not in (".txt", ".pdf", ".md"):
                continue
            d = _digest(f)
            if state.get(f"{owner}/{f.name}") == d:
                summary["skipped"] += 1
                continue
            if limit_docs is not None and summary["docs"] >= limit_docs:
                break
            cands, failed = extract_text(owner, read_doc(f), g, ask, doc=f.name)
            summary["docs"] += 1
            summary["failed_calls"] += failed
            new.extend(cands)
            if not failed:  # a doc with failed calls is retried next run
                state[f"{owner}/{f.name}"] = d
    if new:
        p = candidates_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as fh:
            for c in new:
                fh.write(json.dumps(c) + "\n")
    state_path().parent.mkdir(parents=True, exist_ok=True)
    state_path().write_text(json.dumps(state, indent=1), encoding="utf-8")
    summary["candidates"] = len(new)
    return summary


def review(g: Graph, cands: list[dict]) -> list[dict]:
    """Annotate each candidate: is it new, does it back an existing seed link, or is it unresolved."""
    existing = {(lk.src, lk.dst): lk for lk in g.links}
    rows = []
    for c in cands:
        pairs = to_links(c)
        if not pairs:
            rows.append({**c, "status": "unresolved"})
            continue
        for src, dst in pairs:
            lk = existing.get((src, dst))
            if lk is None:
                status = "new"
            elif lk.kind.startswith("sourced"):
                status = "already_sourced"
            else:
                status = "backs_seed"
            rows.append({**c, "src": src, "dst": dst, "status": status})
    return rows


def apply(rows: list[dict], *, path: Path = SOURCED_PATH) -> int:
    """Append accepted candidate rows to ``sourced.txt``; returns lines written."""
    have = set()
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            m = re.match(r"L (\S+) > (\S+) \|", line)
            if m:
                have.add((m.group(1), m.group(2)))
    n = 0
    with path.open("a", encoding="utf-8") as fh:
        for r in rows:
            key = (r["src"], r["dst"])
            if key in have:
                continue
            fh.write(format_line(r, r["src"], r["dst"]) + "\n")
            have.add(key)
            n += 1
    return n
