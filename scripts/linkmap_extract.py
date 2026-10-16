"""Extract company relationships from filings you've downloaded, then review them.

Folder layout (one folder per NSE symbol, any number of documents each):

    filings/
      MARUTI/concall_q2fy26.pdf
      MOTHERSON/annual_report_fy25.txt

    python -m scripts.linkmap_extract run filings/        # LLM extraction -> candidates
    python -m scripts.linkmap_extract review              # what's new / what backs the seed
    python -m scripts.linkmap_extract apply --only new    # write accepted ones to sourced.txt

Needs GEMINI_API_KEY (free tier) or ANTHROPIC_API_KEY in your environment and, for
PDFs, ``pip install pypdf``. Every candidate carries a verbatim quote that was checked
against the document. Restart the server afterwards so the dashboard picks up sourced.txt.
"""

from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path

from index_ai import llm
from investing.linkmap import extract, graph


def _show(rows: list[dict], limit: int) -> None:
    for r in rows[:limit]:
        arrow = f"{r['src']} > {r['dst']}" if "src" in r else f"{r['owner']} ~ {r['counterparty']}"
        print(f"[{r['status']:<15}] {arrow:<28} s{r['strength']} {r['relation']:<8} {r['doc']}")
        print(f'    "{r["quote"][:200]}"')


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("folder", type=Path)
    r.add_argument("--limit-docs", type=int, default=None, help="cap documents this run (cost control)")
    v = sub.add_parser("review")
    v.add_argument("--status", default=None, help="new | backs_seed | already_sourced | unresolved")
    v.add_argument("--limit", type=int, default=50)
    a = sub.add_parser("apply")
    a.add_argument("--only", default="new", help="new | backs_seed (default: new)")
    args = ap.parse_args()

    g = graph.load()
    if args.cmd == "run":
        if not llm.enabled():
            raise SystemExit("Set GEMINI_API_KEY (free) or ANTHROPIC_API_KEY first.")
        print(extract.process_dir(args.folder, g, llm.ask, limit_docs=args.limit_docs))
    else:
        rows = extract.review(g, extract.load_candidates())
        if args.cmd == "review":
            print(dict(Counter(x["status"] for x in rows)))
            _show([x for x in rows if not args.status or x["status"] == args.status], args.limit)
        else:
            picked = [x for x in rows if x["status"] == args.only]
            print(f"wrote {extract.apply(picked)} link(s) to {graph.SOURCED_PATH}")


if __name__ == "__main__":
    main()
