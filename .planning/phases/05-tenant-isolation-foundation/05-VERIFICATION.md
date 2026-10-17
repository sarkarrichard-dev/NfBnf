---
phase: 05-tenant-isolation-foundation
verified: 2026-10-17T12:00:00+05:30
status: human_needed
score: 8/8 must-haves verified
behavior_unverified: 0
overrides_applied: 0
human_verification:
  - test: "After a server restart, open the dashboard with no arming: flip the Automated trading switch to Paused and back, check the notice bar, and look at the lot limit line in the Execution panel"
    expected: "Paused shows the 'Your automated trading is paused' notice with a Resume button; Resume clears it; a tightened or stopped day shows a plain notice and 'Today: N lots per trade'; the lot limit line appears only when an account limit exists"
    why_human: "Visual layout, wording and feel of the dashboard cannot be judged from code. The built bundle (dashboard/dist) contains the new code, but a running server was not used."
  - test: "Answer the first outside subscriber's starting size limit (lots for India, dollars for crypto) when provisioning"
    expected: "Richard picks two numbers; python -m scripts.tenant_admin init refuses to run without both (there is no default)"
    why_human: "It is the operator's business decision, not something code can decide."
coincidental_reliance_items: []
---

# Phase 5: Tenant Isolation Foundation Verification Report

**Phase Goal:** Each subscriber's trading runs in its own isolated environment, with separate risk state, sizing, kill switch and pause, so one subscriber's activity never reads or writes another's.
**Verified:** 2026-10-17
**Status:** human_needed (all automated checks pass; two items need Richard)
**Re-verification:** No, initial verification

## Goal Achievement

### Observable Truths

| # | Truth | Status | Evidence |
|---|-------|--------|----------|
| 1 | One setting (TENANT_HOME) decides where every per-subscriber file lives; unset = Richard's setup exactly as before (ISOL-01) | VERIFIED | `index_ai/config.py:14-39`: `TENANT_DIR = TENANT_HOME or MEMORY_DIR`; `ENV_PATH` stays `ROOT/.env` and `DB_PATH = TENANT_DIR/trade_memory.sqlite` (= `memory/trade_memory.sqlite`) when unset. Refuses to start if the folder is the app folder, `memory/`, inside `memory/`, or missing. Grep finds no stray `"memory"` path literals in code. |
| 2 | Per-subscriber modules follow the tenant home; shared market data stays in `memory/` and is read-only in a subscriber instance | VERIFIED | 18 `index_ai` files plus `crypto/config.py` (`CRYPTO_MEMORY = TENANT_DIR`), `commodities/lanes.py` use `TENANT_DIR`; journals, state, models, day review, server log, notify dedup, single-instance lock all follow it. Shared files (`market_log`, `spread_samples`, `candle_cache`, `cloud_backup`) use `MEMORY_DIR` and `SHARED_READ_ONLY`. `tests/test_tenant_shared_readonly.py` (8 tests) passes. |
| 3 | Kill switch and risk state are per subscriber; one subscriber's trip never appears in another (ISOL-01) | VERIFIED | `risk.kill_switch_state`, `risk_manager.account_day` and `crypto.executor.kill_switch` read the tenant's own DB and journal. `test_kill_switch_trip_never_crosses` and `test_two_subscribers_side_by_side` run two real subprocesses with different homes: tenant 2 goes STOPPED, disarmed, paused; tenant 3 stays NORMAL, ungated, nothing written into its folder. A fresh tenant 2 process still sees its stop and pause. Passed in my own run. |
| 4 | Position size is set as an absolute value up to an operator ceiling; read clamp, write refusal, plain 400s (ISOL-02) | VERIFIED | `tenant.limits()` reads `tenant.json` (written only by `scripts/tenant_admin.py`); missing, unreadable or invalid limit in a subscriber home holds size at 1 lot / $1 with a notice. `trade_lots.get_lots_per_trade` clamps on read (`lots_cap`); `set_lots_per_trade` raises `LotsAboveLimit` -> plain 400 in `server.py`. Crypto margin clamped in `crypto/config.crypto_settings` and refused in `crypto/api.py` (400). Delta path serialised by `_LOTS_LOCK`; `.env` writes under the existing env lock; handlers use `asyncio.to_thread`. `test_concurrent_size_updates` (two processes, 8 threads each) passes. |
| 5 | Pause switch: `POST /api/tenant/pause`, six lane gates after exit handling, fail-closed on unreadable file, survives restart (ISOL-03) | VERIFIED | `tenant_api.py` takes absolute `paused` bool only, plain 400 on junk, off the event loop. `tenant.paused()` is checked in: India scanner (after exits, `scanner.py:900`), futures paper (`paper.py:345`, after the position-management block), commodities (`lanes.py:345`), crypto perp lanes (`crypto/lanes.py:456`, entries gated, exits and max-hold close still run), BTC straddle, BTC strangle. `pause_state()` returns paused=True when the file is unreadable or malformed. Persisted in `pause.json` via atomic write. `tests/test_tenant_pause*.py` pass, including exits-still-run, corrupt-file, restart, and per-subscriber tests. |
| 6 | Tightened or stopped state is shown plainly, not silently (ISOL-04) | VERIFIED | `tenant.exposure_notice()` builds plain sentences from `risk_manager.account_day()` and the same `india_lots()` that sizes orders; `GET /api/tenant/status` serves them. Dashboard: `TenantNotice` (App.tsx), 'Automated trading' switch and 'Today: N lots per trade' / account limit lines (ExecutionPanel.tsx), `useTenant` hook calls both endpoints. `tsc --noEmit` is clean and the built bundle contains the pause route. `test_tenant_notice.py` covers normal, tightened (incl. already 1 lot), stopped, read failure, and no-jargon. |
| 7 | Subscriber password rules | VERIFIED | `server.py:503-512`: a subscriber instance refuses to start without a 12+ character `DASHBOARD_PASSWORD` in its own `.env`; the middleware gates `/api/tenant/*` (test_pause_routes_need_the_dashboard_password). `tenant_admin init` generates and prints it once. |
| 8 | `scripts/tenant_admin.py` creates a subscriber folder with required limits | VERIFIED | `init`, `limits`, `show` subcommands; both limits required (no default); refuses app folder, `memory/` and existing tenant file; `--copy-strategy-from` deny-lists secrets, mode and arming flags, and sizes. `tests/test_tenant_admin.py` passes. |

**Score:** 8/8 truths verified (0 behaviour-unverified)

### Required Artifacts

| Artifact | Status | Details |
|----------|--------|---------|
| `index_ai/config.py` (TENANT_DIR, SHARED_READ_ONLY) | VERIFIED | Substantive and imported across modules |
| `index_ai/tenant.py` (259 lines) | VERIFIED | limits, pause, exposure_notice, status all implemented, imported by trade_lots, crypto, lanes, scanner |
| `index_ai/tenant_api.py` | VERIFIED | Router included in `server.py:582` |
| `scripts/tenant_admin.py` (225 lines) | VERIFIED | Tested end to end |
| `dashboard/src/components/TenantNotice.tsx`, `hooks/useTenant.ts`, ExecutionPanel changes | VERIFIED | Wired in App.tsx and ExecutionPanel; data flows from real endpoints (not hardcoded) |
| `tests/test_tenant*.py` (10 files, `_tenant_worker.py`) | VERIFIED | 109 tests pass |

### Key Link Verification

| From | To | Via | Status |
|------|----|-----|--------|
| `tenant.limits` | `trade_lots.lots_cap` / `crypto_settings` / crypto API | direct call | WIRED |
| `tenant.paused` | six lane entry points | direct call after exit handling | WIRED |
| `risk_manager.account_day` / `india_lots` | `tenant.exposure_notice` -> `/api/tenant/status` -> `TenantNotice` | function call and `useTenant` query | WIRED |
| `useSetPaused` | `POST /api/tenant/pause` | `api()` with `{paused}` | WIRED |

### Behavioral Spot-Checks

| Behavior | Command | Result | Status |
|----------|---------|--------|--------|
| All tenant tests | `python -m pytest -q tests/test_tenant*.py` | 109 passed | PASS |
| Full suite (run once) | `python -m pytest -q` | 1091 passed, 1 failed | PASS with note below |
| Types | `npx tsc --noEmit` (dashboard) | clean | PASS |
| Lint | `ruff check index_ai/` | All checks passed | PASS |

Note: the one failure, `tests/test_commodities.py::test_lane_plumbing_open_then_close`, fails only because today (Saturday 2026-10-17) is not an MCX trading day (`commodities/lanes.py:394` returns early). This is the known weekend test, untouched by Phase 5, and not a gap.

### Probe Execution

None declared. SKIPPED.

### Requirements Coverage

| Requirement | Source Plans | Description | Status | Evidence |
|-------------|--------------|-------------|--------|----------|
| ISOL-01 | 05-01, 02, 03, 04, 10 | Isolated worker with own risk state and kill switch | SATISFIED | Truths 1-3 |
| ISOL-02 | 05-01, 05, 09, 10 | Absolute size under operator ceiling, under lock | SATISFIED | Truth 4 |
| ISOL-03 | 05-01, 06, 07, 09, 10 | Pause stops only that subscriber's new automated orders | SATISFIED | Truth 5 |
| ISOL-04 | 05-08, 09, 10 | Tightened state shown plainly | SATISFIED (visual look pending, see human items) | Truth 6 |

No orphaned requirements: REQUIREMENTS.md maps exactly ISOL-01..04 to Phase 5, and all four appear in plan frontmatter. REQUIREMENTS.md still shows these four as unchecked and "Pending"; the orchestrator should tick them when closing the phase.

### Anti-Patterns Found

No TBD/FIXME/XXX in the phase's new files. No stubs or hardcoded-empty data on the rendering path.

| File | Pattern | Severity | Impact |
|------|---------|----------|--------|
| `index_ai/market_context/oi_flow.py:123`, `context.py:153`, `vix.py`, `participant_oi.py`, `strategies/futures/paper.py:162` | A subscriber instance can still write the small shared caches (`oi_snapshots.json`, `market_context.json`, vix, participant OI, stock ATR) with plain non-atomic `write_text` | Warning (accepted) | Market data identical for everyone, no subscriber data. Allowed by amended D-01 until the shared-data service exists in the AWS phase. Residual risk: `oi_snapshots.json` is an append-history list, so two processes could lose an update or read a half-written file (reads are wrapped in try/except). Revisit in the AWS phase. |
| `server.py:2007` | Manual `execute_plan` endpoint is not pause-gated | Info | Intentional: pause covers new AUTOMATED trades only (D-03); manual actions stay available. |

### Human Verification Required

1. **Dashboard look after a restart (no arming).** Restart the server, open the dashboard, switch Automated trading to Paused and back, confirm the notice bar and Resume button, and check the 'Today: N lots per trade' and account-limit lines. Expected: plain wording, nothing jargon-heavy, switch moves instantly. Why human: visual and feel cannot be verified from code.
2. **First outside subscriber's size limit.** Richard supplies the lots (India) and dollar (crypto) ceilings at provisioning. Why human: an operator business decision.

### Gaps Summary

No gaps. Every must-have is backed by code that exists, is wired and is exercised by passing tests, including real two-process side-by-side isolation. The phase reaches `human_needed` only because the dashboard look and the first subscriber's size limit are Richard's to confirm. The accepted shared-cache warning is recorded above.

---

_Verified: 2026-10-17_
_Verifier: Claude (gsd-verifier)_
