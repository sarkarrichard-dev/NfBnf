---
phase: 05-tenant-isolation-foundation
plan: 04
subsystem: infra
tags: [multi-tenancy, shared-market-data, read-only-gate, leak-guard, kill-switch]
requires:
  - phase: 05-tenant-isolation-foundation
    provides: "plans 01-03: TENANT_DIR / SHARED_READ_ONLY in config.py, tests/_tenant_worker.py, MOVED/SHARED path tables"
provides:
  - "Market log, India spread sampling, crypto spread/funding samples, both candle caches: read-only in a subscriber instance (one early return per writer, gated on SHARED_READ_ONLY)"
  - "S3 backup skips and POST /api/investing/outlook/beat answers 409 in a subscriber instance"
  - "Permanent leak guard in tests/test_tenant_paths.py (frozen READ_ONLY_LOGS / REFRESHABLE_CACHES, write-gate map, static and dynamic checks)"
  - "Two-process proof that a kill-switch trip in one subscriber never reaches another"
affects: [05-05, 05-10]
actuals:
  tokens: 11000
  tasks: 3
  commits: 3
tech-stack:
  added: []
  patterns:
    - "Gate in code, not in a .env toggle: shared-data writers import SHARED_READ_ONLY by name and return early"
    - "Frozen classification tables plus a self-test that adds a probe line and restores the file byte-for-byte"
key-files:
  created:
    - tests/test_tenant_shared_readonly.py
  modified:
    - index_ai/market_log.py
    - index_ai/daily_ops.py
    - crypto/charges.py
    - index_ai/candle_cache.py
    - crypto/candle_cache.py
    - index_ai/cloud_backup.py
    - investing/outlook/api.py
    - tests/test_tenant_paths.py
    - tests/test_tenant_isolation.py
key-decisions:
  - "The India spread-sampling gate sits in daily_ops.sample_spreads_enabled, not in spread_calib.py (cost-model file untouched)"
  - "A subscriber instance also stops oi_snapshots refreshing through the spread-sampling pass (it returns before reaching oi_flow.record_snapshot); the file is classified refreshable but only the main instance feeds it from this path until the AWS shared-data service"
requirements-completed: [ISOL-01]
coverage:
  - id: D1
    description: "Market log, India spread sampling and crypto spread/funding samples write nothing in a subscriber instance, even with the feature toggles on; Richard's instance records as before"
    requirement: ISOL-01
    verification:
      - kind: integration
        ref: "tests/test_tenant_shared_readonly.py#test_subscriber_instance_cannot_turn_the_recorders_back_on"
        status: pass
      - kind: unit
        ref: "tests/test_tenant_shared_readonly.py#test_market_log_records_nothing_in_a_subscriber_instance"
        status: pass
    human_judgment: false
  - id: D2
    description: "Both candle caches, the S3 backup and the Outlook refresh stay out of shared data in a subscriber instance"
    requirement: ISOL-01
    verification:
      - kind: unit
        ref: "tests/test_tenant_shared_readonly.py#test_candle_cache_writes_nothing_in_a_subscriber_instance"
        status: pass
      - kind: unit
        ref: "tests/test_tenant_shared_readonly.py#test_backup_refuses_in_a_subscriber_instance"
        status: pass
      - kind: unit
        ref: "tests/test_tenant_shared_readonly.py#test_outlook_refresh_refused_in_a_subscriber_instance"
        status: pass
    human_judgment: false
  - id: D3
    description: "A permanent guard fails the suite when a per-subscriber file lands in the shared folder or a read-only log loses its gate"
    requirement: ISOL-01
    verification:
      - kind: integration
        ref: "tests/test_tenant_paths.py#test_no_unclassified_shared_paths"
        status: pass
      - kind: integration
        ref: "tests/test_tenant_paths.py#test_no_per_subscriber_path_left_in_the_shared_folder"
        status: pass
    human_judgment: false
  - id: D4
    description: "Tenant 2's live India loss plus crypto loss makes it STOPPED with both kill switches and its own .env disarm; tenant 3 stays NORMAL"
    requirement: ISOL-01
    verification:
      - kind: integration
        ref: "tests/test_tenant_isolation.py#test_kill_switch_trip_never_crosses"
        status: pass
    human_judgment: false
duration: 25min
completed: 2026-10-17
status: complete
---

# Phase 5 Plan 04: Shared market data read-only for subscribers, leak guard and kill-switch proof Summary

**In a subscriber instance the market log, spread samples, candle caches, S3 backup and Outlook refresh can no longer write shared data (gated in code, not by a .env toggle), a permanent guard keeps per-subscriber files out of memory/, and a two-process test shows one subscriber's STOPPED day and kill-switch disarm never appear on another.**

## Accomplishments

- **Task 1 (tracer):** `market_log.enabled()` and `daily_ops.sample_spreads_enabled()` return False under `SHARED_READ_ONLY`; `crypto.charges.sample_spread` / `sample_funding_rate` return first. No formula touched.
- **Task 2:** `index_ai.candle_cache.save_session_day` / `_touch_meta`, `crypto.candle_cache.save_days`, `cloud_backup.run_backup` ("backups for an extra subscriber's folder come with the cloud set-up") and `POST /outlook/beat` (409, "The market outlook is refreshed by the main instance only.") each got one early exit. Read routes untouched.
- **Task 3:** frozen `READ_ONLY_LOGS` / `REFRESHABLE_CACHES` / `SELF_CHECK_NAMES` / `WRITE_GATES` / `ALLOWED_SHARED_FILES` with three guards (static name scan, write-gate presence, dynamic subprocess path check with 25+ in-home values), and `test_kill_switch_trip_never_crosses`.

## Task Commits

1. **Task 1 (tracer):** `6b7daae` - market log, India spread sampling, crypto samples read-only for subscribers
2. **Task 2:** `e04ec05` - candle caches, backup, Outlook refresh
3. **Task 3:** `fa024db` - leak guard and kill-switch proof

Tracer gate (auto mode off, automated-only verify): Task 1 verify re-run end to end (35 passed) before expansion. As in earlier plans, tests and implementation share one commit per task; RED was observed for Tasks 1 and 2 (all new tests failed before the gates), not committed separately. Task 3's kill-switch test passed on first run: isolation already held through the paths moved in 05-01 to 05-03, which is the point of the proof; the leak guard's failure was proven by the self-test below.

## Guard self-test (Task 3, nothing committed)

- hash of `index_ai/sell_shadow.py` before: `5ee566c358cdd84493e28471f5cc172a5bb3f3aa`
- probe (`from index_ai.config import MEMORY_DIR` plus `_PROBE = MEMORY_DIR / "my_new_journal.jsonl"` appended, restored in `finally`): `tests/test_tenant_paths.py` **failed** (2 failed, 4 passed): the static scan named `index_ai/sell_shadow.py builds a shared path for 'my_new_journal.jsonl'` and the subprocess check named `index_ai.sell_shadow._PROBE` under memory/.
- hash after restore: identical (`5ee566c3...`); `git diff -- index_ai/sell_shadow.py` empty; rerun **6 passed**.

## Verification

- Plan verification command (12 test files): **95 passed**.
- `tests/test_tenant_shared_readonly.py`: 8 passed. `tests/test_tenant_paths.py`: 6 passed. `tests/test_tenant_isolation.py`: 3 passed. Related sweep (`-k "charges or spread or crypto_candle or sample or investing or market_log or backup"`): 112 passed.
- Locks: **14** (zero added). Ruff `index_ai/ crypto/ investing/ commodities/ scripts/`: All checks passed.
- Money-path `git diff --quiet` vs the plan commit (executor, dhan_orders, exit, trailing, credit_spread, instruments, charges, spread_calib, risk*, execution_safety, crypto/executor, live, sizing): exit 0. `spread_calib.py` and `index_ai/charges.py` unchanged.
- Acceptance greps: SHARED_READ_ONLY counts market_log 2, daily_ops 2, crypto/charges 3, index candle_cache 3, crypto candle_cache 2, cloud_backup 2, outlook api 2; outlook refusal text matches; `notify.send` present in the isolation test; `DeltaClient|place_entry|place_exit|execute_plan` count 0.
- Full suite not run (orchestrator runs it between waves).

## Reviewer checklists applied by hand (no subagent tool available)

**trading-safety-reviewer**
1. Blocking I/O on the event loop: the only handler touched is `outlook_beat`, which now raises before any thread; no new I/O. Clean.
2. Locks / read-modify-write: none added (14 before and after). Clean.
3. Arming interlock: nothing in config arming, `crypto/live.py` or `live_orders_enabled` changed; the kill-switch test sets a fake Delta key only so the gate's disarm path runs, with `ALLOW_LIVE_TRADING=false` and no client built. Clean.
4. Cost model: `charges.py`, `spread_calib.py` unchanged; `crypto/charges.py` changed by an import and two early returns, no fee/spread/funding formula. Clean.
5. Order sequencing / stops: executors, dhan_orders, exit, trailing, credit_spread untouched. Clean.
- Extra: every gate is a no-op for Richard's default instance (SHARED_READ_ONLY False), proved in-process (controls in each test) and in a fresh process with no TENANT_HOME (`market_log.enabled()` and `sample_spreads_enabled()` stay True with the toggles on). Nothing that records Richard's own trades, journals, risk or stops is gated.

**test-isolation-reviewer**
1. Real `.env`: all children run through the worker helper (PYTEST_CURRENT_TEST set, TENANT_HOME a tmp folder). Clean.
2. Telegram: child env strips `TELEGRAM_*`; the kill-switch children also replace `notify.send` and `notify.alert`; no test re-sets them. Clean.
3. Real files: in-process writer tests patch DB/cache paths to tmp; the subprocess checks call no writer; the backup test fails the test if `boto3.client` is called. The guard self-test restored `sell_shadow.py` byte-for-byte. Clean.
4. Hung child: tenant 3 waits at most 60 s on the barrier; `finish` has a timeout. Clean.
5. No server import in any child (`index_ai.server` is excluded from the dynamic module list). Clean.
- Findings: none outstanding.

## Classification scan (Task 3 step 1)

Re-ran the scan after 05-02/05-03 landed: the 19 files that mention `MEMORY_DIR` outside imports equal the plan's `ALLOWED_SHARED_FILES` list exactly; no shared name is used by a home expression and no unlisted name is used by a shared expression (only exception: `cloud_backup.py` / `trade_memory.sqlite`). No change to the frozen list.

## Deviations from Plan

**1. [Rule 3 - Blocker] Windows console codepage garbled the kill-switch log line in the child** - Found during Task 3 | Issue: crypto's kill-switch log message contains an em dash; the child's stderr came back cp1252 and the parent's UTF-8 reader thread raised a warning | Fix: the test passes `PYTHONIOENCODING=utf-8` to its children (same fix as 05-03) | Files: `tests/test_tenant_isolation.py` | Commit: `fa024db`.

**2. [Rule 3 - Blocker] Kill-switch test would be time-of-day dependent** - Found during Task 3 | Issue: `record_trade` stamps `created_at` in UTC, but `today_live_realized_pnl` filters on the IST date, so between 00:00 and 05:30 IST the India loss would not count | Fix: the child restamps the row's `created_at` with the IST clock when it sets the loss | Files: `tests/test_tenant_isolation.py` | Commit: `fa024db`.

**3. Test count note:** Task 1 folds the "default instance still records" proof into the fourth test (a second child with no TENANT_HOME) so the plan's counts (4, then 8, then 6 and 3) hold exactly.

**Total deviations:** 2 auto-fixed (both Rule 3, test harness only). **Impact:** none on production code.

## Known Stubs

None.

## Threat Flags

None. No new network endpoint or trust boundary; two surfaces were narrowed (Outlook refresh and backup refuse in a subscriber instance).

## Notes for later plans

- A subscriber instance does not refresh `oi_snapshots.json` through the spread-sampling pass (it returns before `oi_flow.record_snapshot`). The file is classified refreshable, so this is allowed, but it means subscriber instances read Richard's copy until the AWS shared-data service. Worth knowing before 05-05 onward.
- `index_ai.market_log.stats()["enabled"]` now reports False in a subscriber instance, which is accurate for the dashboard's data-health panel.

## Self-Check: PASSED

- `tests/test_tenant_shared_readonly.py` exists; commits `6b7daae`, `e04ec05`, `fa024db` found in `git log`.
- Plan verification (95 passed), locks 14, ruff clean, money-path diff empty, `git status` shows only the untracked `.gsd/` and `.planning/milestone.lock`.
