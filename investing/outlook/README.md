# Outlook — news, results and a brain, wired into the link map

Read-only research. Nothing here can place an order or touch the journal.

```
 sources.txt ──► sources/rss.py ─┐                      (BLOOD: data comes in)
 yfinance results ──────────────┤
                                ▼
                 store.py  (BONES: SQLite — items, signals, results, beats, hints)
                                │
              heartbeat.py (HEARTBEAT: one pass, every stage isolated, recorded)
                                │
        brain/rules.py ─ or ─ brain/llm.py     tag a headline → signals     (BRAIN, reading)
        brain/results.py                        quarterly numbers → verdict
        brain/propagate.py                      signals → link map → per-stock lean
                                │
              outlook.py  →  api.py  →  Terminal "OUTLOOK" panel           (FLESH)
                                │
              scoreboard.py  (CONSCIENCE: grade yesterday's hints against later prices)
```

| Layer | File | Needs a key / internet? |
|---|---|---|
| Skeleton (shapes) | `models.py` | no |
| Bones | `store.py` | no |
| Blood | `sources/`, `sources.txt` | internet (RSS, Yahoo) |
| Heartbeat | `heartbeat.py`, `scripts/outlook_beat.py`, "run heartbeat" button | no |
| Brain, no key | `brain/rules.py`, `brain/results.py`, `brain/propagate.py` | no |
| Brain, smart | `brain/llm.py` | `GEMINI_API_KEY` or `ANTHROPIC_API_KEY` |
| Conscience | `scoreboard.py` | Dhan prices |

## Turning it on
1. `python -m scripts.outlook_beat` (or the dashboard button) — pulls feeds, tags, stores.
2. Optional: `OUTLOOK_WATCH=MARUTI,TCS,...` also pulls quarterly results (`pip install yfinance`)
   and logs a daily hint per stock for the scoreboard.
3. Optional: set an LLM key; the brain switches from keyword rules to the LLM automatically and
   falls back to rules per headline if a call fails.

## Extending
- New news source: anything with `name` and `fetch() -> list[NewsItem]` (see `sources/base.py`).
- New macro driver: add `D`/`E` lines to `../linkmap/seed.txt`, then a rule in `brain/rules.py`.
- Tune: `propagate.py` constants (half-lives, partner damping, lean threshold) are starting points.

## Honest limits
Headline sentiment alone is a weak predictor and mostly priced in; the partner links are where a
lag might exist. Treat the lean as "what to look at", and let the scoreboard say whether it earns
more than that.
