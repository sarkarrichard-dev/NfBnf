---
phase: 05-tenant-isolation-foundation
plan: 02
subsystem: infra
tags: [multi-tenancy, tenant-home, path-constants, pytest-subprocess]

requires:
  - phase: 05-tenant-isolation-foundation
    provides: "plan 01: TENANT_DIR / SHARED_READ_ONLY in config.py and the subprocess path-probe helpers"
provides:
  - "All 12 India-side per-subscriber paths (futures paper state and journal, sell shadow, daily ops state and reports, day review, data epoch, both model folders, AI commentary, HF folder, Telegram de-dup stamps) resolve under TENANT_DIR"
  - "brain.store.iter_trades reads the futures journal from the same home the futures lane writes to"
  - "tests/test_tenant_paths_india.py MOVED/SHARED tables (12 moved, 1 shared)"
affects: [05-03, 05-04, 05-10]

actuals:
  tokens: 6500
  tasks: 3
  commits: 3

tech-stack:
  added: []
  patterns:
    - "Constant names unchanged; only the import, the right-hand side and the adjacent mkdir move to TENANT_DIR"

key-files:
  created:
    - tests/test_tenant_paths_india.py
  modified:
    - index_ai/strategies/futures/paper.py
    - index_ai/sell_shadow.py
    - index_ai/daily_ops.py
    - index_ai/day_review.py
    - index_ai/data_epoch.py
    - index_ai/brain/model.py
    - index_ai/ml_outcomes.py
    - index_ai/brain/store.py
    - index_ai/brain/commentary.py
    - index_ai/hf_learning.py
    - index_ai/notify.py

key-decisions:
  - "Stock ATR cache (_ATR_PATH) and the mkdir before its write stay on the shared MEMORY_DIR: it is market data, the same for everyone"
  - "A reader moves with its writer: brain.store reads TENANT_DIR / futures_journal.jsonl so a subscriber never trains on Richard's journal"

requirements-completed: [ISOL-01]

coverage:
  - id: D1
    description: "With TENANT_HOME unset every one of the 12 moved constants resolves to exactly today's memory/<file> path"
    requirement: ISOL-01
    verification:
      - kind: integration
        ref: "tests/test_tenant_paths_india.py#test_default_home_is_unchanged"
        status: pass
    human_judgment: false
  - id: D2
    description: "With TENANT_HOME set all 12 moved constants sit inside the subscriber's home and the stock ATR cache stays shared"
    requirement: ISOL-01
    verification:
      - kind: integration
        ref: "tests/test_tenant_paths_india.py#test_tenant_constants_inside_home"
        status: pass
    human_judgment: false
  - id: D3
    description: "The index brain reads only the subscriber's own futures journal"
    requirement: ISOL-01
    verification:
      - kind: integration
        ref: "tests/test_tenant_paths_india.py#test_brain_reads_the_subscribers_own_futures_journal"
        status: pass
    human_judgment: false

duration: 15min
completed: 2026-10-17
status: complete
---

# Phase 5 Plan 02: India-side paths into the tenant home Summary

**Twelve India-side per-subscriber files (futures lane, shadow book, daily ops, day review, models, data epoch, AI commentary, HF folder, Telegram de-dup stamps) now follow TENANT_HOME with one-line-per-constant edits; Richard's paths are provably unchanged and the brain trainer reads the subscriber's own futures journal.**

## Performance

- **Duration:** about 15 min
- **Tasks:** 3 (1 tracer, 2 auto)
- **Files:** 11 changed, 1 new test file; production diff is path lines only

## Accomplishments

- Futures paper `STATE_PATH` / `JOURNAL_PATH` and the two mkdirs in `_save_state` / `_journal` use `TENANT_DIR`; `_ATR_PATH` and its mkdir stay shared.
- `sell_shadow.STORE`, `daily_ops.STATE_PATH` / `REPORT_DIR` (+ mkdir), `day_review.CACHE_PATH` (+ mkdir), `data_epoch._PATH` (+ mkdir), both `MODEL_DIR`, `commentary.CACHE_PATH` (+ mkdir), `hf_learning.HF_DIR`, `notify._stamp_path()` all moved. Names unchanged, so existing monkeypatching tests keep working.
- `brain/store.py` `iter_trades` reads `TENANT_DIR / fname`.
- Path tests run in fresh processes (plan 01 helpers): default unchanged for all 12 + 1 shared, inside-home for all 12, plus a reader test.

## Task Commits

1. **Task 1 (tracer):** `4672e71` - futures paper, sell shadow, daily ops, day review + new test file (rows for them)
2. **Task 2:** `0fb4a5c` - data epoch, both model folders, brain store reader + reader test
3. **Task 3:** `42abc0f` - commentary cache, HF folder, notify stamps + final rows (12 MOVED)

Tracer gate (auto mode / automated-only verify): the Task 1 verify was re-run after the edit (35 passed) before expansion. Test and implementation went into one commit per task; the RED state for Task 1 was observed (inside-home test failed on the 3 daily_ops/day_review rows and others) but not committed separately.

## Verification

- Plan verification command (11 test files): **76 passed**.
- `tests/test_tenant_paths_india.py`: 3 passed. Task suites: 35 (task 1), 27 (task 2), 16 (task 3) passed.
- Locks: 14 (unchanged, zero added). Ruff `index_ai/ crypto/ investing/ commodities/ scripts/`: All checks passed.
- Money path `git diff --quiet` against the plan commit: exit 0.
- Acceptance greps: `MEMORY_DIR` count 0 in sell_shadow, daily_ops, day_review, data_epoch, model, ml_outcomes, store, commentary, hf_learning, notify; paper.py has exactly 3 `MEMORY_DIR` lines (import, `_ATR_PATH`, the mkdir before its write) and 5 `TENANT_DIR`; `TENANT_DIR / fname` present in store.py; `len(MOVED) == 12`; notify.py diff contains only the two path lines (non-TENANT/MEMORY changed lines = 0).
- Full suite not run (the orchestrator runs it between waves).

## Reviewer checklists applied by hand (no subagent tool available)

**trading-safety-reviewer**
1. Blocking I/O on the event loop: no handler touched; only module constants and existing helper mkdirs changed. Clean.
2. Read-modify-write / locks: no lock added (14 before and after). Clean.
3. Arming interlock: `config.py` not touched in this plan. Clean.
4. Cost model: `charges.py`, `spread_calib.py` unchanged (money-path diff exit 0). Clean.
5. Order sequencing: executor, dhan_orders, exit, trailing, credit_spread, crypto executor unchanged. Clean.
- Extra: the futures paper lane never sends an order regardless; the default instance paths are proven identical in a fresh process.

**test-isolation-reviewer**
1. Reaching `index_ai.notify`: the probe only calls `_stamp_path()` (no send); worker env has no TELEGRAM_* variables; no test re-sets them. Clean.
2. Broker orders: none reachable; no Dhan or Delta client imported by the new tests.
3. Real files: the inside-home probe and reader test write only inside `tmp_path`; the default probe only reads path attributes. The reader snippet runs `learning.init_db()` in the tmp home and `iter_trades()` reads it only. Real `memory/` is never written. Clean.
4. conftest unchanged; Telegram `delenv` lines still apply to every test.
- Findings: none outstanding.

## Deviations from Plan

None - plan executed exactly as written. (Process note: the edits were applied with a small regex script because the source files use mixed line endings; each file's diff was checked to be path lines only.)

## Issues Encountered

None. Other modules still read `MEMORY_DIR` (candle_cache, cloud_backup, dhan_auth, market_log, ops_status, server, single_instance, token_scheduler, market_context/*, options_cpr/viability, stock_universe); those are outside this plan's file list (shared market data, or covered by plans 05-03/05-04's leak guard).

## Known Stubs

None.

## Threat Flags

None beyond the plan's threat model (T-05-09..T-05-13 mitigated by the tests above).

## Next Phase Readiness

- The MOVED/SHARED tables in `tests/test_tenant_paths_india.py` are ready for the leak guard (plan 05-04) to classify against.
- Richard's live setup is unaffected: with `TENANT_HOME` unset every path is the same as before.

## Self-Check: PASSED

- Files exist: `tests/test_tenant_paths_india.py` and the 11 modified modules.
- Commits exist: `4672e71`, `0fb4a5c`, `42abc0f`.

---
*Phase: 05-tenant-isolation-foundation*
*Completed: 2026-10-17*
