---
phase: 05-tenant-isolation-foundation
plan: 01
subsystem: infra
tags: [multi-tenancy, tenant-home, fastapi, sqlite, pytest-subprocess]

requires:
  - phase: 04-ci-and-safety-net
    provides: green suite and lint baseline this plan is measured against
provides:
  - TENANT_HOME switch in index_ai/config.py (TENANT_DIR, SHARED_READ_ONLY, tenant-aware ENV_PATH and DB_PATH)
  - index_ai/tenant.py (tenant_id, limits, pause_state, paused, set_paused, status)
  - read-only GET /api/tenant/status
  - subscriber instance refuses to start without a 12+ character dashboard password
  - tests/_tenant_worker.py subprocess harness plus path probe helpers reused by plans 05-02..05-10
affects: [05-02, 05-03, 05-04, 05-05, 05-06, 05-07, 05-08, 05-09, 05-10]

actuals:
  tokens: 8600
  tasks: 3
  commits: 4

tech-stack:
  added: []
  patterns:
    - "One process = one subscriber; TENANT_HOME read once from the real process environment"
    - "Absolute-overwrite pause flag (atomic_write_json), no lock"
    - "Subprocess tenant workers with an explicit environment (no TELEGRAM_*, no TENANT_*, PYTEST_CURRENT_TEST set)"

key-files:
  created:
    - index_ai/tenant.py
    - index_ai/tenant_api.py
    - tests/_tenant_worker.py
    - tests/test_tenant.py
    - tests/test_tenant_isolation.py
    - tests/test_tenant_paths.py
  modified:
    - index_ai/config.py
    - index_ai/learning.py
    - index_ai/server.py
    - tests/conftest.py

key-decisions:
  - "TENANT_HOME unset keeps every path byte-for-byte as before (ENV_PATH stays repo-root .env, DB_PATH stays memory/trade_memory.sqlite); proven in a fresh process"
  - "Unreadable pause.json fails closed for NEW entries only; Resume overwrites the bad file"
  - "In a subscriber home a missing or invalid size limit holds the size at 1 lot / $1 with a plain notice, never unlimited"
  - "The tenant router is mounted unguarded so a broken tenant module stops the server instead of hiding the subscriber's controls"

requirements-completed: [ISOL-01, ISOL-02, ISOL-03]

coverage:
  - id: D1
    description: "With TENANT_HOME unset, ENV_PATH, MEMORY_DIR, TENANT_DIR, DB_PATH and SHARED_READ_ONLY are exactly today's"
    requirement: ISOL-01
    verification:
      - kind: integration
        ref: "tests/test_tenant_paths.py#test_default_home_is_unchanged"
        status: pass
    human_judgment: false
  - id: D2
    description: "With TENANT_HOME set, the settings file, journal, tenant.json and pause.json live in the subscriber's folder; shared market data stays shared"
    requirement: ISOL-01
    verification:
      - kind: integration
        ref: "tests/test_tenant_paths.py#test_tenant_constants_inside_home"
        status: pass
    human_judgment: false
  - id: D3
    description: "A TENANT_HOME that is the app folder, memory/, inside memory/, or missing stops the process at import"
    requirement: ISOL-01
    verification:
      - kind: integration
        ref: "tests/test_tenant_paths.py#test_tenant_home_must_be_its_own_existing_folder"
        status: pass
    human_judgment: false
  - id: D4
    description: "Two subscriber processes side by side keep their own lots, crypto margin, pause flag, size limits and journal rows"
    requirement: ISOL-02
    verification:
      - kind: integration
        ref: "tests/test_tenant_isolation.py#test_two_homes_keep_their_own_settings"
        status: pass
    human_judgment: false
  - id: D5
    description: "GET /api/tenant/status answers for this instance only, is read-only, has no parameters and leaks no file path"
    requirement: ISOL-03
    verification:
      - kind: integration
        ref: "tests/test_tenant.py#test_status_route_is_read_only"
        status: pass
      - kind: integration
        ref: "tests/test_tenant_isolation.py#test_status_route_answers_for_its_own_home"
        status: pass
    human_judgment: false
  - id: D6
    description: "Size limits fall to the smallest on any bad or missing value in a subscriber home; pause is absolute and fails closed when unreadable"
    requirement: ISOL-02
    verification:
      - kind: unit
        ref: "tests/test_tenant.py (limits and pause tests)"
        status: pass
    human_judgment: false
  - id: D7
    description: "A subscriber instance refuses to start without a 12+ character DASHBOARD_PASSWORD; Richard's local setup still starts without one"
    requirement: ISOL-01
    verification:
      - kind: integration
        ref: "tests/test_tenant.py#test_subscriber_instance_needs_a_dashboard_password"
        status: pass
    human_judgment: false

duration: 40min
completed: 2026-10-17
status: complete
---

# Phase 5 Plan 01: Tenant home switch Summary

**One setting, TENANT_HOME, decides where a subscriber's own files live; two real subscriber processes side by side keep their own lots, margin, pause flag, size limits and journal rows, and Richard's setup (no TENANT_HOME) resolves to exactly today's paths.**

## Baseline (recorded before the first edit)

Full suite, run once before touching any file, as the phase baseline the 05-10 gate compares against:

- Command: `python -m pytest -q -p no:cacheprovider --deselect tests/test_commodities.py::test_lane_plumbing_open_then_close`
- HEAD at baseline: `60849e5` (docs(05): plans verified, ready to execute)
- Result: **980 passed, 0 failed**, 1 deselected, 2 warnings, 223.21 s (3 min 43 s)
- Failing test ids: **none**. `tests/test_trade_brain.py::test_crypto_track_record_rule_reads_the_crypto_journal` passed in this full run (it did not fail).
- Lint: `python -m ruff check index_ai/ crypto/ investing/ commodities/ scripts/` = All checks passed. Lock count = 14.

After this plan (HEAD `9bca0a8`) the same command gives **999 passed, 0 failed**, 1 deselected, 217.55 s (980 + 19 new tests). Ruff still clean, lock count still 14.

## Performance

- **Duration:** about 40 min (including the 3m43s baseline and a 3m37s closing full run)
- **Tasks:** 3 (1 tracer, 2 auto)
- **Files modified:** 10 (6 new, 4 changed): 741 insertions, 22 deletions

## Accomplishments

- `index_ai/config.py`: new tenant block replacing only the path lines. `TENANT_DIR`, `SHARED_READ_ONLY`, tenant-aware `ENV_PATH` and `DB_PATH`; two import-time refusals (home is the app folder / memory / inside memory; home does not exist). No function or arming line touched.
- `index_ai/learning.py`: imports only `DB_PATH`; `init_db` creates the folder of its own database, so a fresh subscriber home gets a journal.
- `index_ai/tenant.py`: subscriber id, size limit (never silently unlimited in a subscriber home), pause flag (absolute overwrite, no lock, unreadable file holds new entries), plain-language notices.
- `GET /api/tenant/status` (no parameters, off the event loop, behind the dashboard password); a subscriber instance refuses to start without a 12+ character password.
- `tests/_tenant_worker.py`: subprocess harness (explicit environment, no Telegram, no server import) and the path probe helpers every later plan reuses.
- 19 new tests: 2 two-process isolation, 14 unit/route/password, 3 path.

## Task Commits

1. **Task 1 (tracer), RED:** `c4d8d46` (test) - failing two-subscriber isolation test plus worker harness
2. **Task 1 (tracer), GREEN:** `71f293d` (feat) - TENANT_HOME switch, journal in the home, tenant.py
3. **Task 2:** `77ad43b` (feat) - status route, subscriber password rule, conftest tmp tenant files, unit and route tests
4. **Task 3:** `9bca0a8` (test) - path probe helpers and path tests

**Plan metadata:** see the docs(05-01) commit that follows.

The tracer gate (auto mode / end-of-phase, automated-only verify): `tests/test_tenant_isolation.py` re-run end to end after Task 1, 1 passed, then again at the end of the plan with the other 15 tenant tests; expansion proceeded.

## Files Created/Modified

- `index_ai/config.py` - tenant path block, two refuse-to-start checks
- `index_ai/learning.py` - journal folder comes from its own `DB_PATH`
- `index_ai/tenant.py` - the subscriber's small files and `status()`
- `index_ai/tenant_api.py` - `APIRouter(prefix="/api/tenant")`, `GET /status`
- `index_ai/server.py` - mounts the router (unguarded), subscriber password refusal next to the PUBLIC_DEPLOY one
- `tests/conftest.py` - patches `index_ai.tenant.TENANT_FILE` / `PAUSE_PATH` into tmp_path
- `tests/_tenant_worker.py` - `tenant_env`, `start`, `finish`, `run`, `probe_paths`, `assert_default_unchanged`, `assert_inside_home`
- `tests/test_tenant.py`, `tests/test_tenant_isolation.py`, `tests/test_tenant_paths.py` - the new tests

## Decisions Made

- Followed the plan as specified. `ENV_PATH` default deliberately stays `<repo>/.env` (never `memory/.env`) because `TENANT_DIR` defaults to `MEMORY_DIR`.
- `tenant.limits()` treats a present `tenant.json` with a missing or invalid key as "that key at the smallest" in both default and subscriber instances; only an absent file in Richard's default instance means no extra limit (the plan wording only spelled this out for a subscriber's file).

## Reviewer checklists applied by hand (no subagent tool available)

**trading-safety-reviewer**
1. Blocking I/O on the event loop: the only new handler is `async def tenant_status`, which calls `await asyncio.to_thread(tenant.status)` (`index_ai/tenant_api.py:23`). Clean.
2. Read-modify-write: `set_paused` is an absolute atomic overwrite, `tenant.json` is read-only at runtime, no lock added (repo lock count 14 before and after). Clean.
3. Arming interlock: `index_ai/config.py` diff touches only the path block; diff-grep for `def |ARM_LIVE_PHRASE|TOGGLEABLE_FLAGS|ALLOW_LIVE_TRADING|TRADING_MODE` on changed lines prints 0. `tests/test_live_arming.py` and `tests/test_admin_auth.py` green. Clean.
4. Cost model: `charges.py`, `spread_calib.py` unchanged (money-path `git diff --quiet` exit 0). Clean.
5. Order sequencing: `dhan_orders.py`, `executor.py`, `exit.py`, `crypto/executor.py` unchanged. Clean.
- Extra: no tenant id is accepted from any route, query, body or header (judgment prohibition satisfied); pause flag and limits are not in `TOGGLEABLE_FLAGS` or `.env`.

**test-isolation-reviewer**
1. Reaching `index_ai.notify`: new tests call `learning.init_db/record_trade`, `trade_lots`, `config.update_env_values`, `tenant.*` and a status route; none reach `notify.*`. Worker and server-import subprocesses strip every `TELEGRAM_*` variable. No test re-sets Telegram variables.
2. Broker orders: none reachable; no Dhan or Delta client is imported by any new test.
3. Real files: subprocess tenants write only inside `tmp_path` homes; `tenant.json`/`pause.json` are patched into `tmp_path` for every in-process test by the autouse fixture; PYTEST_CURRENT_TEST is set so the real `.env` is never read. The two tests that import `index_ai.server` (password rule) follow the existing `test_dashboard_password.py` precedent and write nothing.
4. conftest: both `monkeypatch.delenv("TELEGRAM_...")` lines remain (count 2) and still run for every test; only two `setattr` lines were added.
- Findings: none outstanding.

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 3 - Blocking] Dedent bug in two worker snippets**
- **Found during:** Task 2 (route snippet) and Task 3 (probe snippet)
- **Issue:** prefixing an already-indented snippet with an unindented import line made `textwrap.dedent` do nothing, giving an IndentationError in the child process.
- **Fix:** moved the `import` lines inside the indented snippet text.
- **Files modified:** `tests/test_tenant_isolation.py`, `tests/_tenant_worker.py`
- **Committed in:** `77ad43b`, `9bca0a8`

**2. [Rule 3 - Blocking] Edit hook stripped imports added before their use**
- **Found during:** Task 2
- **Issue:** the ruff PostToolUse hook removed `SHARED_READ_ONLY` and `tenant_router` imports as "unused" because the Edit that added them landed before the Edit that used them. Transient; final state is correct.
- **Fix:** re-added both imports after the usages existed.
- **Files modified:** `index_ai/server.py`

**3. Cosmetic: formatter hook reflowed one pre-existing statement in `tests/conftest.py`** (the `spread_calib.SAMPLES_PATH` patch, same behaviour, now wrapped across lines). Left as the hook wrote it.

### Process notes

- Tasks 2 and 3 were committed as one commit each (tests and implementation together); the failing state was observed (3 failed, 13 passed before the route/server edits) but not committed separately. Task 1 has separate RED (`c4d8d46`) and GREEN (`71f293d`) commits.
- Ran the full suite once more at the end (not required by the plan) because `config.py`, `learning.py` and `conftest.py` changed: 999 passed, 0 failed.

---

**Total deviations:** 2 auto-fixed (Rule 3), 1 cosmetic
**Impact on plan:** none on behaviour or scope.

## Issues Encountered

None. The money-path files list in the plan's verification is unchanged since the plan commit.

## Known Stubs

None.

## Threat Flags

None beyond the plan's threat model (T-05-01..T-05-08c all covered by the tests above).

## User Setup Required

None - no external service configuration required. (Starting a subscriber's instance later needs `TENANT_HOME` set as a real environment variable and a 12+ character `DASHBOARD_PASSWORD` in that subscriber's own `.env`; `scripts/tenant_admin.py` in plan 05-05 will create both.)

## Next Phase Readiness

- 05-02 and 05-03 can switch the remaining per-subscriber path constants onto `TENANT_DIR` and add their rows to the MOVED table in `tests/test_tenant_paths.py` (or their own test files) using the harness.
- Richard's live setup is unaffected: with `TENANT_HOME` unset every path is the same as before.

## Self-Check: PASSED

- Files exist: `index_ai/tenant.py`, `index_ai/tenant_api.py`, `tests/_tenant_worker.py`, `tests/test_tenant.py`, `tests/test_tenant_isolation.py`, `tests/test_tenant_paths.py`.
- Commits exist: `c4d8d46`, `71f293d`, `77ad43b`, `9bca0a8`.
- Acceptance and plan-level verification re-run: 67 passed across the seven named test files; locks 14; ruff clean; money-path diff exit 0.

---
*Phase: 05-tenant-isolation-foundation*
*Completed: 2026-10-17*
