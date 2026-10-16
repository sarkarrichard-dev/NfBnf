---
phase: 05-tenant-isolation-foundation
plan: 03
subsystem: infra
tags: [multi-tenancy, tenant-home, path-constants, single-instance-lock, crypto]
requires:
  - phase: 05-tenant-isolation-foundation
    provides: "plan 01: TENANT_DIR / SHARED_READ_ONLY in config.py and the subprocess path-probe helpers"
provides:
  - "The one-server-per-folder lock, Dhan login state, token schedule, commodities paper lane, crypto journal/state/models/tuned parameters and the server log resolve under TENANT_DIR"
  - "crypto.config.CRYPTO_SHARED (= shared memory/) for candles, spread/funding samples and the Delta contract list; CRYPTO_MEMORY now means the subscriber's home"
  - "tests/test_tenant_paths_crypto.py: 12 moved + 6 shared path rows, plus a two-servers-on-one-checkout test"
affects: [05-04, 05-10]
actuals:
  tokens: 9000
  tasks: 3
  commits: 3
tech-stack:
  added: []
  patterns:
    - "Constant names unchanged; only the import, right-hand side and the adjacent mkdir move to TENANT_DIR"
    - "Shared market data gets an explicit shared name (CRYPTO_SHARED) instead of staying on a per-subscriber name"
key-files:
  created:
    - tests/test_tenant_paths_crypto.py
  modified:
    - index_ai/single_instance.py
    - index_ai/dhan_auth.py
    - index_ai/token_scheduler.py
    - commodities/lanes.py
    - crypto/config.py
    - crypto/candle_cache.py
    - crypto/charges.py
    - crypto/delta/products.py
    - index_ai/server.py
    - index_ai/ops_status.py
key-decisions:
  - "crypto/charges.py is a pure rename CRYPTO_MEMORY -> CRYPTO_SHARED (7 tokens); no fee, spread, slippage or funding formula touched"
  - "Lock test strips PYTEST_CURRENT_TEST from children only, with TENANT_HOME a tmp folder, and forces PYTHONIOENCODING=utf-8 so the Windows console codepage cannot garble the refusal message"
requirements-completed: [ISOL-01]
coverage:
  - id: D1
    description: "With TENANT_HOME unset every moved and shared path in this plan is exactly today's memory/<file> path"
    requirement: ISOL-01
    verification:
      - kind: integration
        ref: "tests/test_tenant_paths_crypto.py#test_default_home_is_unchanged"
        status: pass
    human_judgment: false
  - id: D2
    description: "With TENANT_HOME set the 12 per-subscriber paths sit in the home and the 6 market-data paths stay shared"
    requirement: ISOL-01
    verification:
      - kind: integration
        ref: "tests/test_tenant_paths_crypto.py#test_tenant_constants_inside_home"
        status: pass
    human_judgment: false
  - id: D3
    description: "Two subscribers' servers take their locks on one checkout while a second copy of the same subscriber is refused"
    requirement: ISOL-01
    verification:
      - kind: integration
        ref: "tests/test_tenant_paths_crypto.py#test_two_subscribers_can_start_on_one_checkout"
        status: pass
    human_judgment: false
duration: 20min
completed: 2026-10-17
status: complete
---

# Phase 5 Plan 03: Account files, commodities, crypto and the server log into the tenant home Summary

**The single-server lock, Dhan login state, token schedule, commodities lane, whole crypto section and server log now follow TENANT_HOME; crypto market data stays shared through a new CRYPTO_SHARED, and a real two-process test shows two subscribers starting on one checkout while a duplicate is refused.**

## Accomplishments

- `single_instance._LOCK_PATH` and its mkdir use `TENANT_DIR`; docstring updated. `_MESSAGE` untouched.
- `dhan_auth._OAUTH_STATE_PATH`, `token_scheduler._STATE_PATH`, `commodities.lanes.STATE_PATH` / `JOURNAL_PATH` and their mkdirs moved. `commodities/instruments.py` (contract universe) not edited.
- `crypto/config.py`: `CRYPTO_MEMORY = TENANT_DIR`, new `CRYPTO_SHARED = MEMORY_DIR`. journal, day_review, ml/model, ml/optimize and the two server.py nightly marks follow with no edit (proved by probe rows).
- `candle_cache`, `charges` (spread/funding samples), `delta/products` switched to `CRYPTO_SHARED`.
- `server.configure_server_logging` writes `TENANT_DIR / "server.log"`; `ops_status` reads it from the same place (both occurrences).

## Task Commits

1. **Task 1 (tracer):** `e3a1610` - lock, Dhan state, token schedule, commodities lane + new test file
2. **Task 2:** `89b5821` - CRYPTO_MEMORY/CRYPTO_SHARED split, shared consumers, crypto rows
3. **Task 3:** `d0b3fd6` - server log writer and reader

Tracer gate (auto mode / automated-only verify): Task 1 verify re-run end to end (40 passed) before expansion. Test and implementation shared one commit per task; RED was observed (inside-home and lock tests failed before the edit) but not committed separately.

## Verification

- Plan verification command (11 test files): **97 passed**, 1 deselected (weekend-only commodities test).
- Task suites: task 1 40 passed, task 2 56 passed, task 3 7 passed. `tests/test_tenant_paths_crypto.py`: 3 passed.
- Locks: 14 (zero added). Ruff `index_ai/ crypto/ investing/ commodities/ scripts/`: All checks passed.
- Money-path `git diff --quiet` against the plan commit (executor, dhan_orders, exit, trailing, credit_spread, instruments, charges, spread_calib, risk*, execution_safety, crypto/executor, live, sizing): exit 0.
- Acceptance greps: `MEMORY_DIR` count 0 in single_instance, dhan_auth, token_scheduler, lanes, server, ops_status; `CRYPTO_MEMORY` count 0 in candle_cache, charges, products; config.py has exactly the two assignment lines; `TENANT_DIR / "server.log"` 1 in server.py, 2 in ops_status.py; charges.py diff lines lacking the two names: 0; live.py/executor.py/sizing.py/journal.py unchanged; `import index_ai.server` exits 0 under PYTEST_CURRENT_TEST.
- Full suite not run (orchestrator runs it between waves).

## Reviewer checklists applied by hand (no subagent tool available)

**trading-safety-reviewer**
1. Blocking I/O on the event loop: no handler changed; only constants and existing mkdirs. Clean.
2. Locks / read-modify-write: none added (14 before and after). Clean.
3. Arming interlock: `crypto/live.py` and `live_orders_enabled` untouched; `dhan_auth.py` changes limited to the state-file constant, its mkdir and the import. Clean.
4. Cost model: `crypto/charges.py` diff is the rename only (non-name changed lines = 0); `index_ai/charges.py`, `spread_calib.py` unchanged. Clean.
5. Order sequencing: executors, dhan_orders, exit, trailing, credit_spread unchanged. Clean.
- Extra: default instance resolves to today's `memory/` file for every row, including crypto candles/spread/funding/products (SHARED rows) and the journal/state/models (MOVED rows), proven in a fresh process.

**test-isolation-reviewer**
1. Real `.env`: lock-test children drop PYTEST_CURRENT_TEST only with TENANT_HOME set to a tmp folder, so the only `.env` they can load is that folder's. Every other probe keeps PYTEST_CURRENT_TEST. Clean.
2. Telegram: child env strips `TELEGRAM_*`; no test re-sets them. Clean.
3. Real files: all writes (lock files, ready/release markers) are in `tmp_path`; Richard's `memory/.server.lock` is held by his running server and was not touched (children never use the default home). Clean.
4. Hung child: the holder waits at most 60 s, the release file is written in a `finally`, and every `communicate` has a timeout. Clean.
5. No server import in any child (only `index_ai.single_instance`). Clean.
- Findings: none outstanding.

## Deviations from Plan

**1. [Rule 3 - Blocker] Windows console codepage garbled the refusal message in the lock test** - Found during Task 1 | Issue: the child's stderr (the refusal text contains an em dash) was cp1252-encoded, so the reader thread's UTF-8 decode crashed and stderr came back empty | Fix: the test passes `PYTHONIOENCODING=utf-8` to its children | Files: `tests/test_tenant_paths_crypto.py` | Commit: `e3a1610`.

Note on server.py line numbers: the plan said the log mkdir was at :2198-2199; it is at :2210-2211 (file grew). Same code, followed plan intent. Edits were applied with a byte-level script to keep each file's mixed line endings.

**Total deviations:** 1 auto-fixed (test-only). **Impact:** none on production code.

## Issues Encountered

None. `git` prints "LF will be replaced by CRLF" for `crypto/charges.py` and `crypto/config.py`; known harmless `.gitattributes` gap. Richard's live server was not started, stopped or touched.

## Known Stubs

None.

## Threat Flags

None beyond the plan's threat model (T-05-14..T-05-18 mitigated by the tests and greps above).

## Next Phase Readiness

- Plan 05-04's leak guard can classify against the MOVED/SHARED tables in `tests/test_tenant_paths_crypto.py`, `test_tenant_paths_india.py` and `test_tenant_paths.py`.
- Richard's live setup is unaffected: with `TENANT_HOME` unset every path is the same as before.

## Self-Check: PASSED

- Files exist: `tests/test_tenant_paths_crypto.py` and the 10 modified modules.
- Commits exist: `e3a1610`, `89b5821`, `d0b3fd6`.
