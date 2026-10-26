# Documentation index

Everything a developer needs to understand, run and extend QuantHawk / Algo BNF (the repo is `sarkarrichard-dev/NfBnf`). The app is an
Indian index-options workstation on the Dhan broker (NIFTY, BANKNIFTY, SENSEX) with paper-only futures, commodities and crypto lanes. It
is in **paper mode**; nothing here sends a real order until the owner arms live trading by hand.

## Read in this order

| # | Document | Read it to learn | Updated |
|---|---|---|---|
| 1 | [`../CLAUDE.md`](../CLAUDE.md) | the working rules: environment quirks, money-path care, checks before committing, strategy state | 2026-10-24 |
| 2 | [`DEVELOPER_HANDOFF.md`](DEVELOPER_HANDOFF.md) | what is **not** in git (`.env`, `memory/`), how to rebuild it, every setting name (no values), gotchas | 2026-10-24 |
| 2b | [`STRATEGY_CATALOGUE.md`](STRATEGY_CATALOGUE.md) | **every strategy**: rules, timeframe, status (paper / live-capable / dormant / retired), can it ever send an order, results snapshot, the rejected ideas, and how to add one | 2026-10-26 |
| 3 | [`LIVE_PATH_AND_RISK_RULES.md`](LIVE_PATH_AND_RISK_RULES.md) | **how a trade is entered, managed and closed**: every gate in order, every exit rule, the kill switch, tick-driven stops, paper vs live, failure behaviour, which test proves what | 2026-10-24 |
| 4 | [`RUNBOOK.md`](RUNBOOK.md) | starting and stopping, the first-trading-day verification list, the go-live checklist, emergencies, troubleshooting, routine upkeep | 2026-10-24 |
| 5 | [`CHANGELOG_2026-10-22_to_24.md`](CHANGELOG_2026-10-22_to_24.md) | every change in this stretch with commit, reason, files, tests, how to undo; the owner's decisions; corrections to earlier claims | 2026-10-24 |
| 6 | [`PRODUCT_REVIEW.md`](PRODUCT_REVIEW.md) | strengths, confirmed bugs and risks (with a status table), structural weaknesses, the staged roadmap from MVP to a scalable product | 2026-10-24 |
| 7 | [`V1_SIMPLIFICATION_PLAN.md`](V1_SIMPLIFICATION_PLAN.md) | the smallest live path the data supports, what is parked, the ordered steps and the pass/fail bar | 2026-10-24 |

## Research write-ups (evidence behind decisions)

| Document | Question answered |
|---|---|
| [`PEMA_PIVOT_TEST.md`](PEMA_PIVOT_TEST.md) | would PEMA + pivots improve the OI-flow trades? (not proven; one paper-only candidate kept) |
| [`REFERENCE_REPOS.md`](REFERENCE_REPOS.md) | every outside repository the owner has shared, its role, and reviews of Kronos (tested: no edge) and YouPI-PG (not suitable) |
| [`../STATUS.md`](../STATUS.md) | where things stand today and what is next |
| [`../guides/Strategy Guide.md`](../guides/Strategy%20Guide.md) | plain-language guide to the strategies, stops and safety checks |
| [`../START HERE.md`](../START%20HERE.md), [`../README.md`](../README.md) | first-run setup for the owner |
| `../.planning/` | the 10-phase roadmap, per-phase plans and the codebase notes (`.planning/codebase/CONCERNS.md`, `ARCHITECTURE.md`, ...) |

## Where the code lives (one line each)

- `index_ai/` - the backend (FastAPI): `server.py` (routes), `scanner.py` (the loops), `planner.py` / `strategies/` (signals), `plan_builder.py`,
  `executor.py` + `execution_safety.py` (entry gates), `dhan_orders.py` (broker orders), `exit.py` + `trailing.py` + `position_exits.py`
  (exits), `risk.py` + `risk_manager.py` + `risk_policy.py` (limits), `tick_feed.py` (websocket), `learning.py` (journal), `market_log.py`
  (recorded data), `strategy_lab.py` (candidate replays)
- `crypto/`, `commodities/` - the other paper lanes
- `dashboard/` - the React / Vite UI (`npm --prefix dashboard run build` after any change; it is served from `dashboard/dist`)
- `scripts/` - backtests, data pulls, research (`lab_pema_pivot.py`, `decisions_today.py`, ...)
- `tests/` - about 1,170 tests; `python -m pytest -q`
- `reference/openalgo/` - read-only submodule: check it before implementing any Dhan protocol detail
- `memory/` - **not in git**: the private journals, recorded option chains and models (see the handoff doc)

## Keeping these current

When behaviour changes: update `LIVE_PATH_AND_RISK_RULES.md` and `CLAUDE.md`, add a dated entry to a changelog, tick the status table in
`PRODUCT_REVIEW.md`, and keep `STATUS.md` honest. When a number or rule comes from the owner, record the date and the words in the
changelog's decisions table so it is not re-litigated.
