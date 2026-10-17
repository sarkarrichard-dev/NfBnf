---
phase: 05-tenant-isolation-foundation
plan: 07
subsystem: infra
tags: [multi-tenancy, pause, crypto, btc-straddle, btc-strangle]

requires:
  - phase: 05-tenant-isolation-foundation
    provides: tenant.paused() / set_paused() and the per-test pause-file patch (05-01), pause gate pattern (05-06)
provides:
  - crypto perp strategies hold new entries while paused (via the lane's own entries_open)
  - BTC straddle and BTC strangle hold new entries while paused
  - tests/test_tenant_pause_crypto.py (4 tests)
affects: [05-08, 05-09, 05-10]

actuals:
  tokens: 6500
  tasks: 2
  commits: 4

tech-stack:
  added: []
  patterns:
    - "Pause gate AFTER each crypto lane's position handling, BEFORE its first entry decision"
    - "Perp lane reuses its existing 'window closed' path instead of new entry logic"

key-files:
  created:
    - tests/test_tenant_pause_crypto.py
  modified:
    - crypto/lanes.py
    - crypto/btc_straddle.py
    - crypto/btc_strangle.py

key-decisions:
  - "Perp pause is folded into entries_open (one read per scan), so flat strategies are not stepped and an 'enter' while holding is suppressed; exits and the max-hold close are untouched"
  - "Two wait messages in lanes.py say 'paused by you' when paused, otherwise keep the old session text"

requirements-completed: [ISOL-03]

coverage:
  - id: D1
    description: "A paused subscriber's crypto perp strategies open nothing new and say 'paused by you'; not paused behaves as before"
    requirement: ISOL-03
    verification:
      - kind: unit
        ref: "tests/test_tenant_pause_crypto.py#test_crypto_paused_flat_strategy_waits"
        status: pass
    human_judgment: false
  - id: D2
    description: "A stale open crypto perp position is still force-closed and journalled while paused"
    requirement: ISOL-03
    verification:
      - kind: unit
        ref: "tests/test_tenant_pause_crypto.py#test_crypto_paused_still_force_closes_a_stale_position"
        status: pass
    human_judgment: false
  - id: D3
    description: "BTC straddle: no new entry while paused (flat), open position still managed (hold)"
    requirement: ISOL-03
    verification:
      - kind: unit
        ref: "tests/test_tenant_pause_crypto.py#test_straddle_paused"
        status: pass
    human_judgment: false
  - id: D4
    description: "BTC strangle: no new entry while paused, and an open strangle's leg stop still fires"
    requirement: ISOL-03
    verification:
      - kind: unit
        ref: "tests/test_tenant_pause_crypto.py#test_strangle_paused"
        status: pass
    human_judgment: false

duration: 10min
completed: 2026-10-17
status: complete
---

# Phase 5 Plan 07: Pause my trading (crypto) Summary

**While a subscriber is paused, the crypto perp strategies, the BTC straddle and the BTC strangle open nothing new ("paused by you"), and every open crypto position keeps its exits, stops and max-hold close, because each gate sits after that lane's position handling.**

## Performance

- **Duration:** about 10 min
- **Tasks:** 2 (1 tracer, 1 auto), both TDD
- **Files:** 1 new test file, 3 source files changed (about 20 source lines)

## Accomplishments

- `crypto/lanes.py`: `from index_ai import notify, tenant`; in `_scan`, `paused = tenant.paused()` read once per scan and `entries_open = in_crypto_session(...) and not paused`. This reuses the lane's existing "window closed" behaviour. The two wait events say "paused by you" when paused, otherwise keep their old session text. `_apply_entry`, the live-pair read, `scan_crypto_paper` and the exit/max-hold code are untouched.
- `crypto/btc_straddle.py`: one `if tenant.paused():` returning a "paused by you" wait, directly after the `if pos:` block and before the entry-window check. The October units fix (premiums per BTC, contract 0.001 BTC) is not touched.
- `crypto/btc_strangle.py`: an `elif tenant.paused():` after the "switched off" branch and before the window check, so the leg-management loop (leg stops, deadline close) runs first.
- `tests/test_tenant_pause_crypto.py`: 4 tests with tmp journal paths, `index_ai.notify.send` a no-op, fixed datetimes, session check patched (no weekday or clock dependence).

## Task Commits

1. **Task 1 (tracer) RED:** `0418b43` (test) - flat strategy waits, stale position still closes
2. **Task 1 (tracer) GREEN:** `1418e7d` (feat) - perp lane gate
3. **Task 2 RED:** `73d064e` (test) - straddle and strangle paused tests
4. **Task 2 GREEN:** `f9a3f7b` (feat) - straddle and strangle gates

Tracer gate (end-of-phase, automated-only verify): the Task 1 verify command re-ran end to end (37 passed); expansion proceeded.

Note: the stale-position test already passed at RED (the exit path was never gated); it is kept as the guard that pins "exits keep running while paused".

## Acceptance results

- `pytest tests/test_tenant_pause_crypto.py`: 4 passed (needs >= 2 and >= 4). 
- `grep -c "and not paused" crypto/lanes.py` = 1; `grep -c "paused by you" crypto/lanes.py` = 2.
- lanes.py diff vs plan commit, lines matching `_apply_entry|live_pairs|place_|live_gate`: 0.
- Straddle ordering (`awk '/^def _scan\(/,/^def close_manual/' ...`):
  ```
  6:  if pos:
  7:      close = _manage_position(pos, client, now)
  30: if tenant.paused():
  33: if not in_ny_window(
  ```
- Strangle ordering (`awk '/^def _scan\(/,/^def _manage_position/' ...`):
  ```
  17: close = _manage_position(pos, client, now)
  54: if not s.btc_strangle_enabled:
  56: elif tenant.paused():
  60: elif not in_ny_window(
  ```
- Perp ordering: the exits, `_prune_*`, stale-unclear-entry resolve and max-hold code all run in the per-slot loop and read neither `entries_open` nor `paused`; only the two wait branches and the "enter while holding" suppression do (diff shows exactly those three hunks plus the import).
- `git diff --quiet <plan commit> -- crypto/executor.py crypto/live.py crypto/sizing.py crypto/api.py` exits 1 because of `crypto/api.py`, which changed in plan 05-05 (`9d0dc4b`), not here. This plan's four commits touch only `crypto/lanes.py`, `crypto/btc_straddle.py`, `crypto/btc_strangle.py` and the new test file (`git diff --name-only 0418b43~1 HEAD`). `executor.py`, `live.py` and `sizing.py` are unchanged (exit 0).

## Plan-level verification

- `pytest tests/test_tenant_pause_crypto.py tests/test_crypto_isolation.py tests/test_crypto_phase2.py tests/test_btc_straddle_units.py tests/test_btc_strangle.py`: **61 passed**.
- Lock count: **14** (unchanged, zero added).
- `ruff check index_ai/ crypto/ investing/ commodities/ scripts/`: **All checks passed!**
- Money-path diff (`executor.py dhan_orders.py exit.py trailing.py credit_spread.py instruments.py charges.py spread_calib.py risk_manager.py risk.py risk_policy.py execution_safety.py crypto/executor.py crypto/live.py crypto/sizing.py`) vs plan commit: empty (exit 0).
- Full suite not run (orchestrator does).

## Reviewer checklists applied by hand (no subagent tool)

**trading-safety-reviewer**
1. Blocking I/O in async handlers: none added. The three `_scan` functions run inside the crypto loop's worker thread (`asyncio.to_thread`), so the small pause-file read is off the event loop. Clean.
2. Locks / read-modify-write: no new lock (14 before and after); straddle and strangle `_scan` still run under the existing `_STATE_LOCK`. Clean.
3. Arming interlock: `config.py`, arming, `TOGGLEABLE_FLAGS`, `crypto/executor.py`, `crypto/live.py` untouched. Clean.
4. Money path / exits: gates sit after position handling in all three lanes (awk proofs above). Tests close a real stale perp position while paused and fire a real strangle leg stop while paused; the straddle test shows `_manage_position` is called and the event is "hold". Stops/trails (`crypto/strategies/trailing.py`), sizing and strategy parameters untouched. Clean.
5. Manual override: pause is not wired into `close_manual`, the dashboard manual-close endpoints or `crypto/api.py`. Clean.
- Fail-closed: an unreadable `pause.json` makes `tenant.paused()` true, which holds NEW crypto entries only; exits are not gated.
- Unchanged-when-not-paused: with no pause file `paused` is False, so `entries_open` equals the old value and the wait texts are the old strings; the control half of the flat-strategy test and the pre-existing 57 crypto/straddle/strangle tests confirm.

**test-isolation-reviewer**
1. `notify` reachability: no test sets a Telegram variable; every test replaces `index_ai.notify.send` with a no-op (the conftest also clears the vars). Clean.
2. Delta / broker: no keys set (`DELTA_API_*` deleted), `products.all_contracts`, `market_data.depth/candles`, `_apply_entry`, `_try_entry`, `_leg_price`/marks all stubbed; nothing calls the network. Clean.
3. Real files: `tenant.PAUSE_PATH` is patched to tmp by the autouse fixture; `journal.STATE_PATH` and `JOURNAL_PATH` are tmp in every test. The strangle and straddle helpers imported from sibling tests are pure fixtures. Clean.
4. Weekday / clock: the perp session check is stubbed to True; straddle/strangle use fixed datetimes (`2026-10-03 17:30 UTC`); strangle's entry window is stubbed. The only `datetime.now` is the stale position's opened time, relative to the same clock the lane reads (copied from the existing isolation test), so it holds on any day. Clean.
- Findings: none outstanding.

## Deviations from Plan

None - plan executed exactly as written. (The `crypto/api.py` acceptance check is a pre-existing difference from plan 05-05, noted above; this plan did not touch it.)

## Issues Encountered

None. A first edit script left a stray `PAUSED_REASON` constant (replaced with the plain literal the acceptance grep expects); ruff caught the undefined name before any commit.

## Known Stubs

None.

## Threat Flags

None beyond the plan's threat model (T-05-66..T-05-68 covered by the tests and checks above).

## Next Phase Readiness

The pause switch now means the same thing in every section (India options, futures, commodities, crypto perps, BTC straddle, BTC strangle). The dashboard Pause / Resume control (05-08/09) can post `{"paused": true|false}` to `/api/tenant/pause`.

## Self-Check: PASSED

- Files exist: `tests/test_tenant_pause_crypto.py`, `crypto/lanes.py`, `crypto/btc_straddle.py`, `crypto/btc_strangle.py`.
- Commits exist: `0418b43`, `1418e7d`, `73d064e`, `f9a3f7b`.
- Acceptance criteria and plan-level verification re-run after the last commit (61 passed, locks 14, ruff clean, money-path diff empty).

---
*Phase: 05-tenant-isolation-foundation*
*Completed: 2026-10-17*
