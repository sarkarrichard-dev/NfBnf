---
phase: "05"
slug: "tenant-isolation-foundation"
status: draft
nyquist_compliant: false
wave_0_complete: false
created: "2026-10-17"
---

# Phase 05 - Validation Strategy

> Derived from 05-RESEARCH.md "Validation Architecture"; plans' verify steps must use these commands.

## Validation Architecture (from research)

> `workflow.nyquist_validation` is `true` in `.planning/config.json`.

### Test Framework
| Property | Value |
|----------|-------|
| Framework | pytest 9.0.3 (Python 3.14.2); dashboard has no JS test runner (build + tsc + eslint only) |
| Config file | none beyond `tests/conftest.py` (autouse `_test_env`; redirects `ENV_PATH`, `DB_PATH`, `learning.DB_PATH`, `market_log.DB_PATH`, `spread_calib.SAMPLES_PATH`; clears Telegram vars) |
| Quick run command | `python -m pytest tests/test_trade_lots.py tests/test_risk_manager.py tests/test_tenant_*.py -q` |
| Full suite command | `python -m pytest -q` |

### Baselines measured this session (2026-10-17, Saturday)
- **Full suite:** `1 failed, 978 passed, 2 warnings in 252.36s (0:04:12)`; the single failure is the known weekend-only `tests/test_commodities.py::test_lane_plumbing_open_then_close`. (The order-dependent flake `tests/test_trade_brain.py::test_crypto_track_record_rule_reads_the_crypto_journal` did not fail this run.) CLAUDE.md's "660 tests, ~7-8 min" is stale. [VERIFIED: `python -m pytest -q -p no:cacheprovider`]
- **Lock tripwire:** `grep -rn "threading.Lock()\|threading.RLock()" index_ai crypto --include=*.py | wc -l` -> **14** [VERIFIED]. The Phase 3/4 plans recorded 13; the extra one is `sell_shadow.py:24 _LOCK` (commit c5b2b63, added after those counts). **Phase 5 target: 14, unchanged** (this plan adds zero locks).
- **Ruff `index_ai/`:** `python -m ruff check index_ai/ --output-format concise` -> `All checks passed!` (**0 errors**; the "7" in Phase 3/4 summaries and "~8" in CLAUDE.md are stale) [VERIFIED].
- **Dashboard:** `npx tsc --noEmit -p tsconfig.app.json` exit 0; `npx eslint .` -> `15 problems (13 errors, 2 warnings)` pre-existing baseline (compare, do not chase) [VERIFIED].

### Phase Requirements -> Test Map
| Req ID | Behavior | Test Type | Automated Command | File Exists? |
|--------|----------|-----------|-------------------|-------------|
| ISOL-01 | With `TENANT_HOME` unset, every path/`ENV_PATH` equals today's value (Richard unchanged) | subprocess | `pytest tests/test_tenant_paths.py::test_default_home_is_unchanged -x` | Wave 0 |
| ISOL-01 | With `TENANT_HOME` set, every per-subscriber constant is inside it and every shared constant is not | subprocess | `pytest tests/test_tenant_paths.py::test_tenant_constants_inside_home -x` | Wave 0 |
| ISOL-01 | No new `MEMORY_DIR /` / `CRYPTO_MEMORY /` use outside the frozen shared allow-list | static grep | `pytest tests/test_tenant_paths.py::test_no_unclassified_shared_paths -x` | Wave 0 |
| ISOL-01 | Two tenants side by side: tenant 2 loses past its budget -> STOPPED + India and crypto kill switch trip + its `.env` disarmed; tenant 3 stays NORMAL, kill switches clear, `.env` untouched, no foreign journal rows | 2 subprocesses | `pytest tests/test_tenant_isolation.py::test_kill_switch_trip_never_crosses -x` | Wave 0 |
| ISOL-02 | Absolute lots set under concurrent threads in two tenants -> each ends on its own value, DB intact | 2 subprocesses + threads | `pytest tests/test_tenant_isolation.py::test_concurrent_size_updates -x` | Wave 0 |
| ISOL-02 | Over-ceiling lots/margin -> 400 with plain message; at/below ceiling -> saved; non-numeric -> 400 (not 500); `inf`/`nan` margin -> 400 | in-process TestClient | `pytest tests/test_tenant_size.py -x` | Wave 0 |
| ISOL-02 | Ceiling clamps on read (`get_lots_per_trade`, `crypto_settings().margin_per_position_usd`) even if the stored value is higher; no `tenant.json` = no clamp | unit | `pytest tests/test_tenant_size.py::test_read_side_clamp -x` | Wave 0 |
| ISOL-03 | Paused: India `_scan_index`, futures `tick`, commodities `tick`, crypto `_scan`, straddle, strangle open **no** new position; each still **closes/trails** an already-open position | unit per lane | `pytest tests/test_tenant_pause.py -x` | Wave 0 |
| ISOL-03 | Pause persists across a re-import (file) and survives `set_paused(False)`; pausing tenant 2 leaves tenant 3 unpaused | 2 subprocesses | `pytest tests/test_tenant_isolation.py::test_pause_is_per_tenant -x` | Wave 0 |
| ISOL-03 | `POST /api/tenant/pause` is absolute (repeat = same), non-blocking, behind the dashboard password | TestClient | `pytest tests/test_tenant_pause.py::test_pause_endpoint -x` | Wave 0 |
| ISOL-04 | `exposure_notice()` returns normal/tightened/stopped with plain sentences, configured vs effective lots, and never raises on a read failure | unit | `pytest tests/test_tenant_notice.py -x` | Wave 0 |
| ISOL-04 | `lots_settings_summary()` exposes `effective_lots` and keeps existing keys unchanged | unit | `pytest tests/test_trade_lots.py -x` (extend) | extend existing |
| All | Existing behaviour intact | full suite | `python -m pytest -q` | exists |

### Sampling Rate
- **Per task commit:** the quick run command above (+ `ruff check index_ai/` once per plan).
- **Per wave merge:** `python -m pytest -q` (~4 min) + lock grep (must print 14) + ruff (must stay 0) .
- **Phase gate:** full suite green (except the known weekend commodities test), `npm --prefix dashboard run build`, `npx tsc --noEmit -p tsconfig.app.json`, `npx eslint .` no worse than 15 problems, plus the manual checks below.

### Wave 0 Gaps
- [ ] `tests/test_tenant_paths.py` - default-unchanged, inside-home, shared allow-list guard (ISOL-01)
- [ ] `tests/_tenant_worker.py` - scenario runner for subprocess tests (not collected by pytest; leading underscore)
- [ ] `tests/test_tenant_isolation.py` - two-tenant side-by-side proof (ISOL-01/02/03)
- [ ] `tests/test_tenant_size.py` - ceiling + validation + concurrency (ISOL-02)
- [ ] `tests/test_tenant_pause.py` - six lane gates + endpoint (ISOL-03)
- [ ] `tests/test_tenant_notice.py` - exposure notice (ISOL-04)
- [ ] A shared fixture that patches the tenant path constants for in-process tests (one helper listing the ~24 constants, reused by the guard test). Must reset `learning._schema_initialized = False` when switching homes (conftest does at `conftest.py:90,93`).
- Framework install: none.

### Manual-only checks (human, end of phase - `human_verify_mode: end-of-phase`)
1. Start the real app twice (Richard's default on :8000, a scratch tenant on :8001 with `TENANT_HOME` set and `ENABLE_MARKET_LOG=false`): confirm both dashboards load, the scratch one shows its own empty journal and its own lots.
2. Click **Pause my trading** on the scratch tenant: banner appears on every tab, Richard's dashboard shows nothing. Resume works.
3. Look at a TIGHTENED state (set up by pretending journal losses in the scratch tenant's DB): banner wording is plain, Execution panel shows effective lots.
4. Visual pass by the `ui-consistency-reviewer` (tokens, radii, mono/tabular numbers) - rebuild `dist/` first.


## Validation Sign-Off

- [ ] All tasks have automated verify or Wave 0 dependencies
- [ ] Feedback latency < 480s

**Approval:** pending
