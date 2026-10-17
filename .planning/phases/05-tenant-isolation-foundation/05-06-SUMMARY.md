---
phase: 05-tenant-isolation-foundation
plan: 06
subsystem: infra
tags: [multi-tenancy, pause, scanner, fastapi, futures-paper, commodities-paper]

requires:
  - phase: 05-tenant-isolation-foundation
    provides: tenant.py pause_state/paused/set_paused/status (05-01), tenant_api router (05-01), subprocess worker harness
provides:
  - POST /api/tenant/pause (absolute true/false, plain 400 for anything else)
  - skip_paused gate in the India options lane (_scan_index), recorded as a decision event
  - pause gate in the index/stock futures paper lane and the MCX commodities paper lane
affects: [05-07, 05-08, 05-09, 05-10]

actuals:
  tokens: 9500
  tasks: 2
  commits: 4

tech-stack:
  added: []
  patterns:
    - "Pause gate placed AFTER each lane's open-position handling and BEFORE the first entry decision"
    - "Raw-body validation by hand so junk gets a plain 400, never a 422"

key-files:
  created:
    - tests/test_tenant_pause.py
  modified:
    - index_ai/tenant_api.py
    - index_ai/scanner.py
    - index_ai/strategies/futures/paper.py
    - commodities/lanes.py

key-decisions:
  - "Pause is not in check_execution_gates: the manual /api/execute path and manual Close / Close-all stay untouched"
  - "Futures and commodities gates read the flag directly (their tick functions already run in worker threads); only the async India handler needs asyncio.to_thread"

requirements-completed: [ISOL-03]

coverage:
  - id: D1
    description: "POST /api/tenant/pause sets exactly the sent value (repeat = same result); junk bodies get a plain 400, never 422"
    requirement: ISOL-03
    verification:
      - kind: integration
        ref: "tests/test_tenant_pause.py#test_pause_endpoint_is_absolute"
        status: pass
      - kind: integration
        ref: "tests/test_tenant_pause.py#test_pause_endpoint_refuses_junk_with_400"
        status: pass
    human_judgment: false
  - id: D2
    description: "Paused India lane opens no new trade, says 'paused by you', still runs exits first; corrupt flag file holds new entries; unpaused path unchanged"
    requirement: ISOL-03
    verification:
      - kind: unit
        ref: "tests/test_tenant_pause.py#test_india_scan_skips_new_entries_when_paused"
        status: pass
      - kind: unit
        ref: "tests/test_tenant_pause.py#test_india_scan_not_paused_reaches_the_session_check"
        status: pass
      - kind: unit
        ref: "tests/test_tenant_pause.py#test_india_scan_with_a_corrupt_pause_file_holds_new_entries"
        status: pass
      - kind: unit
        ref: "tests/test_tenant_pause.py#test_skip_paused_is_a_recorded_decision"
        status: pass
    human_judgment: false
  - id: D3
    description: "Pause is per subscriber, survives a restart, and a subscriber instance cannot run (or answer the pause route) without the dashboard password"
    requirement: ISOL-03
    verification:
      - kind: integration
        ref: "tests/test_tenant_pause.py#test_pause_is_per_subscriber_and_survives_restart"
        status: pass
      - kind: integration
        ref: "tests/test_tenant_pause.py#test_subscriber_instance_without_a_password_refuses_to_start"
        status: pass
      - kind: integration
        ref: "tests/test_tenant_pause.py#test_pause_routes_need_the_dashboard_password"
        status: pass
    human_judgment: false
  - id: D4
    description: "Futures and commodities paper lanes open no new position while paused but still close an open one (stop/trail/square-off path)"
    requirement: ISOL-03
    verification:
      - kind: unit
        ref: "tests/test_tenant_pause.py#test_futures_paused_blocks_entry_but_exits_still_run"
        status: pass
      - kind: unit
        ref: "tests/test_tenant_pause.py#test_commodities_paused_blocks_entry_but_exits_still_run"
        status: pass
    human_judgment: false

duration: 12min
completed: 2026-10-17
status: complete
---

# Phase 5 Plan 06: Pause my trading (India, futures, commodities) Summary

**A subscriber's own pause switch (`POST /api/tenant/pause`) now stops NEW automated entries in the India options, futures and commodities lanes, with every gate placed after that lane's exit handling so open positions keep their stops, trails and square-off; manual Close is untouched.**

## Performance

- **Duration:** about 12 min
- **Tasks:** 2 (1 tracer, 1 auto), both TDD
- **Files:** 1 new test file, 4 source files changed (about 40 source lines)

## Accomplishments

- `index_ai/tenant_api.py`: `POST /api/tenant/pause`. Raw body, hand-validated (`{"paused": true|false}` only); `[]`, `"x"`, `{}`, `{"paused":"yes"}`, `{"paused":1}`, `{"toggle":true}` and non-JSON text all get 400 "Send paused as true or false."; file write plus status read run in `asyncio.to_thread`. Not added to `_AUTH_OPEN_PATHS`, so the dashboard password covers it.
- `index_ai/scanner.py`: `from index_ai import tenant`, `"skip_paused"` in `_DECISION_EVENTS`, and the gate `if await asyncio.to_thread(tenant.paused): _log("skip_paused", ..., reason="paused by you"); return` directly after the `if not allow_entries:` block and before `from index_ai.executor import ExecutionPlan`. Three diff hunks vs the plan commit.
- `index_ai/strategies/futures/paper.py` and `commodities/lanes.py`: one `if tenant.paused():` gate each, first statement after the open-position block (`# look for an entry` / `# entry`), setting `reason = "paused by you"`.
- `tests/test_tenant_pause.py`: 17 tests (the 400 test is parametrized over 7 bodies).

## Task Commits

1. **Task 1 (tracer) RED:** `c711b09` (test) - endpoint, India gate, restart and password tests
2. **Task 1 (tracer) GREEN:** `5f29300` (feat) - endpoint plus scanner gate
3. **Task 2 RED:** `415f9ff` (test) - futures and commodities blocked-entry / exits-still-run tests
4. **Task 2 GREEN:** `db7ba8b` (feat) - the two lane gates

Tracer gate (auto mode off, end-of-phase, automated-only verify): the Task 1 verify command re-ran end to end (42 passed); expansion proceeded.

## Acceptance results

- `grep -n "to_thread(tenant.paused)" index_ai/scanner.py` -> line 900.
- Ordering proof (`awk '/async def _scan_index/,/for opp in opportunities/' index_ai/scanner.py | grep -n ...`):
  ```
  51:    await _apply_strategy_exits_for_index(...)      <- exits
  85:            "skip_entry_window",                     <- allow_entries window skip
  94:        _log("skip_paused", ...)                     <- pause skip
  97:    from index_ai.executor import ExecutionPlan     <- import
  102:            "skip_entry_window",                    <- session-check skip (after)
  ```
- scanner.py diff hunks vs `docs(05): create phase plan` commit: 3 (import, decision event, gate).
- Futures awk check: `manage open position` (27) -> `look for an entry` (49) -> `tenant.paused()` (50). Commodities: `if pos:` (35) -> `tenant.paused()` (50) -> `entries_open(spec` (53).
- `risk.py`, `exit.py`, `executor.py`, `position_exits.py` diff vs plan commit: empty (exit 0).
- `pytest tests/test_tenant_pause.py`: 17 passed (>= 14 required).

## Plan-level verification

- `pytest tests/test_tenant_pause.py tests/test_scanner_mode.py tests/test_index_scan_loop.py tests/test_market_log.py tests/test_futures_paper.py tests/test_dashboard_password.py tests/test_commodities.py --deselect tests/test_commodities.py::test_lane_plumbing_open_then_close`: **67 passed**, 1 deselected.
- Lock count: **14** (unchanged, zero added).
- `ruff check index_ai/ crypto/ investing/ commodities/ scripts/`: **All checks passed!**
- Money-path diff (`executor.py dhan_orders.py exit.py trailing.py credit_spread.py instruments.py charges.py spread_calib.py risk_manager.py risk.py risk_policy.py execution_safety.py crypto/executor.py crypto/live.py crypto/sizing.py`) vs plan commit: empty (exit 0).
- Full suite not run (orchestrator does).

## Reviewer checklists applied by hand (no subagent tool)

**trading-safety-reviewer**
1. Blocking I/O in async handlers: `set_pause` awaits `request.body()` then `asyncio.to_thread(_apply)`; `_scan_index` reads the flag via `asyncio.to_thread(tenant.paused)`. The futures/commodities ticks are sync and already run inside `asyncio.to_thread` from their loops. Clean.
2. Read-modify-write / locks: `set_paused` is an absolute atomic overwrite (05-01); the endpoint sends an absolute value, never a delta; no new lock (14 before and after). Clean.
3. Arming interlock: no change to `config.py`, arming, or `TOGGLEABLE_FLAGS`; pause is not an `.env` flag. Clean.
4. Money path: no stop, trail, exit, order-placing or cost file touched (diff empty). Each gate sits after the lane's exit handling (awk proof above), and the exits-still-run tests close a real open position while paused in the futures and commodities lanes; the India test shows the exits call is awaited before the pause skip. `on_index_tick`, `_fast_trail_loop`, `_check_trails`, `_apply_strategy_exits_for_index`, `stop_scanner`, `close_open_trade` untouched. Clean.
5. Manual override: the pause is not in `check_execution_gates`, so `/api/execute` and manual Close / Close-all behave as before. Clean.
- Fail-closed: an unreadable `pause.json` holds new entries only (corrupt-file test); Resume overwrites it.

**test-isolation-reviewer**
1. `notify` reachability: no new test sets a Telegram variable; the commodities test replaces `index_ai.notify.send` with a no-op (the lane's open/close notices go through it); worker and server subprocesses strip `TELEGRAM_*` and `TENANT_*`. Clean.
2. Broker orders: none reachable; `plan_instrument`, `_apply_strategy_exits_for_index` and the lane `_fetch` functions are stubbed; `execute_plan` is never reached (the stubbed session check returns False).
3. Real files: `tenant.PAUSE_PATH` is patched to tmp by the autouse fixture; futures/commodities STATE and JOURNAL paths patched to tmp; subprocess tests use tmp homes; the password-gate subprocess sets `TENANT_HOME` to a tmp home and `PYTEST_CURRENT_TEST` so the real `.env` and `memory/` are never touched, and the unauthenticated POST is shown to leave no `pause.json`. No live brain model: futures `_brain_check` stubbed.
4. Weekday / clock independence: futures clock fixed to a Wednesday 10:30 IST; the India test stubs the session check; commodities `entries_open` / `past_squareoff` stubbed. `TestClient` never used as a context manager; workers never import `index_ai.server` (only the two password tests do, deliberately).
- Findings: none outstanding.

## Deviations from Plan

None - plan executed exactly as written. (Cosmetic: the `tenant_api.py` module docstring was reworded because the module is no longer read-only.)

## Issues Encountered

None. The first attempt of the scanner edit script aborted on a non-unique anchor before writing anything; corrected and applied once.

## Known Stubs

None.

## Threat Flags

None beyond the plan's threat model (T-05-33..T-05-39 covered by the tests above).

## Next Phase Readiness

Crypto's own pause gate is 05-07 (no shared file with this plan). The Pause / Resume button in the dashboard is a later plan (05-08/09) and posts `{"paused": true|false}` to the new route.

## Self-Check: PASSED

- Files exist: `tests/test_tenant_pause.py`, `index_ai/tenant_api.py`, `index_ai/scanner.py`, `index_ai/strategies/futures/paper.py`, `commodities/lanes.py`.
- Commits exist: `c711b09`, `5f29300`, `415f9ff`, `db7ba8b`.
- All acceptance criteria and the plan-level verification re-run after the last commit (67 passed, locks 14, ruff clean, money-path diff empty).

---
*Phase: 05-tenant-isolation-foundation*
*Completed: 2026-10-17*
