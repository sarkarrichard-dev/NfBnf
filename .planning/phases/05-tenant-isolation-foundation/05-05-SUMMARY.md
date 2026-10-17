---
phase: 05-tenant-isolation-foundation
plan: 05
subsystem: infra
status: complete
tags: [multi-tenancy, sizing, operator-limit, lots, crypto-margin, tenant-admin]
requires:
  - phase: 05-tenant-isolation-foundation
    provides: "05-01 index_ai/tenant.py limits(); 05-03 tests/_tenant_worker.py subprocess harness"
provides:
  - "Operator size ceiling enforced on write (plain 400) and on read (clamp in get_lots_per_trade and crypto_settings) for India lots and crypto $ margin"
  - "Plain-400 validation of junk on POST /api/settings/lots and POST /api/crypto/config (never 422/500)"
  - "scripts/tenant_admin.py init / limits / show: subscriber folder, limits, random dashboard password printed once, secret-free --copy-strategy-from"
  - "fresh_start refuses in a subscriber instance; /tenants/ git-ignored"
  - "Two-subscriber concurrent size-update proof (separate processes, 8 threads each, integrity ok)"
affects: [05-06, 05-10]
actuals:
  tokens: 10200
  tasks: 3
  commits: 3
tech-stack:
  added: []
  patterns:
    - "Limit lives in tenant.json (operator-only file, outside .env and every API); the two single read sources clamp, the single lots writer refuses"
    - "Wrong-type inputs typed Any/Body(None) so they reach the handler and get a plain 400 instead of FastAPI's 422"
key-files:
  created:
    - scripts/tenant_admin.py
    - tests/test_tenant_size.py
    - tests/test_tenant_admin.py
  modified:
    - index_ai/trade_lots.py
    - index_ai/server.py
    - crypto/config.py
    - crypto/api.py
    - scripts/fresh_start.py
    - .gitignore
key-decisions:
  - "No new lock: lots stay one SQLite upsert, delta keeps _LOTS_LOCK, margin keeps the .env writer lock (lock count 14)"
  - "Sizing endpoints stay subscriber controls (no require_admin_secret); the ceiling, not the endpoint, is the protection"
  - "Numeric strings still work for lots and margin; decimals/booleans for lots are refused (plan-described tightening of the old int() coercion)"
requirements-completed: [ISOL-02]
coverage:
  - id: D1
    description: "India lots cannot exceed the account limit on save (plain 400) or on read (every order path and the daily loss budget follow the clamp); no tenant.json means no change"
    requirement: ISOL-02
    verification:
      - kind: unit
        ref: "tests/test_tenant_size.py#test_read_side_clamp"
        status: pass
      - kind: unit
        ref: "tests/test_tenant_size.py#test_no_limit_file_means_no_clamp"
        status: pass
      - kind: unit
        ref: "tests/test_tenant_size.py#test_set_above_limit_is_refused"
        status: pass
    human_judgment: false
  - id: D2
    description: "Junk on the lots endpoint (text, decimals, booleans, out of range, non-object body, bad delta) gets a plain 400; numeric strings still work; GET runs off the event loop"
    requirement: ISOL-02
    verification:
      - kind: integration
        ref: "tests/test_tenant_size.py#test_lots_endpoint_validation"
        status: pass
    human_judgment: false
  - id: D3
    description: "Crypto $ margin clamps to the limit on read, is refused above it on save, and Infinity/NaN/text/bool/list are refused for margin and deploy cap; Richard's instance unchanged"
    requirement: ISOL-02
    verification:
      - kind: unit
        ref: "tests/test_tenant_size.py#test_margin_read_side_clamp"
        status: pass
      - kind: integration
        ref: "tests/test_tenant_size.py#test_margin_endpoint_validation"
        status: pass
      - kind: integration
        ref: "tests/test_tenant_size.py#test_margin_no_limit_file_changes_nothing"
        status: pass
    human_judgment: false
  - id: D4
    description: "Two subscribers changing sizes at the same moment both end correct: own values only, no .env key lost, journal integrity ok, every over-limit attempt refused"
    requirement: ISOL-02
    verification:
      - kind: integration
        ref: "tests/test_tenant_size.py#test_concurrent_size_updates"
        status: pass
    human_judgment: false
  - id: D5
    description: "Operator script creates the subscriber folder, requires both limits, writes a random password once, copies strategy settings without secrets/arming/size keys; fresh_start refuses in a subscriber instance"
    requirement: ISOL-02
    verification:
      - kind: unit
        ref: "tests/test_tenant_admin.py#test_init_sets_a_dashboard_password_printed_once"
        status: pass
      - kind: unit
        ref: "tests/test_tenant_admin.py#test_copy_strategy_never_copies_secrets"
        status: pass
      - kind: unit
        ref: "tests/test_tenant_admin.py#test_fresh_start_refuses_in_a_subscriber_instance"
        status: pass
    human_judgment: false
duration: ~35 min
completed: 2026-10-17
---

# Phase 5 Plan 05: Per-subscriber size under the operator's limit Summary

**A subscriber sets their own India lots and crypto $ margin as absolute values, never above the ceiling the operator wrote in their tenant.json (refused with a plain 400 on save, clamped on read), plus an offline operator script that creates the subscriber's folder with a random dashboard password.**

## Accomplishments

- `trade_lots`: `LotsAboveLimit`, `lots_cap()`, read clamp in `get_lots_per_trade()`, write refusal in `set_lots_per_trade()`, and `max_lots` / `account_max_lots` / `limit_note` in the summary. The daily loss budget (Rs 9,000 x lots) follows automatically (18,000 at a 2-lot limit, tested).
- `POST /api/settings/lots` takes any body, returns the plain sentences from the plan for junk and for over-limit, and `GET` now runs in `asyncio.to_thread`.
- `crypto_settings()` clamps `margin_per_position_usd`; `POST /api/crypto/config` refuses margin above the limit and Infinity/NaN/text/bool/list for margin and deploy cap before anything is written (`_dollars()` helper).
- `scripts/tenant_admin.py` (`init`, `limits`, `show`); `fresh_start` refuses when `SHARED_READ_ONLY`; `/tenants/` in `.gitignore`.
- Two-process, eight-thread test: each subscriber ends on one of its own values, no `.env` key lost, SQLite integrity ok, refusals == over-limit attempts.

## Task Commits

1. Task 1 (tracer): `5eb3503` - India lots read clamp, write refusal, plain 400s
2. Task 2: `9d0dc4b` - crypto margin limit, plain 400s, two-subscriber concurrency proof
3. Task 3: `98a670c` - tenant_admin script, fresh_start guard, .gitignore

Tracer gate (auto-style): the task `<verify>` (39 passed) was run end to end before expansion; passed.

## Verification

- Plan-level pytest (10 files: test_tenant_size, test_tenant_admin, test_tenant, test_trade_lots, test_risk_manager, test_crypto_api, test_crypto_phase1, test_fresh_start, test_live_arming, test_admin_auth): **115 passed**.
- Task acceptance criteria: all pass (test_tenant_size 8 passed, test_tenant_admin 19 passed; the three `grep` checks on trade_lots/server, `_dollars`/`math.isfinite`, `secrets.token_urlsafe`, `required=True` count 4, `^/tenants/` present, `python -m scripts.tenant_admin --help` lists init/limits/show).
- Locks: `grep ... | wc -l` = **14** (zero added).
- Ruff `index_ai/ crypto/ investing/ commodities/ scripts/` plus the two new test files: **All checks passed**.
- Money-path diff vs the plan-creation commit (executor, dhan_orders, exit, trailing, credit_spread, instruments, charges, spread_calib, risk_manager, risk, risk_policy, execution_safety, crypto executor/live/sizing): **empty (exit 0)**.
- crypto/config.py diff mentions none of `live_orders_enabled|live_armed|trading_mode|api_key|api_secret`: 0 lines.
- Real `memory/` untouched (57 entries before and after a manual `tenant_admin init` into a temp folder); real `.env` never read.

## Decisions Made

- Sizing endpoints stay subscriber controls; the ceiling in `tenant.json` (written only by the offline script) is the protection (T-05-25).
- The password is printed once to stdout only; never passed to a logger, `tenant.json` or `show` (T-05-26b).
- `--copy-strategy-from` prints key names only; deny-list covers secrets, broker, Telegram, arming, sizing and tenant/deploy keys (T-05-28/29).

## Deviations from Plan

None that change behaviour. Notes:

1. **[Process] TDD ordering** - Task 1/2 tests were written and run RED (collection error / 3 failures) before the code, but each task was committed as one `feat` commit (test + code together) rather than separate `test`/`feat` commits. Task 3's tests were written before the script, but the script was written before the first run (the import of `scripts.tenant_admin` would have failed collection), so there is no separate RED run for it.
2. **[Test detail] copy-strategy value check** - the plan's "stdout contains none of 's','t','k','p','a'" cannot be asserted as substring checks (single letters appear in any English text). The test asserts `abc` is absent, that the "Copied:" / "Not copied:" lines carry names only (no `=` and no standalone secret value), and that no `=value` pattern appears anywhere in the output.
3. **[Test detail] argparse exit codes** - `--max-lots 2.5` / `--max-margin-usd x` are rejected by argparse itself (exit 2, SystemExit) rather than the script's own range check (exit 1); the refusal test accepts either non-zero code and asserts nothing is created.
4. **Known and left unchanged (per plan):** a whole `POST /api/crypto/config` body that is not a JSON object still gets FastAPI's 422, because its other twenty fields are typed; the dashboard never sends one.
5. **Behaviour tightening on the lots endpoint (plan-described):** lots `2.5` / `true` / `"abc"` and delta `"1"` / `null` used to be coerced by `int()` or crash with 500; they now get a plain 400. The dashboard sends whole numbers, so nothing it does changes. The stepper in `ExecutionPanel.tsx` still caps at 10 client-side (file not in this plan); a subscriber with a lower limit sees the plain 400 sentence in the error toast.

## Hand-applied reviewer checklists (no subagent tool available)

**trading-safety-reviewer**
- Default instance unchanged: no `tenant.json` -> `limits()` returns `None`/`None`; `lots_cap()` = 10 = the old `_clamp_lots` ceiling so `min(value, 10)` is a no-op on already-clamped values; `crypto_settings()` passes the margin through unmodified when the cap is `None`. Tests: `test_no_limit_file_means_no_clamp`, `test_margin_no_limit_file_changes_nothing`, `test_margin_read_side_clamp` (500 stays 500), plus the pre-existing `test_trade_lots` / `test_risk_manager` / `test_crypto_api` / `test_crypto_phase1` all green.
- Arming, order placement, stops/trails, strategy parameters: not touched; money-path diff empty.
- No other reader bypasses the clamps: `grep` shows `CRYPTO_MARGIN_PER_POSITION_USD` read only in `crypto_settings()` and `LOTS_PER_TRADE` only via `_default_lots_from_env()` -> `get_lots_per_trade()`.
- Blocking I/O: lots POST body stays in `asyncio.to_thread`; GET moved into it; crypto handler remains a plain `def` (thread pool).
- No new lock; absolute lots are one upsert; delta path keeps `_LOTS_LOCK`. Resolution: none needed.
- Finding (info): `adjust_lots_per_trade` computes `get_lots_per_trade() + delta` from the clamped read, so a delta from an over-limit stored value starts at the limit; this is the safe direction. No change.

**test-isolation-reviewer**
- All new tests use tmp paths via conftest's autouse fixture (`TENANT_FILE`, `ENV_PATH`, `DB_PATH`); no test sets `TELEGRAM_*`; `TestClient(app)` is never a context manager; `_crypto_live_usd_today` and `today_live_realized_pnl` are patched wherever the day state is reached; subprocess workers get explicit env via `tests/_tenant_worker.py` (PYTEST_CURRENT_TEST set, no `index_ai.server` import, `PYTHONIOENCODING=utf-8` on the one CLI `--help` subprocess); no weekday dependence.
- `test_init_refuses_bad_homes` aims at the real repo root / `memory/` paths but asserts refusal before anything is created and that nothing was written (including the `inside_memory` case, which must not exist afterwards). Resolution: none needed.
- The `--help` test runs the CLI in a subprocess with the real repo as cwd; it only prints help (no side effects).

## Known Stubs

None.

## Threat Flags

None beyond the plan's register (T-05-25 to T-05-32 all mitigated as listed).

## Next Phase Readiness

Ready for 05-06. The operator now has `python -m scripts.tenant_admin init ...`; Richard still decides the actual per-subscriber numbers at provisioning time (no default in code).

## Self-Check: PASSED

- Created files present: scripts/tenant_admin.py, tests/test_tenant_size.py, tests/test_tenant_admin.py.
- Commits present: 5eb3503, 9d0dc4b, 98a670c.
- Acceptance criteria and plan-level verification re-run above.
