"""Score every seed link against real price history; writes memory/linkmap/validation.json.

    pip install yfinance
    python -m scripts.linkmap_validate [--days 1100]

Run from the repo root on your own machine (needs internet to Yahoo Finance).
Read-only for the trading system: it never touches orders or the journal.
"""

from __future__ import annotations

import argparse
from collections import Counter

from investing.linkmap import graph, validate


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--days", type=int, default=1100, help="price history to use (calendar days)")
    args = ap.parse_args()

    g = graph.load()
    result = validate.run(g, validate.yfinance_provider, args.days)
    path = validate.save_validation(result)

    for section in ("links", "effects"):
        counts = Counter(v["verdict"] for v in result[section].values())
        print(f"{section}: {dict(counts)}")
    if result["missing_symbols"]:
        print("no price data for:", ", ".join(result["missing_symbols"]))
    print("wrote", path)


if __name__ == "__main__":
    main()
