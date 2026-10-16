"""Run the outlook heartbeat from the command line (or a Windows Task Scheduler job).

    python -m scripts.outlook_beat                 # one beat
    python -m scripts.outlook_beat --loop 1800     # a beat every 30 minutes

Set OUTLOOK_WATCH=MARUTI,TCS,... to also pull quarterly results (needs yfinance) and log a daily
hint per stock for the scoreboard. A GEMINI_API_KEY or ANTHROPIC_API_KEY switches the brain from
keyword rules to an LLM; with neither it still runs on rules.
"""

from __future__ import annotations

import argparse
import json
import time

from investing.outlook.api import _beat, _brain


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--loop", type=int, default=0, help="seconds between beats (0 = once)")
    args = ap.parse_args()
    print("brain:", _brain()[1])
    while True:
        s = _beat()
        bad = {k: v.get("error") for k, v in s["sources"].items() if not v.get("ok")}
        print(json.dumps({k: s[k] for k in ("tagged", "signals", "llm_fallbacks", "seconds")}), "| failed sources:", bad or "none")
        if not args.loop:
            break
        time.sleep(args.loop)


if __name__ == "__main__":
    main()
