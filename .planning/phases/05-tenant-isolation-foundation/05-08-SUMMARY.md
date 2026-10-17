---
phase: 05-tenant-isolation-foundation
plan: 08
subsystem: infra
tags: [multi-tenancy, risk-notice, transparency, lots]
status: complete

requires:
  - phase: 05-tenant-isolation-foundation
    provides: tenant.status() / notices shape and GET /api/tenant/status (05-01), lots_settings_summary and lots cap (05-05)
provides:
  - tenant.exposure_notice() - plain-words tightened / stopped notice built from risk_manager's own numbers
  - "exposure" block and a tightened/stopped entry in GET /api/tenant/status notices
  - effective_lots, lots_reduced and per-index effective_order_quantity in lots_settings_summary()
  - tests/test_tenant_notice.py (14 tests incl. parametrized), 2 new tests in tests/test_trade_lots.py
affects: [05-09, 05-10]

actuals:
  tokens: 9000
  tasks: 2
  commits: 4

tech-stack:
  added: []
  patterns:
    - "Display-only: notice reads account_day() for the numbers and india_lots(configured) for the size - the order path's own function"
    - "Read failure returns a normal-level notice with every number None; never raises"

key-files:
  created:
    - tests/test_tenant_notice.py
  modified:
    - index_ai/tenant.py
    - index_ai/trade_lots.py
    - tests/test_trade_lots.py
    - tests/test_tenant.py

key-decisions:
  - "exposure_notice is display only; risk_manager.py, risk.py, risk_policy.py are byte-identical to the plan-creation commit"
  - "existing order_quantity keeps meaning 'configured size'; today's real size is the new effective_order_quantity"
  - "A tightened day at 1 lot never claims a reduction (separate headline and detail)"

requirements-completed: [ISOL-04]

coverage:
  - id: D1
    description: "Tightened day: headline 'New India trades are 1 lot today instead of 3.' with the lost and limit rupees and 'tomorrow' in plain words, in status() notices"
    requirement: ISOL-04
    verification:
      - kind: unit
        ref: "tests/test_tenant_notice.py#test_tightened_day_is_shown_plainly"
        status: pass
    human_judgment: false
  - id: D2
    description: "Stopped day is shown as stopped, with open trades keep their stops / close them yourself / tomorrow"
    requirement: ISOL-04
    verification:
      - kind: unit
        ref: "tests/test_tenant_notice.py#test_stopped_day_is_shown_as_stopped"
        status: pass
    human_judgment: false
  - id: D3
    description: "Tightened at 1 lot does not claim a cut; effective lots always equal risk_manager.india_lots; read failure never raises; no jargon"
    requirement: ISOL-04
    verification:
      - kind: unit
        ref: "tests/test_tenant_notice.py#test_tightened_at_one_lot_does_not_claim_a_cut"
        status: pass
      - kind: unit
        ref: "tests/test_tenant_notice.py#test_effective_lots_match_the_order_path"
        status: pass
      - kind: unit
        ref: "tests/test_tenant_notice.py#test_read_failure_never_raises"
        status: pass
      - kind: unit
        ref: "tests/test_tenant_notice.py#test_no_jargon_in_any_notice"
        status: pass
    human_judgment: false
  - id: D4
    description: "GET /api/tenant/status carries the exposure block and the tightened notice"
    requirement: ISOL-04
    verification:
      - kind: unit
        ref: "tests/test_tenant_notice.py#test_status_route_carries_exposure"
        status: pass
    human_judgment: false
  - id: D5
    description: "lots_settings_summary adds effective_lots / lots_reduced / effective_order_quantity; existing keys unchanged"
    requirement: ISOL-04
    verification:
      - kind: unit
        ref: "tests/test_trade_lots.py#test_summary_shows_effective_lots_on_a_tightened_day"
        status: pass
      - kind: unit
        ref: "tests/test_trade_lots.py#test_summary_effective_equals_configured_on_a_normal_day"
        status: pass
    human_judgment: false
  - id: D6
    description: "Wording reads naturally to a non-technical owner (the dashboard rendering is a later plan)"
    requirement: ISOL-04
    verification: []
    human_judgment: true
    rationale: "Plain-language adequacy is a judgment call; tests only forbid jargon words"

duration: 15 min
completed: 2026-10-17
---

# Phase 5 Plan 8: Tightened / Stopped Day Notice Summary

**Plain-words "reduced today" / "stopped" notice and effective-lots keys, built from the risk manager's own numbers and shown through GET /api/tenant/status, with no change to any risk decision.**

## Performance

- Duration: ~15 min; 4 commits (2 RED, 2 GREEN); 5 files changed (1 new).

## Accomplishments

- `tenant.exposure_notice()` maps the risk manager's NORMAL / TIGHTENED / STOPPED to a plain level, headline and detail (D-05), plus configured vs effective lots and the lost / limit rupees and percent used. Effective lots come from `risk_manager.india_lots(configured)`, the same function new orders use.
- `tenant.status()` gains an `exposure` block and, when tightened or stopped, appends a `{level, headline, detail}` notice after any paused / limit notice. A read failure returns a normal notice with `None` numbers.
- `lots_settings_summary()` gains `effective_lots`, `lots_reduced` and per-index `effective_order_quantity`. `order_quantity` still means the configured size, so existing consumers (`policy_summary`, the lots endpoints) are unchanged.

## Task Commits

1. Task 1 (tracer) RED: `ba94c3a` test(05-08) failing notice tests (14 failed as expected)
2. Task 1 GREEN: `34a4d39` feat(05-08) exposure_notice and status exposure block
3. Task 2 RED: `80c1351` test(05-08) failing effective-lots tests
4. Task 2 GREEN: `8c30abb` feat(05-08) effective lots in lots_settings_summary

Tracer gate: HUMAN_VERIFY_MODE end-of-phase with an automated-only verify; re-ran tracer verify (54 passed incl. tenant/risk/isolation/pause suites) before expanding. Tracer verified end-to-end - expanding.

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 3 - Blocking] Existing status key-set test updated**
- **Found during:** Task 1 GREEN
- **Issue:** `tests/test_tenant.py::test_status_route_is_read_only` asserts the exact key set of GET /api/tenant/status; the new `exposure` key (required by the plan) broke it. The file is not in the plan's files_modified.
- **Fix:** added `"exposure"` to the expected set (one line); no other assertion touched.
- **Commit:** 34a4d39

**Total deviations:** 1 auto-fixed (1 blocking). **Impact:** none beyond the one-line test edit.

## Checklist Review (reviewer agents applied by hand - no subagent tool)

trading-safety-reviewer:
1. Blocking I/O on the event loop: no new async handlers. GET /api/tenant/status already runs `tenant.status` in `asyncio.to_thread`; `lots_settings_summary` callers (`/api/settings/lots`, `_status_payload`, startup `_touch`) are all off-loop. PASS.
2. Read-modify-write races: nothing is written. `adjust_lots_per_trade` still holds `_LOTS_LOCK` while `set_lots_per_trade` builds the summary; the summary now also reads `account_day()` (a DB and crypto-journal read) inside that lock, so the hold is slightly longer. No lock inside that read ever calls back into the lots lock, so no deadlock. No new locks (count stays 14). NOTE only.
3. Arming interlock / 4. cost model / 5. order sequencing: untouched. Money-path diff vs plan-creation commit is empty for all listed files, including risk_manager.py, risk.py, risk_policy.py. PASS.
4. Notice honesty (plan-specific): effective lots equal `india_lots(configured)` for every state (parametrized test); tightened-at-1-lot never says "instead of". PASS.

Finding to be aware of (not a defect): `exposure_notice()` calls `account_day()` once for the numbers and `india_lots()` calls it again for the size, so a loss landing between the two reads could show numbers and size from slightly different instants. Cost is a notice that is one scan stale at the exact threshold; orders themselves are unaffected.

test-isolation-reviewer:
1. No notify / Telegram path is reachable (display code only); TELEGRAM_* never set.
2. No broker or HTTP calls. `_crypto_live_usd_today` is patched to 0.0 in every test, so the real crypto journal is never read; `today_live_realized_pnl` is patched.
3. DB, tenant.json and pause.json are redirected to tmp_path by the conftest autouse fixture; no real memory/ or .env touched. TestClient used without a with-block; the API server was not started.
4. conftest.py not modified. PASS, no findings.

## Verification

- `python -m pytest tests/test_tenant_notice.py tests/test_tenant.py tests/test_trade_lots.py tests/test_tenant_size.py tests/test_risk_manager.py tests/test_oi_signals.py tests/test_tenant_pause.py tests/test_tenant_isolation.py -q`: 76 passed.
- `tests/test_tenant_notice.py`: 14 passed (acceptance needs 8+). `tests/test_trade_lots.py`: 9 passed (7 before + 2).
- Acceptance greps: `def exposure_notice` and `india_lots(configured)` match in tenant.py; `grep -c` of the three new key names in trade_lots.py prints 3.
- Money path diff vs `docs(05): create phase plan` commit: clean (all files in the plan's list). risk_policy.py unchanged.
- Locks: 14 (unchanged). Ruff over index_ai/ crypto/ investing/ commodities/ scripts/: All checks passed.
- Full suite not run (orchestrator does).

## Known Stubs

None.

## Threat Flags

None - no new endpoint, auth path or file access; the notice only reads existing journals through the risk manager.

## Next Phase Readiness

The dashboard (a later plan) can render `status.exposure` / `notices` and show `lots_settings_summary().effective_lots` ("today: 1 lot").

## Self-Check: PASSED

- tests/test_tenant_notice.py and this SUMMARY exist; commits ba94c3a, 34a4d39, 80c1351, 8c30abb found in git log.
