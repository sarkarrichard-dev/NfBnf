---
phase: 05-tenant-isolation-foundation
plan: 10
subsystem: testing
tags: [multi-tenancy, isolation, phase-gate, docs, pytest-subprocess]

requires:
  - phase: 05-tenant-isolation-foundation
    provides: plans 01-09 (tenant home, shared read-only, size limits, pause, notices)
provides:
  - test_two_subscribers_side_by_side, the D-06 headline proof across every Phase 5 mechanism
  - full-suite phase gate measured against the 05-01 baseline
  - second-subscriber set-up guide, CONCERNS note, measured numbers in CLAUDE.md
affects: [phase-06-broker-vault, phase-07-per-subscriber-arming, phase-10-sebi]

actuals:
  tokens: 14000
  tasks: 3
  commits: 2

tech-stack:
  added: []
  patterns:
    - "Headline isolation test: three real processes (tenant 2, tenant 3, a restarted tenant 2) with a barrier file, no server import, explicit env"

key-files:
  created: []
  modified:
    - tests/test_tenant_isolation.py
    - deploy/README-cloud.md
    - .planning/codebase/CONCERNS.md
    - CLAUDE.md

key-decisions:
  - "No Phase 5 code change was needed: the headline test passed on its first run, so no assertion was loosened and no production file was touched"
  - "CLAUDE.md ruff line now says 0 errors (measured), keeping the existing git stash advice"

requirements-completed: [ISOL-01, ISOL-02, ISOL-03, ISOL-04]

coverage:
  - id: D1
    description: "Tenant 2's stopped day, tripped India and crypto kill switches, .env disarm, pause, size changes and journal rows never appear in tenant 3, and tenant 3's size changes never appear in tenant 2"
    requirement: ISOL-01
    verification:
      - kind: integration
        ref: "tests/test_tenant_isolation.py#test_two_subscribers_side_by_side"
        status: pass
    human_judgment: false
  - id: D2
    description: "Eight threads of concurrent absolute size updates per subscriber each keep their own values, an intact database and their .env sentinel; over-limit attempts are all refused"
    requirement: ISOL-02
    verification:
      - kind: integration
        ref: "tests/test_tenant_isolation.py#test_two_subscribers_side_by_side"
        status: pass
    human_judgment: false
  - id: D3
    description: "A fresh tenant 2 process still sees its pause and its stopped notice; a fresh tenant 3 with no model is not blocked by the crypto ML gate"
    requirement: ISOL-03
    verification:
      - kind: integration
        ref: "tests/test_tenant_isolation.py#test_two_subscribers_side_by_side"
        status: pass
    human_judgment: false
  - id: D4
    description: "Full suite has no failure outside the 05-01 baseline; ruff 0; 14 locks; money path and arming lines unchanged"
    requirement: ISOL-04
    verification:
      - kind: command
        ref: "python -m pytest -q -p no:cacheprovider --deselect tests/test_commodities.py::test_lane_plumbing_open_then_close"
        status: pass
    human_judgment: false
  - id: D5
    description: "Richard's no-arming end-of-phase look (pause switch, pretend second subscriber on port 8001) and the first-subscriber size question"
    requirement: ISOL-01
    human_judgment: true
    rationale: "Visual and operational check on Richard's own dashboard; nothing here can be asserted by a test"

duration: 25min
completed: 2026-10-17
status: complete
---

# Phase 5 Plan 10: Headline two-subscriber test, docs and phase gate Summary

**One test runs two real subscribers side by side (plus a restarted one) and proves the whole phase at once: a stopped day, tripped kill switches, a pause and size changes in tenant 2 never reach tenant 3; the full suite is 1,082 passed / 0 failed against a 980/0 baseline.**

## Accomplishments

- `test_two_subscribers_side_by_side` (tests/test_tenant_isolation.py): tenant 2 (max 2 lots, $40) and tenant 3 (max 4 lots, $80) start together, each does 8 threads x 20 absolute size updates from its own value sets (one in five an over-limit attempt that must be refused). Tenant 2 then sets lots to 1 (exact 9,000 rupee day), journals a -6,000 India live loss and a -40 USD crypto live loss (9,520 > 9,000, STOPPED), pauses, and calls `live_gate()`. Tenant 3 reads after a barrier. A third process, a brand-new tenant 2, reads again. Asserted both ways (see the plan's behaviour list); all pass. Also pins research A3: a fresh subscriber with `CRYPTO_ML_GATE=true` and no model is allowed.
- Phase gate measured (below). Docs written from the measured numbers.

## Phase gate results

| Check | Result | Baseline (05-01) |
|---|---|---|
| Full suite (`python -m pytest -q -p no:cacheprovider --deselect tests/test_commodities.py::test_lane_plumbing_open_then_close`) | **1082 passed, 0 failed**, 1 deselected, 2 warnings, 305.73 s | 980 passed, 0 failed, 223.21 s |
| Failing test ids | **none** (baseline also none) | none |
| `tests/test_trade_brain.py::test_crypto_track_record_rule_reads_the_crypto_journal` | passed in the full run, and 13/13 in its own file; no diagnosis needed | passed |
| Lock count (`threading.Lock()/RLock()` in index_ai, crypto) | **14** | 14 |
| `ruff check index_ai/ crypto/ investing/ commodities/ scripts/` | **All checks passed** (0) | clean |
| `tests/test_live_arming.py tests/test_admin_auth.py tests/test_dashboard_password.py` | 41 passed | n/a |
| `npm --prefix dashboard run build` | built OK | n/a |
| `npx tsc --noEmit -p tsconfig.app.json` | exit 0 | n/a |
| `npx eslint .` | 15 problems (13 errors, 2 warnings) = the ceiling of 15 | n/a |
| Money-path diff since `3e80bb3` (create phase plan) AND since `fb277e2` (revise phase plan) over the 15 files in the plan's list | **empty** (`git diff --quiet` exit 0) | n/a |
| config.py arming diff (`def`/ARM_LIVE_PHRASE/TOGGLEABLE_FLAGS/ALLOW_LIVE_TRADING/TRADING_MODE in changed lines) | **0** | n/a |

The duration is higher than the baseline's because the dashboard build, ruff and the reviewer greps ran while the suite was running; 1,082 vs 980 is 102 more tests (plans 01-09 plus the headline test), all passing. It is not a regression signal.

Note on the money-path diff: `crypto/charges.py` (not in the plan's list of 15 money-path files, but it is crypto cost-model code) did change over the phase, in plan 05-04. I read the whole diff: the spread and funding sample *paths* now point at `CRYPTO_SHARED`, and the two sample-writing functions return early when `SHARED_READ_ONLY`. No fee, slippage or cost calculation changed. Judged not a defect.

## Reviewer checklists (applied by hand: the executor has no subagent tool; the orchestrator also runs the real reviewers)

**trading-safety-reviewer** (config.py path block, server.py lots/tenant handlers and password refusal, tenant_api.py, trade_lots.py, crypto/config.py, crypto/api.py, lane gates):
1. Blocking I/O on the event loop: `GET/POST /api/settings/lots` (`to_thread`, server.py), `GET /api/tenant/status` and `POST /api/tenant/pause` (`to_thread`, tenant_api.py) are all off-loop. Clean.
2. Read-modify-write: tenant pause is an absolute overwrite; lots POST sends absolute values, the delta path still takes `_LOTS_LOCK` (pre-existing); the concurrent test proves no lost update. Clean.
3. Live-arming interlock: config.py changed lines contain no `def`, no arming constant, no `TOGGLEABLE_FLAGS`, no `ALLOW_LIVE_TRADING`/`TRADING_MODE` line (0). Subscriber password refusal added at import (server.py). Clean.
4. Cost model: only the crypto/charges.py path/guard change above. Clean.
5. Order sequencing: dhan_orders.py not touched. Clean.
Findings: none needing a fix.

**test-isolation-reviewer** (every new tests/test_tenant_*.py, tests/_tenant_worker.py, conftest change):
1. Telegram: `_tenant_worker.tenant_env` and the password-test env builder strip `TELEGRAM_*`; the only other mention is a fake source-file string in tests/test_tenant_admin.py written to `tmp_path` (never exported to the environment). The headline test additionally replaces `notify.send/alert` in each child. Clean.
2. Broker orders: no test calls a Delta/Dhan client or an order function; the headline test's grep for `DeltaClient|place_entry|place_exit|execute_plan|index_ai.server` prints 0 (I reworded the file's own docstring, which mentioned the server module name, so the count is a true 0).
3. Real files: every worker runs with a `tmp_path` home and `PYTEST_CURRENT_TEST` set (real `.env` never read). conftest.py now redirects `tenant.TENANT_FILE`/`PAUSE_PATH` to `tmp_path` for every test. Clean.
4. conftest.py: Telegram `delenv` lines (41-42) are unchanged and still run for every test. Clean.
Findings: none.

**ui-consistency-reviewer** (dashboard diff: App.tsx, ExecutionPanel.tsx, TenantNotice.tsx, useTenant.ts):
raw Tailwind colours, hex literals, `rounded-xl/2xl/lg`, `new Date`, `toISOString`: all greps over the added lines return nothing. TenantNotice uses `var(--acc)/--warn/--down` tokens and `rounded-md`; numbers use `font-mono tabular-nums`. The notice is an alert strip, not a card, so it does not need `fx.panel`. Clean.

## Task Commits

1. **Task 1: headline two-subscriber test** - `bcb59d6` (test)
2. **Task 2: phase gate** - measurements only, recorded here (no code change); committed with this SUMMARY.
3. **Task 3: docs** - `2d03752` (docs)

## CLAUDE.md lines changed (for Richard to veto)

Exactly two edits, 10 lines added and 3 replaced. The plan's own "under 10 lines" ceiling was exceeded by three lines because the bullet text the plan specifies is itself seven lines when wrapped. The `git stash` advice is still present (count 1 before and after).

1. New bullet after the `DASHBOARD_PASSWORD` bullet in "Environment":
   > - **Per-subscriber files go under `config.TENANT_DIR`** (`memory/` for Richard's own instance; the subscriber's folder when started with `TENANT_HOME`). Only market data that is the same for everyone uses `MEMORY_DIR`; those big logs are read-only in a subscriber instance (`config.SHARED_READ_ONLY`). `tests/test_tenant_paths.py` fails on any unclassified new path. Sizes are capped by the operator's `tenant.json` via `python -m scripts.tenant_admin`, and a subscriber instance needs a `DASHBOARD_PASSWORD`.
2. In "Checks before committing":
   - `python -m pytest -q` — ~~660 tests, ~7-8 min~~ becomes **1,083 tests, ~4-5 min** (1,082 passed plus the one weekend-only test).
   - `ruff check index_ai/` — ~~**~8 pre-existing cosmetic errors** (unused locals, ambiguous `l`). Don't chase zero; compare...~~ becomes **0 errors as of Phase 5 (2026-10)** (it was ~8 cosmetic ones). Keep it at zero; compare against `git stash` to see only what your change added.

Other doc edits: `deploy/README-cloud.md` (new section "Trying a second subscriber on the same computer", PowerShell only, plus one "Important" bullet) and `.planning/codebase/CONCERNS.md` (one "Partly resolved 2026-10 (Phase 5)" line under the multi-tenancy blocker, original text kept; it also flags SEBI/distribution for Phase 10).

## Deviations from Plan

None in behaviour. Small notes:

- The `<read_first>` plan asked `git log --grep="docs(05): create phase plan"` as the base; the orchestrator also pointed at "revise phase plan" (`fb277e2`). I checked the money-path diff against both. Both empty.
- CLAUDE.md diff is 13 changed lines, not under 10 (see above). The content is what the plan specifies.
- Headline test ran green on the first run, so no Phase 5 code fix was needed and none was made.

**Total deviations:** 0 auto-fixed. **Impact:** none.

## Authentication Gates

None.

## Known Stubs

None.

## Threat Flags

None. No new network endpoint, auth path or schema this plan; docs and a test only.

## Issues Encountered

None.

## Richard's end-of-phase look (PENDING, Richard has not done this yet)

Nothing here arms anything. You only look.

1. Restart your server the usual way (Start Index Options AI, or `python -m uvicorn index_ai.server:app --port 8000`). Your dashboard should look and behave exactly as before: same lots, same trades, same Paper/Live setting. Do not arm anything.
2. On the Trade page, in the Execution panel, find the new "Automated trading" switch. Click it once. It turns to Paused, and a notice "Your automated trading is paused." appears at the top of every page. Click Resume on that notice and it goes away. This is safe today because the market is closed, and pausing never closes or changes an open trade.
3. Your developer does this part. A pretend second subscriber runs on the same computer, on port 8001, using the steps in deploy/README-cloud.md under "Trying a second subscriber". The set-up command prints a password for it, and its page asks for that password. Its lots button stops at 2 and says "Your account allows up to 2 lots per trade." After a pretend ₹10,000 loss is added to its journal (PowerShell, in the window where TENANT_HOME is set: `python -c "from index_ai import learning as l; l.init_db(); l.record_trade_outcome(l.record_trade(mode='LIVE', instrument='NIFTY', action='BUY_CE', confidence=0.7, option={}, signal={}, status='LIVE_TRADED'), -10000.0)"`), its pages show "New India trades are 1 lot today instead of 2." and its Execution panel says "Today: 1 lot per trade". Your own dashboard on port 8000 shows none of this. Then stop it with Ctrl+C and delete the tenants\scratch folder.
4. One question for later, when you are ready to add the first outside subscriber: what is the biggest size you want to allow that person to trade? For example, 2 lots in India and $50 per crypto trade. No number is built in, and the set-up command will not run without both.
5. Choices made for you this phase, each of which can be changed:
   - Pause also stops the practice (paper) lanes.
   - A new subscriber starts with the app's standard strategy settings unless your developer copies yours.
   - A subscriber's copy of the app only reads the big shared market-data logs and never records them. It can still refresh small market caches.
   - If its pause setting file is ever damaged, it holds new trades until Resume is pressed.
6. Before any outside subscriber trades real money, the SEBI and distribution questions in Phase 10 still have to be answered. This phase does not change that.

Note for whoever runs item 3: the `l.record_trade_outcome(...)` one-liner is copied verbatim from the plan; I did not execute it (no scratch instance was started, to avoid touching Richard's running server). If it fails, the equivalent used by the automated tests is `record_trade` plus a `learning.connect()` UPDATE of `pnl`, `status` and `created_at` (see tests/test_tenant_isolation.py `_KILL_TENANT_2`).

## Flagged assumptions (whole phase, from 05-01-PLAN.md, for Richard to confirm)

- A1: "Pause my trading" also stops the paper-only automated lanes (futures, commodities, BTC straddle/strangle), so it has one meaning for the subscriber. Dropping those four gates later is a small change.
- A2: the big single-writer logs are read-only in code inside a subscriber instance whenever SHARED_READ_ONLY is true: the market log (ticks, chain, decisions), India and crypto spread and funding samples, and both candle caches. The small idempotent caches are still refreshed by any instance until the AWS shared-data service exists: market-context snapshots (OI, VIX, market_context.json), the crypto contract list, stock ATR, the stock and commodity universes and the investing caches. The market Outlook refresh calls an LLM, so a subscriber instance refuses `POST /api/investing/outlook/beat`. No per-subscriber value is ever written into a shared file.
- A3 (verified): a brand-new subscriber has no ML model; India is ungated and crypto's `score()` fails open. Pinned by the headline test's `ml_gate is True` assertion.
- A5: a missing pause.json means not paused; an unreadable or corrupt one fails closed for new entries (exits never gated) until Resume overwrites it.
- Dashboard password: every subscriber instance must have its own DASHBOARD_PASSWORD; the server refuses to start without one, and `tenant_admin init` generates one and prints it once.
- A6: size limits are set only through the offline operator script in Phase 5. No admin API.
- A7: S3 backup stays on the shared folder and refuses to run in a subscriber instance. Per-subscriber backup belongs to the AWS phase.
- O5: a new subscriber starts with the code's default strategy settings unless provisioned with `tenant_admin init --copy-strategy-from`. Secrets and the arming/mode keys are never copied.
- O1: no default starting size limit in code. `tenant_admin init` refuses to run without `--max-lots` and `--max-margin-usd`; Richard is asked once, when the first outside subscriber is set up.
- SEBI / distribution: an instance per subscriber, with a size the subscriber chooses under an operator limit, is a point in favour. Whether it changes the registration analysis is a Phase 10 legal question, flagged and not decided.

## Self-Check

- tests/test_tenant_isolation.py, deploy/README-cloud.md, .planning/codebase/CONCERNS.md, CLAUDE.md: exist and modified (verified).
- Commits `bcb59d6` and `2d03752` exist on main.
- Task 1 acceptance: 4 passed; forbidden-name grep prints 0.
- Task 3 acceptance: verify command prints `ok`; no bash-style KEY=value lines added; git stash count 1 before and after.
- Task 2 acceptance: all numbers above recorded; money-path `git diff --quiet` exit 0.

## Self-Check: PASSED
