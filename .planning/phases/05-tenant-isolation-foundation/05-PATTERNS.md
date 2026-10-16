# Phase 5: Tenant Isolation Foundation - Pattern Map

**Mapped:** 2026-10-17
**Files analyzed:** ~45 (24 path-constant edits, 8 call sites, 5 new backend/test files, 6 lane/endpoint gates, 4 dashboard files)
**Analogs found:** all targets have an analog; 2 are partial (subprocess worker, tenant.json CLI)
**Tracked-source gate:** every analog below was checked with `git ls-files` (or sits in the tracked tree). No gitignored mirror paths are named.

## File Classification

| New/Modified File | Role | Data Flow | Closest Analog | Match |
|---|---|---|---|---|
| `index_ai/config.py` (TENANT_DIR, ENV_PATH, DB_PATH) | config | file-I/O | itself, lines 12-16 | exact |
| `crypto/config.py` (CRYPTO_MEMORY, CRYPTO_SHARED, margin clamp) | config | file-I/O | itself, lines 16-19, 220 | exact |
| `index_ai/tenant.py` (new) | service/utility | file-I/O, request-response | `index_ai/atomic_io.py` plus `index_ai/trade_lots.py` | role-match |
| `index_ai/tenant_api.py` (new) | route | request-response | `crypto/api.py:36` router; `server.py:1017-1046` | exact |
| `index_ai/server.py` (mount router, 2 crypto marks, lots validation) | route | request-response | `server.py:551-553`; `server.py:1022-1046` | exact |
| `scripts/tenant_admin.py` (new) | utility/CLI | file-I/O | `scripts/fresh_start.py` (script shape); `atomic_io.atomic_write_json` | role-match |
| `index_ai/trade_lots.py` (read clamp, effective_lots) | service | CRUD | itself | exact |
| `crypto/api.py:544` (margin ceiling + isfinite) | route | request-response | itself | exact |
| per-subscriber path constants (~24 modules) | config | file-I/O | `index_ai/single_instance.py:20-22` (typical `from config import MEMORY_DIR` then `X = MEMORY_DIR / ...`) | exact |
| pause gates (scanner, futures/paper, commodities/lanes, crypto/lanes, btc_straddle, btc_strangle) | service | event-driven | `scanner.py:888-895` `allow_entries` block | exact |
| `tests/_tenant_worker.py` (new) | test helper | batch | `index_ai/single_instance.py:57-75` self-check subprocess | partial |
| `tests/test_tenant_paths.py` (new) | test | file-I/O | `tests/conftest.py:50-72` (constants patched) | role-match |
| `tests/test_tenant_isolation.py` (new) | test | multi-process | `tests/test_risk_manager.py:7-57` (fixture `day`, kill-switch assertions) | partial |
| `tests/test_tenant_size.py`, `test_tenant_pause.py`, `test_tenant_notice.py` (new) | test | request-response | `tests/test_admin_auth.py:4-9` TestClient; `tests/test_risk_manager.py` | exact |
| `dashboard/src/hooks/useTenant.ts` (new) | hook | polling | `dashboard/src/hooks/useRiskManager.ts` | exact |
| `dashboard/src/components/TenantNotice.tsx` (new) | component | render | `App.tsx:229-233` kill-switch banner | exact |
| `dashboard/src/App.tsx` | component | render | itself | exact |
| `dashboard/src/components/ExecutionPanel.tsx` (Pause switch, effective-lots line) | component | mutation | itself `:88-96`, `:126-163` | exact |

## Pattern Assignments

### `index_ai/config.py` (config, file-I/O)

**Analog:** itself. Current block, lines 12-16:
```python
ROOT = Path(__file__).resolve().parents[1]
ENV_PATH = ROOT / ".env"
MEMORY_DIR = ROOT / "memory"
DB_PATH = MEMORY_DIR / "trade_memory.sqlite"
DASHBOARD_DIR = ROOT / "dashboard" / "dist"
```
Replace 13-15 with the RESEARCH proposal (real env var read once; `os` already imported at line 3):
```python
_tenant_home = os.environ.get("TENANT_HOME", "").strip()
MEMORY_DIR = ROOT / "memory"                      # SHARED market data
TENANT_DIR = Path(_tenant_home).resolve() if _tenant_home else MEMORY_DIR
ENV_PATH = (TENANT_DIR / ".env") if _tenant_home else ROOT / ".env"   # default must NOT be memory/.env
DB_PATH = TENANT_DIR / "trade_memory.sqlite"
```
**Do not touch:** `freeze_env` (64-73), `_load_env` (99-115, skips under `PYTEST_CURRENT_TEST`/frozen), `update_env_values`, `set_trading_mode`, `arm_live_trading`, `_build_risk_settings`, `TOGGLEABLE_FLAGS`.

**Import-time capture traps:** `_env_mtime_ns` and `_load_env` read the module-global `ENV_PATH` at call time (safe, patched by conftest). Anything doing `from index_ai.config import ENV_PATH/DB_PATH/MEMORY_DIR` copies the value at import (strategy_params.py:11, learning.py:11, 38 files total). That is fine for a process-level setting; tests keep patching the module constants as conftest does.

---

### `index_ai/tenant.py` (new; service, file-I/O)

**Analogs:** `index_ai/atomic_io.py:13-36` for the pause write; `trade_lots.py:60-74` for absolute upsert style; `single_instance.py:20-22` for the import-then-constant shape.

**Imports/constants (copy shape):**
```python
from index_ai.atomic_io import atomic_write_json
from index_ai.config import TENANT_DIR
PAUSE_PATH = TENANT_DIR / "pause.json"      # module constant so tests monkeypatch it, like STATE_PATH
LIMITS_PATH = TENANT_DIR / "tenant.json"
```
**Atomic absolute write (no lock needed):** `atomic_write_json(PAUSE_PATH, {"paused": bool(v), "changed_at": ...})`. It does mkdir of the parent, tmp file + `os.replace`, 6 retries on Windows `PermissionError`, then in-place fallback (atomic_io.py:20-36). Use `now_ist_iso` from `index_ai.market_clock` as RESEARCH states.
**Read errors:** return not-paused / `{}` on `(OSError, ValueError)` (RESEARCH A5).
**exposure_notice():** one `risk_manager.account_day()` call plus `trade_lots.get_lots_per_trade()`; keys are in RESEARCH. `account_day()` returns `state` NORMAL/TIGHTENED/STOPPED, `limit_rupees`, `lost_rupees`, `used_pct`, `message` (shape confirmed by `dashboard/src/hooks/useRiskManager.ts:5-14`). Wrap in try/except and fall back to "normal" (analog test: `test_read_failure_never_changes_size`, test_risk_manager.py:60).
**Locks:** zero new `threading.Lock` (tripwire stays 14).
**Trap:** `tenant.py` imports `TENANT_DIR` at import; unit tests patch `tenant.PAUSE_PATH`/`LIMITS_PATH`, never `TENANT_DIR`.

---

### `index_ai/tenant_api.py` (new; route, request-response)

**Analog (router shape):** `crypto/api.py:14-36`:
```python
from fastapi import APIRouter, Body, Depends, HTTPException
router = APIRouter(prefix="/api/crypto", tags=["crypto"])
@router.get("/status", include_in_schema=False)
```
Use `APIRouter(prefix="/api/tenant", tags=["tenant"])`, `include_in_schema=False` on each route.

**Analog (async + to_thread + absolute body):** `server.py:1022-1046`:
```python
@app.post("/api/settings/lots", include_in_schema=False)
async def update_lots_settings(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    ...
    def _apply() -> dict[str, Any]:
        ...
    return await asyncio.to_thread(_apply)
```
Pause handler: `payload: dict = Body(...)`, require `isinstance(payload.get("paused"), bool)` else `HTTPException(400, "...")`, then `await asyncio.to_thread(tenant.set_paused, v)`. Absolute, idempotent, never a toggle. `GET /status` likewise runs `exposure_notice()` in `to_thread` (it does SQLite reads). Set-size endpoint with ceiling: reuse the lots validation described under `server.py` below, wrapped to_thread.

**Auth:** do not add to `_AUTH_OPEN_PATHS`; the global `_basic_auth` middleware (`server.py:518`) covers it. Do not use `require_admin_secret` (RESEARCH decision).

---

### `index_ai/server.py` (mount + 2 call-site edits + lots validation)

**Mount analog:** lines 551-553:
```python
from crypto.api import router as crypto_router
...
app.include_router(crypto_router)
```
Add `from index_ai.tenant_api import router as tenant_router` and `app.include_router(tenant_router)` beside it.

**Lots validation (modify `update_lots_settings`, 1029-1039):** currently `int(raw)` on junk raises ValueError and returns 500, and the only 400 is the "Provide lots" check at 1030-1031. Copy that 400 style:
```python
raise HTTPException(status_code=400, detail="Provide lots (integer) or delta (+1 / -1).")
```
Add: `try: n = int(raw) except (TypeError, ValueError): raise HTTPException(400, "...")`; then if `n > limits().get("max_lots", MAX)` return plain 400 "Your account is set up for up to N lots". Keep `asyncio.to_thread(_apply)` and the `reconcile_all_trade_lots(open_only=True)` call.
**Call sites at ~288-293 and ~340-347:** `CRYPTO_MEMORY / "crypto_maint_day.txt"` and `"crypto_day_summary.txt"` stay correct automatically once `CRYPTO_MEMORY = TENANT_DIR`; verify, edit only if they use `MEMORY_DIR`. Log paths at ~2198 (optional).
**Trap:** `server.py` imports `config` first and calls `single_instance.acquire_or_exit` (skipped under `PYTEST_CURRENT_TEST`). Workers must never import `index_ai.server`.

---

### `index_ai/trade_lots.py` (read clamp, effective_lots)

**Analog:** itself.
- Read clamp: wrap `get_lots_per_trade()` (lines 53-57) result in `min(value, ceiling)` via `tenant.limits().get("max_lots")`. Circular import caution: `trade_lots` imports `learning`; `tenant` imports only `config`/`atomic_io`, so import `tenant` at top is safe.
- Absolute set stays `set_lots_per_trade` (60-74): single `INSERT ... ON CONFLICT(key) DO UPDATE` upsert, atomic, no lock. Only the delta path uses `_LOTS_LOCK` (80-87). Copy neither lock nor upsert; add nothing.
- `effective_lots`: additive keys in `lots_settings_summary()` (110-127): `"effective_lots": india_lots(lots)`, `"tightened": effective != lots`, and per-index `"effective_order_quantity"`. Do not change meaning of `per_index[...]["order_quantity"]`. `india_lots` is imported lazily inside `order_quantity` (line 94, `from index_ai.risk_manager import india_lots`); copy the lazy import to avoid a cycle.

---

### `crypto/config.py` and `crypto/api.py` (margin)

**crypto/config.py:** line 16 `from index_ai.config import MEMORY_DIR, _load_env`, line 19 `CRYPTO_MEMORY = MEMORY_DIR`. Change to import `TENANT_DIR` and set `CRYPTO_MEMORY = TENANT_DIR`, add `CRYPTO_SHARED = MEMORY_DIR`. Repoint shared users: `crypto/candle_cache.py:30`, `crypto/charges.py:30,34`, `crypto/delta/products.py:22` to `CRYPTO_SHARED`.
Margin read clamp at line 220: `margin_per_position_usd=max(1.0, _f("CRYPTO_MARGIN_PER_POSITION_USD", 50.0))` becomes `min(that, ceiling)` when `max_margin_usd` exists. `crypto_settings()` reads fresh each call, so the clamp covers `crypto/lanes.py:1061`.
**crypto/api.py:544-545:**
```python
if margin_per_position_usd is not None:
    values["CRYPTO_MARGIN_PER_POSITION_USD"] = str(max(1.0, float(margin_per_position_usd)))
```
Add `math.isfinite` and ceiling check raising `HTTPException(400, "...")` (same style as the `HTTPException(400, f"{name} must be 24h HH:MM.")` at 582). Handler is a plain `def` (threadpool), so no `to_thread`. Write path remains `update_env_values(values)` then `os.environ[k] = v` (590-592).

---

### Per-subscriber path constants (~24 modules; config, file-I/O)

**Analog:** `index_ai/single_instance.py:20,22,39`:
```python
from index_ai.config import MEMORY_DIR
_LOCK_PATH = MEMORY_DIR / ".server.lock"
MEMORY_DIR.mkdir(parents=True, exist_ok=True)
```
Edit rule: change the import to `TENANT_DIR` and the RHS only; keep constant names (existing tests do `monkeypatch.setattr(lanes, "STATE_PATH", ...)`, e.g. tests/test_commodities.py:74-75). Change every adjacent `MEMORY_DIR.mkdir` to `TENANT_DIR.mkdir` (list in RESEARCH step 4; `learning.py:33` is the critical one, else "unable to open database file" on a fresh home).
List: `brain/commentary.py:24`, `brain/model.py:28`, `ml_outcomes.py:16`, `daily_ops.py:29-30`, `data_epoch.py:16`, `day_review.py:22`, `dhan_auth.py:20`, `hf_learning.py:19`, `sell_shadow.py:23`, `single_instance.py:22`, `strategies/futures/paper.py:44-45` (keep `_ATR_PATH` :46 shared), `token_scheduler.py:13`, `commodities/lanes.py:38-39`; function-local: `notify.py:59-61`, `brain/store.py:86`.
**Keep shared:** the S-list in RESEARCH (market_log, candles, spreads, vix, oi, universes).
**Import-time capture traps per module:**
- `strategy_params.py:11` `from index_ai.config import ENV_PATH` (conftest patches it at conftest.py:53; not a path to edit).
- `learning.py:11` captures `DB_PATH` and `MEMORY_DIR`; conftest patches `index_ai.learning.DB_PATH` (line 57) and resets `learning._schema_initialized = False` (71, 74). Tenant fixture must do the same when switching homes.
- `dhan_auth.py:597`, `notify.py:557` look up `ENV_PATH` function-locally (follow config at call time).
- `notify.py:59-61` and `brain/store.py:86` build paths inside functions, so they must be edited as call sites, not constants.
- `single_instance.py` skips under `PYTEST_CURRENT_TEST` (line 37); a subprocess worker inherits that and so skips too (Pitfall 5).

---

### Pause gates (six entry points; event-driven)

**Analog (India):** `scanner.py:888-895`:
```python
if not allow_entries:
    _log("skip_entry_window", instrument=instrument_key, action=action, reason=market_status().get("message"))
    return
```
Add immediately after: `if tenant.paused(): _log("skip_paused", instrument=instrument_key, action=action, reason="paused by you"); return`. Add `"skip_paused"` to `_DECISION_EVENTS` (`scanner.py:163-175`, frozenset of event names) so it is recorded. Not in `check_execution_gates` (shared with manual `/api/execute`).
**Others (all strictly after exit handling, Pitfall 9):** `strategies/futures/paper.py` before the `# look for an entry` comment (~:343-344); `commodities/lanes.py` after exits at ~:343; `crypto/lanes.py:454` `entries_open = in_crypto_session(...) and not tenant.paused()`; `btc_straddle.py` before the window check (~:248); `btc_strangle.py` `if not s.btc_strangle_enabled or tenant.paused(): pass` (~:196). Line numbers for the last three are approximate; re-grep before editing.
**Test pattern:** each lane test holds an open position, pauses, asserts no new entry and that close/trail still run.

---

### `tests/_tenant_worker.py` (new; subprocess helper)

**Analog:** `single_instance.py:57-75` (spawns `sys.executable` child, asserts on returncode/stderr, no framework). Worker takes `sys.argv[1]` scenario, imports only `index_ai.config`, `learning`, `trade_lots`, `risk_manager`, `risk`, `crypto.journal`, `crypto.executor`, prints one JSON line. Never import `index_ai.server`.
**Traps:** child inherits `PYTEST_CURRENT_TEST` so `_load_env` is a no-op; pass settings (`LOTS_PER_TRADE`, `CRYPTO_MAX_DAILY_LOSS_USD`) as explicit env vars. Child must call `learning.init_db()` itself (fresh home). Run with `cwd=<repo root>` so `import index_ai` resolves.

### `tests/test_tenant_isolation.py` / `test_tenant_paths.py` (new)

**Analog for harness:** RESEARCH code example (Popen x2 with `env={**os.environ, "TENANT_HOME": ...}`). **Analog for assertions:** `tests/test_risk_manager.py:48-57` (STOPPED trips `kill_switch_state` and `crypto.executor.kill_switch`, reason contains "India + crypto"). **Concurrency:** N `threading.Thread`s inside each worker calling `set_lots_per_trade(rand)` and `update_env_values({...})`; assert final value is one of that tenant's own submissions.
**Path test:** subprocess sets `TENANT_HOME=<tmp>`, imports the moved modules, asserts each per-subscriber constant `.is_relative_to(tmp)` and each shared constant is not; static grep guard against `MEMORY_DIR /` / `CRYPTO_MEMORY /` with a frozen allow-list.

### In-process tests (size/pause/notice)

**TestClient analog:** `tests/test_admin_auth.py:4-9`:
```python
from fastapi.testclient import TestClient
from index_ai.server import app
client = TestClient(app)
```
**Fixture analog:** `tests/test_risk_manager.py:7-20` (`day` fixture: `init_db()`, `set_lots_per_trade(3)`, monkeypatch `index_ai.learning.today_live_realized_pnl` and `risk_manager._crypto_live_usd_today`). Tests auto-redirect `ENV_PATH`, `DB_PATH`, market log and spread samples via `tests/conftest.py:50-72`; add `tenant.PAUSE_PATH`/`LIMITS_PATH` patches to a shared fixture (conftest edit, or a helper module), since conftest does not know them.

---

### `scripts/tenant_admin.py` (new; CLI, file-I/O)

**Analog:** `scripts/fresh_start.py` / `scripts/fetch_commodity_universe.py` (run as `python -m scripts.x`, argparse main). Write `tenant.json` via `atomic_write_json`. `init` requires `--max-lots` and `--max-margin-usd` (argparse `required=True`), seeds `.env` with `ENABLE_MARKET_LOG=false` and `ENABLE_SPREAD_SAMPLING=false`. Sub-commands `init`, `limits`, `show`. I did not open these two scripts in detail; planner should skim `scripts/fresh_start.py` for argparse/main conventions.

---

### Dashboard

**`hooks/useTenant.ts`** - copy `hooks/useRiskManager.ts` entirely:
```ts
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { api } from '../lib/api'
import { usePollMs } from './usePageVisible'
export function useXxx(enabled: boolean) {
  const poll = usePollMs(60_000, enabled)
  return useQuery({ queryKey: ['risk-manager'], queryFn: () => api<RiskManager>('/api/risk-manager'),
    refetchInterval: poll, enabled, placeholderData: keepPreviousData })
}
```
Use key `['tenant']`, `/api/tenant/status`, 20_000 poll (App.tsx:125 uses `usePollMs(20_000)`).

**`TenantNotice.tsx` + `App.tsx`** - banner shape at `App.tsx:229-233`:
```tsx
{ks?.active ? (
  <p className="mb-4 rounded-md border border-[var(--armed)]/40 bg-[var(--armed)]/10 px-3 py-2 text-sm text-[var(--armed)]">
    Kill switch active: ...
```
Render `<TenantNotice />` directly under it (before the `dashboard.isError` block at 234). Colours: tightened `var(--warn)`, stopped `var(--down)`, paused `var(--acc)`. Plain wording only (no "TIGHTENED"/"kill switch").

**ExecutionPanel.tsx Pause switch** - mutation analog `:88-96` (`useMutation` + `api('/api/settings/lots', { method: 'POST', body: JSON.stringify({ lots }) })` + `onError: (e: Error) => toast.error(e.message)`); send absolute `{ paused: !paused }`. Sliding switch markup at `:131-163` (`role="switch"`, `aria-checked`, `disabled={busy}`, `cn(...)`). Invalidate with `qc.invalidateQueries({ queryKey: ['tenant'] })` as in `FeaturesPanel.tsx:39` (`useQueryClient`, `toast` from `sonner`, `Button` from `./ui/Button`). Effective-lots line goes under the Lots stepper near `:211-217`. `bumpLots` (`:115-119`) already sends the absolute target client-side clamped to 1..10; also clamp to the server-supplied ceiling and surface the 400 toast.
**Panel/query style:** `DataHealthPanel.tsx` (`fx.panel` from `../lib/theme`, `usePollMs`, `keepPreviousData`) and `CryptoLivePairs.tsx` (query with `keepPreviousData`); `AutoTraderPanel.tsx:75-107` shows `useMutation` `onSuccess` invalidating two keys. Rebuild with `npm --prefix dashboard run build`, then `npx tsc --noEmit -p tsconfig.app.json`.

---

## Shared Patterns

### Atomic JSON write
**Source:** `index_ai/atomic_io.py:13-36`. Apply to: `pause.json`, `tenant.json`, `tenant_admin`.

### Absolute-value write under existing lock
**Source:** `trade_lots.py:60-74` (SQLite upsert) and `config.update_env_values` (holds `_ENV_WRITE_LOCK`). Apply to: lots and margin updates. No new locks.

### Blocking I/O off the loop
**Source:** `server.py:1033-1046` `asyncio.to_thread(_apply)` (async handlers); `crypto/api.py` plain `def` (threadpool). Apply to: all `tenant_api.py` handlers.

### 400 with plain message (not 500, not silent clamp)
**Source:** `server.py:1030-1031` and `crypto/api.py:582`. Apply to: ceiling and junk-value rejects.

### Test isolation of settings
**Source:** `tests/conftest.py:50-72`; keep patching module constants, never convert them to functions.

## No Analog Found

| File | Role | Reason |
|---|---|---|
| Two-process concurrent tenant harness | test | No existing multi-process test beyond the `single_instance.py` self-check; use the RESEARCH snippet |
| `exposure_notice()` plain-language builder | service | Closest text source is `account_day()["message"]` in `risk_manager.py` (not re-read this session); extend its wording rather than invent |

## Metadata

**Analog search scope:** `index_ai/`, `crypto/`, `tests/`, `scripts/`, `dashboard/src/{App.tsx,hooks,components}`, using RESEARCH.md line references.
**Files read this session:** atomic_io.py, trade_lots.py, tests/conftest.py, config.py (1-125), single_instance.py, test_risk_manager.py (1-60), hooks/useRiskManager.ts, FeaturesPanel.tsx, plus targeted ranges of server.py, crypto/api.py, App.tsx, ExecutionPanel.tsx, scanner.py, crypto/config.py.
**Not re-verified (taken from RESEARCH):** futures/commodities/crypto-lanes/straddle/strangle line numbers, risk_manager.py internals, the S-list constants.
**Pattern extraction date:** 2026-10-17
