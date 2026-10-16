# Phase 5: Tenant Isolation Foundation - Research

**Researched:** 2026-10-17 (Saturday, market closed)
**Domain:** Per-subscriber state separation in a single-user FastAPI + React trading app (path redirection, derived risk state, absolute-value settings under a lock, pause gate, plain risk notice)
**Confidence:** HIGH (every file/line below was opened with Read this session; the few judgement calls are in the Assumptions Log)

<user_constraints>
## User Constraints (from CONTEXT.md)

### Locked Decisions
- **D-01 (shape of "isolated"):** One subscriber = one *isolated instance of the same app* with its own **tenant home folder** (its own risk state, kill switch, size settings, pause flag, trade journal DB, settings file). This matches the architecture already agreed (isolated worker per paying customer, shared control plane, one Elastic IP) and avoids retrofitting in-process multi-tenancy into a codebase full of module-level globals. A single setting (working name `TENANT_HOME`, default = today's `memory/` so nothing changes for Richard) decides where every per-subscriber file lives. Market data that is the same for everyone (market_log ticks/chain, candle cache, spread samples, holiday calendar) stays shared and read-only per instance. Running each instance in its own container comes later (needs the AWS setup).
- **D-02 (identity for now):** A simple subscriber/tenant id; Richard is the default tenant. Tests use pretend tenants 2 and 3. Real login plugs in later.
- **D-03 (pause):** "Pause my trading" stops NEW automated entries for that subscriber only. Trades already open keep their stops/trails/exits running (pausing never leaves a position unprotected); a separate manual Close remains. Pause state is persisted in the tenant home so it survives a restart.
- **D-04 (size ceiling):** The operator (Richard) sets a maximum position size per subscriber (lots for India, $ margin for crypto); the subscriber picks any absolute size up to it. Updates are absolute values under the existing read-modify-write lock discipline (never a delta).
- **D-05 (risk gate visibility, ISOL-04):** When the risk manager TIGHTENS a subscriber's exposure (e.g. India drops to 1 lot) the subscriber sees a plain notice on their own dashboard saying what changed and why; a full STOP is shown as stopped. Nothing is tightened silently.
- **D-06 (proof):** Success is shown by a test: two tenants with different homes are run side by side; one tenant's kill-switch trip, size change or pause never appears in the other's state; concurrent size updates from both stay correct.

### Claude's Discretion
- Exact name/mechanism of the tenant-home setting and how modules resolve their file paths (one small paths helper vs. per-module constants) - research should inventory every per-subscriber file first and split them from shared market data.
- Where the pause / size / tightened-notice controls sit on the dashboard (follow the existing Execution / risk panels and house style).

### Deferred Ideas (OUT OF SCOPE)
- Real sign-up/login and per-subscriber dashboards (admin vs subscriber view) - later phases.
- Per-subscriber broker credentials and the vault (Phase 6); per-subscriber live arming (Phase 7).
- Packaging each instance as a container and the shared control plane (AWS work).
- SEBI registration/disclosure questions (Phase 10) - flag again when distribution work starts.
</user_constraints>

<phase_requirements>
## Phase Requirements

| ID | Description | Research Support |
|----|-------------|------------------|
| ISOL-01 | Each subscriber's trading runs in its own isolated worker with its own risk state and kill switch | Risk state and both kill switches are **derived on every call** from the trade journal DB and the crypto journal (no stored trip flag) - so redirecting `DB_PATH`, the crypto journal and `ENV_PATH` to a tenant home isolates them (sections "Inventory", "ISOL-01") |
| ISOL-02 | Subscriber sets own sizing (lots / $ margin) as an absolute value under the repo's lock discipline | Lots = one SQLite upsert (`set_lots_per_trade`), margin = `.env` write under `_ENV_WRITE_LOCK`; add an operator ceiling in `tenant.json` enforced on write (400) and on read (clamp) (section "ISOL-02") |
| ISOL-03 | Visible "pause my trading" control stopping only that subscriber's NEW automated orders | One `pause.json` flag in the tenant home, checked at six entry points placed strictly after each lane's exit handling (section "ISOL-03") |
| ISOL-04 | When a risk gate TIGHTENS exposure, the subscriber sees it plainly | Today TIGHTENED is only visible on the Strategy P&L tab, and the Execution panel keeps showing the *configured* lots (silent). Add an `exposure` block to a new `GET /api/tenant/status` and one banner in `App.tsx` (section "ISOL-04") |
</phase_requirements>

## Project Constraints (from CLAUDE.md)

- Windows / PowerShell: never hand the user `KEY=value` bash syntax. `.env` is permission-blocked for Claude; settings change through the running app. Requiring a customer to hand-edit `.env` is not an acceptable setup path for any feature - pause and size must be dashboard controls.
- Server restart is needed to pick up an `.env` change; dashboard `dist/` must be rebuilt (`npm --prefix dashboard run build`) after any `dashboard/src` change.
- Never block the event loop in an `async def` handler - use `asyncio.to_thread`. Read-modify-write on a shared file or the lots setting needs a lock, and the client sends an absolute value, not a delta.
- Money path (extra care, no weakening): `executor.py`, `dhan_orders.py`, `exit.py`, live arming in `config.py` (`arm_live_trading` / `set_trading_mode`), `charges.py`, `market_context/spread_calib.py`, `risk_manager.py`, `trailing.py`, `strategies/credit_spread.py` (`SELL_TRAIL_POINTS`), `scanner.py` tick-driven stops (`on_index_tick`).
- Two independent locks arm real orders: `TRADING_MODE=LIVE` and `ALLOW_LIVE_TRADING=true`, plus the exact phrase `ARM LIVE ORDERS`. Switching to Paper always disarms.
- Tests must not send real Telegram messages (`tests/conftest.py` autouse clears the two vars) and must not touch the real `.env` / `memory/`.
- Checks before commit: `python -m pytest -q`, `ruff check index_ai/`, dashboard `build` + `tsc --noEmit`.
- Raise multi-tenancy (architecture constraint) and SEBI (distribution is regulated) whenever distribution work comes up - see Open Questions O3.
- User memory: Richard is not technical - every on-screen word is plain everyday language (no "TIGHTENED", "kill switch", "ceiling" jargon in the subscriber UI); risk gates should *tighten, not stop* where the danger is anticipatory (memory `risk-gates-tighten-not-stop`); every automated position keeps a manual Close (memory `manual-override-controls`).

## Summary

The codebase is far easier to isolate than the September concern note (`CONCERNS.md`) suggests, for one reason: **almost every per-subscriber path hangs off one constant**, `config.MEMORY_DIR` (and `crypto.config.CRYPTO_MEMORY = MEMORY_DIR`). There are 38 files that mention `MEMORY_DIR`/`CRYPTO_MEMORY` and exactly one `Path(__file__)` (`config.py:12`). Of the 39 module-level path constants built from them, roughly 24 are per-subscriber (journals, state, models, locks) and the rest are shared market data. Risk state and both kill switches are not stored anywhere - they are recomputed from the journals each call - so once the journals live in a tenant home, a kill-switch trip structurally cannot cross tenants.

Because D-01 chooses "one instance per subscriber", the mechanism is process-level and tiny: one real environment variable `TENANT_HOME` read once in `config.py` at import time, giving a `TENANT_DIR` (default = `MEMORY_DIR`, so Richard is byte-for-byte unchanged) that ~24 path constants and ~8 call sites switch to, while `MEMORY_DIR` keeps meaning "shared market data". Nothing in-process becomes multi-tenant; `os.environ`, `scanner._state`, `lru_cache`s and the single Dhan token stay as they are, because they live in a process that serves exactly one tenant. The proof test therefore runs two real Python subprocesses side by side (D-06), which is also exactly how production will run them.

ISOL-02 to ISOL-04 are small additions on top: an operator-set `tenant.json` ceiling (outside `.env`, so no API can raise it) enforced on write and on read; a `pause.json` flag gated at six entry points that all sit *after* the lane's exit handling; and a plain exposure notice built from the existing `risk_manager.account_day()` plus configured-vs-effective lots. No new package, no new `threading.Lock` (tripwire stays at its current count of 14), and no edit to any arming, order, stop, trail or strategy-parameter code.

**Primary recommendation:** add `TENANT_DIR`/`ENV_PATH`/`DB_PATH` derivation to `config.py` (default unchanged), one new `index_ai/tenant.py` (pause, ceilings, exposure notice) with one new `index_ai/tenant_api.py` router, switch the ~24 per-subscriber path constants one line each, prove isolation with a two-subprocess test, and add one plain banner + one Pause button to the existing dashboard.

## Architectural Responsibility Map

| Capability | Primary Tier | Secondary Tier | Rationale |
|------------|-------------|----------------|-----------|
| Which folder holds a subscriber's files | Process / config (env var read at import) | Operator provisioning script | One process = one tenant; a request parameter must never choose a tenant (no cross-tenant API surface to attack) |
| Risk state + kill switch | API / Backend (derived from journals) | Database / Storage (tenant journal DB + crypto journal) | Already stateless-derived; storage location is the only thing that changes |
| Position size (lots / $ margin) | API / Backend (validate + clamp) | Database / Storage (lots in `learned_settings`; margin in tenant `.env`) | Ceiling must be enforced server-side on write and on read |
| Operator size ceiling | Database / Storage (`tenant.json` in tenant home, operator-written) | API / Backend (read-only enforcement) | Must live outside `.env` because several endpoints write `.env` |
| Pause flag | Database / Storage (`pause.json`, atomic replace) | API / Backend (gate in each lane) | Survives restart (D-03); gate sits in the lane, not in the UI |
| "Your exposure was tightened" notice | API / Backend (builds plain sentence) | Browser (renders banner) | Sentence comes from the same numbers the risk manager uses; UI renders only |
| Pause / size controls | Browser (existing Execution panels) | API / Backend | Reuse existing panels and mutation pattern |
| Shared market data (ticks, chain, candles, spreads, holidays) | Database / Storage (shared `memory/`) | CDN / Static - not applicable | Same for everyone, read-only for tenant instances |

## Standard Stack

### Core (all already in the repo - nothing to install)
| Library | Version | Purpose | Why Standard |
|---------|---------|---------|--------------|
| Python | 3.14.2 [VERIFIED: `python --version`] | Runtime | Project runtime |
| FastAPI `APIRouter` | per `pyproject.toml` `fastapi>=0.115` [CITED: Phase 4 research, verified there] | New `tenant_api.py` router, same shape as `crypto/api.py` (`router = APIRouter(prefix="/api/crypto", tags=["crypto"])`, crypto/api.py:36) | House pattern |
| sqlite3 (stdlib) | stdlib | Lots already persisted in `learned_settings` via `learning.connect()` | No change |
| `index_ai/atomic_io.atomic_write_json` | in repo (atomic_io.py:15-38) | Atomic `pause.json` write incl. Windows `PermissionError` retry | Already the repo's atomic JSON writer; do not hand-roll |
| pytest | 9.0.3 [VERIFIED: `python -m pytest --version`] | Tests | Existing suite |
| React 19 + @tanstack/react-query + Tailwind 4 | existing [CITED: 04-RESEARCH.md, verified in Phase 4] | Dashboard banner + button | House stack |

### Supporting
| Library | Version | Purpose | When to Use |
|---------|---------|---------|-------------|
| `subprocess` (stdlib) | stdlib | The two-tenant proof test (two real processes with different `TENANT_HOME`) | D-06 headline test |
| `threading.Thread` (stdlib) | stdlib | Concurrent-update test inside each worker | ISOL-02 concurrency proof |

### Alternatives Considered
| Instead of | Could Use | Tradeoff |
|------------|-----------|----------|
| Env-var `TENANT_HOME` read once at import | `tenant_id` threaded through every function (CONCERNS.md "Fix approach") | Hundreds of call sites, in-process globals (`os.environ`, caches) still shared - rejected by D-01 |
| Keep path *constants* (edit RHS only) | Convert to `tenant_path("x")` functions | Functions would be more flexible but break the ~50 existing `monkeypatch.setattr(module, "STATE_PATH", ...)` test patches and enlarge the diff; constants are enough for a process-level setting |
| `tenant.json` file for ceilings | Ceiling in `.env` | `.env` is written by several endpoints (`/api/crypto/config`, `/api/settings/features`) and by the subscriber's own flows; a ceiling there is not operator-only |

**Installation:** none. **Package Legitimacy Audit:** no external packages are added by this phase, so the audit table is intentionally empty (no `package-legitimacy` run needed).

## Inventory: every piece of subscriber-specific state, as of 2026-10-17

Classes: **T** = per-subscriber (moves to `TENANT_DIR`), **S** = shared market data (stays in `MEMORY_DIR`, read-only for tenant instances), **C** = global code/constants. "Redirect" = how hard to move with the single setting.

### Per-subscriber (T)

| State | Path / mechanism (evidence) | Redirect |
|-------|-----------------------------|----------|
| Settings file `.env` (mode, arming flags, `CRYPTO_*` knobs incl. margin, `LOTS_PER_TRADE`, strategy toggles, Telegram) | `config.py:13` `ENV_PATH = ROOT / ".env"`; read at `config.py:114` `load_dotenv(ENV_PATH, override=True)`; written `config.py:384-386`. Also import-time copy `strategy_params.py:11` `from index_ai.config import ENV_PATH` (used `:136`); function-local lookups `dhan_auth.py:597`, `notify.py:557` | One constant. **Default must stay `ROOT/.env`, not `memory/.env`** |
| Trade journal + learned settings (lots, learned tuning) | `config.py:15` `DB_PATH = MEMORY_DIR / "trade_memory.sqlite"`; `learning.py:11` `from index_ai.config import DB_PATH, MEMORY_DIR`; used at call time `learning.py:38,67` (`sqlite3.connect(DB_PATH...)`) | One constant (+ the `MEMORY_DIR.mkdir` at `learning.py:33` - see Pitfall 3) |
| Risk state / India kill switch | **Not stored.** `risk.py:30-67` `kill_switch_state` calls `today_live_realized_pnl()` / `today_live_consecutive_loss_streak()` (journal DB) | Free once DB moves |
| One live-loss budget (NORMAL/TIGHTENED/STOPPED) | **Not stored.** `risk_manager.py:49-75` `account_day()` = India journal P&L + crypto journal P&L, recomputed per call | Free once both journals move |
| Crypto kill switch | **Not stored.** `crypto/executor.py:45-67` `kill_switch()` reads `journal.recent(500)` live rows; only side effect is `live_gate` -> `disarm_crypto_live()` (`crypto/live.py`) which writes `ENV_PATH` | Free once crypto journal + `ENV_PATH` move |
| India lots | `trade_lots.py:18` `SETTINGS_KEY = "trade_lots"` row in `learned_settings` (journal DB); env fallback `LOTS_PER_TRADE` (`:28`) | Free once DB moves |
| Crypto $ margin per position | `.env` key `CRYPTO_MARGIN_PER_POSITION_USD`, read in `crypto/config.py:220` `margin_per_position_usd=max(1.0, _f("CRYPTO_MARGIN_PER_POSITION_USD", 50.0))` via `crypto_settings()` (fresh read every call) | Free once `ENV_PATH` moves |
| Crypto journal + state + blocked log | `crypto/journal.py:17,18,24` (`STATE_PATH`, `JOURNAL_PATH`, `BLOCKED_PATH` off `CRYPTO_MEMORY`) | 3 constants via `CRYPTO_MEMORY` |
| Crypto day review / maint+summary marks | `crypto/day_review.py:28`; `server.py:288-293,340-347` (`CRYPTO_MEMORY / "crypto_maint_day.txt"`, `"crypto_day_summary.txt"`) | 1 constant + 2 call sites |
| Crypto ML model + tuned params | `crypto/ml/model.py:24` `MODEL_DIR`; `crypto/ml/optimize.py:33` `_PARAMS_PATH` | 2 constants (trained from the tenant's own journal) |
| Index ML models | `brain/model.py:28` `MODEL_DIR`; `ml_outcomes.py:16` `MODEL_DIR`; training reads journals through `brain/store.py:86` `MEMORY_DIR / fname` (**reader must move with the writers**) | 2 constants + 1 call site |
| Futures paper state + journal | `strategies/futures/paper.py:44,45` (`STATE_PATH`, `JOURNAL_PATH`) | 2 constants (keep `_ATR_PATH` `:46` shared) |
| Commodities state + journal | `commodities/lanes.py:38,39` | 2 constants (keep `instruments.py:25` universe shared) |
| Sell shadow, daily ops, day review, data epoch, HF outcomes | `sell_shadow.py:23`, `daily_ops.py:29-30`, `day_review.py:22`, `data_epoch.py:16`, `hf_learning.py:19` | 1 constant each (HF sentiment cache is arguably shared - low value either way, see A4) |
| Dhan login state | `dhan_auth.py:20` `_OAUTH_STATE_PATH`, `token_scheduler.py:13` `_STATE_PATH` | 2 constants; belongs with the tenant's `.env` token (Phase 6 vaults it later) |
| Telegram de-dup stamps | `notify.py:59-61` function-local `MEMORY_DIR / ".notify_seen.json"` | 1 call site |
| Single-instance lock | `single_instance.py:22` `_LOCK_PATH = MEMORY_DIR / ".server.lock"` | **Must move**, or a second tenant on the same checkout exits at boot (Pitfall 6) |
| Server log | `server.py:2198-2199`, `ops_status.py:21,214` | 3 call sites (or leave; one log per process is fine) |
| AI commentary cache | `brain/commentary.py:24` | 1 constant (A4) |
| S3 backup source | `cloud_backup.py:35,81-90,145` (backs up `MEMORY_DIR` incl. both SQLite files) | Leave for the AWS phase; default-off `ENABLE_S3_BACKUP` |
| Scanner module globals | `scanner.py` `_state = ScannerState()`, `_health`, `_task`, `_trail_tasks`, `_scan_ok_at`, `_errors_today` (module level) | **No change** - safe because one process = one tenant |
| `execution_safety` locks | `execution_safety.py:25-26` `_INSTRUMENT_LOCKS`, `_GLOBAL_EXECUTE_LOCK` | **No change** - in-process only |
| Process env | `config._load_env` loads `.env` into `os.environ` (`config.py:114`) | **No change** - one process = one `.env`; this is *why* in-process multi-tenancy is out |

### Shared market data (S) - stays in `MEMORY_DIR`

`market_log.sqlite` (`market_log.py:48`), `candles/` (`candle_cache.py:21`), `crypto_candles/` (`crypto/candle_cache.py:30`), `spread_samples.jsonl` + `spread_skips.json` (`spread_calib.py:27-28`), `crypto_spread_samples.jsonl` + `crypto_funding_samples.jsonl` (`crypto/charges.py:30,34`), `crypto_products.json` (`crypto/delta/products.py:22`), `market_context.json` (`context.py:27`), `oi_snapshots.json` (`oi_flow.py:32`), `participant_oi.json` (`participant_oi.py:30`), `vix.json` (`vix.py:30`), `stock_atr.json` (`futures/paper.py:46`), `stock_universe.json` (`stock_universe.py:42`), `commodity_universe.json` (`commodities/instruments.py:25`). The holiday calendar is code (`market_holidays.py`), class **C**.

### Global code (C)
`charges.py` `lru_cache`/`_measured_cache` (charges.py:61,294) are caches of *shared* spread/rate data - fine. `HARDCODED_RISK` (`risk_policy.py:24`) is a code constant. None need tenant awareness.

### Counts (this session)
- Files mentioning `MEMORY_DIR` or `CRYPTO_MEMORY` in `index_ai crypto commodities`: **38** [VERIFIED: `grep -rlE "MEMORY_DIR|CRYPTO_MEMORY" ... | wc -l` -> 38]
- Module-level constants of the form `NAME = MEMORY_DIR|CRYPTO_MEMORY / ...`: **39** [VERIFIED: grep -> 39]; per-subscriber ~24 of them, ~8 more are function-local call sites (`notify`, `brain/store`, `ops_status`, `server.py` x4)
- `Path(__file__)`: **1** (`config.py:12` `ROOT = Path(__file__).resolve().parents[1]`) [VERIFIED]
- Any existing `TENANT` symbol in code: none [VERIFIED: grep]

## Recommended mechanism (the simplest safe one)

### Verbatim facts this rests on
```python
# index_ai/config.py:12-16 (read this session)
ROOT = Path(__file__).resolve().parents[1]
ENV_PATH = ROOT / ".env"
MEMORY_DIR = ROOT / "memory"
DB_PATH = MEMORY_DIR / "trade_memory.sqlite"
DASHBOARD_DIR = ROOT / "dashboard" / "dist"
# crypto/config.py:19
CRYPTO_MEMORY = MEMORY_DIR
```

### Proposal

1. **`config.py` (the module everyone already imports first)** - add, replacing lines 13-15:
   ```python
   # Per-subscriber home. TENANT_HOME is a REAL process env var (set by the launcher / container),
   # never read from .env (chicken-and-egg: .env lives inside it). Unset = today's behaviour exactly.
   _tenant_home = os.environ.get("TENANT_HOME", "").strip()
   MEMORY_DIR = ROOT / "memory"                      # SHARED market data (unchanged meaning)
   TENANT_DIR = Path(_tenant_home).resolve() if _tenant_home else MEMORY_DIR
   ENV_PATH = (TENANT_DIR / ".env") if _tenant_home else ROOT / ".env"
   DB_PATH = TENANT_DIR / "trade_memory.sqlite"
   ```
   Default (unset): `TENANT_DIR == MEMORY_DIR`, `ENV_PATH == ROOT/.env`, `DB_PATH` unchanged -> Richard sees no difference. The `os` import already exists (`config.py:3`).
2. **`crypto/config.py:19`** - split the one constant: `CRYPTO_MEMORY = TENANT_DIR` (journals/state/models/params, per-subscriber) and add `CRYPTO_SHARED = MEMORY_DIR` for the three shared users (`crypto/candle_cache.py:30`, `crypto/charges.py:30,34`, `crypto/delta/products.py:22`).
3. **Switch the per-subscriber constants** (RHS only, one line each, constant names unchanged so existing tests keep patching them): `brain/commentary.py:24`, `brain/model.py:28`, `ml_outcomes.py:16`, `daily_ops.py:29-30`, `data_epoch.py:16`, `day_review.py:22`, `dhan_auth.py:20`, `hf_learning.py:19`, `sell_shadow.py:23`, `single_instance.py:22`, `futures/paper.py:44-45`, `token_scheduler.py:13`, `commodities/lanes.py:38-39`; function-local sites `notify.py:59-61`, `brain/store.py:86`, `server.py:288-293,340-347`, and (optional) log paths `server.py:2198-2199`, `ops_status.py:21,214`. `crypto/journal.py`, `crypto/day_review.py`, `crypto/ml/model.py`, `crypto/ml/optimize.py` follow automatically through `CRYPTO_MEMORY`.
4. **Each `MEMORY_DIR.mkdir(...)` that sits next to a moved file must become `TENANT_DIR.mkdir(...)`** (or `<the_path>.parent.mkdir`). List: `learning.py:33`, `daily_ops.py:44`, `data_epoch.py:41`, `day_review.py:317`, `dhan_auth.py:101`, `token_scheduler.py:36`, `futures/paper.py:161,199,204`, `single_instance.py:39`, `commodities/lanes.py:70`, `crypto/journal.py:39,67`, `crypto/day_review.py:359`, `crypto/ml/optimize.py:216`.
5. **New `index_ai/tenant.py`** (small, imports `config` only): `tenant_id()`, `paused()` / `set_paused(bool)` (file `TENANT_DIR/pause.json`, written with `atomic_write_json`), `limits()` (reads `TENANT_DIR/tenant.json`, mtime-cached, missing file = no ceiling beyond today's global 10 lots), `exposure_notice()`.
6. **New `index_ai/tenant_api.py`** `APIRouter(prefix="/api/tenant")` with `GET /status`, `POST /pause`; mounted once in `server.py` next to the crypto router (`server.py` ~line 551 `app.include_router(crypto_router)`). Later plans then edit `tenant_api.py`, not `server.py`.
7. **Operator script** `scripts/tenant_admin.py` (`init`, `limits`, `show`): creates a home folder and writes `tenant.json`. `init` should *require* explicit `--max-lots` and `--max-margin-usd` (no silent default - that decision is Richard's at provisioning time).

### What stays shared and how it stays read-only (D-01)
A tenant instance's own `.env` must set `ENABLE_MARKET_LOG=false` and `ENABLE_SPREAD_SAMPLING=false`. Verified: `ENABLE_MARKET_LOG=false` makes all three recorders no-ops (`market_log.py:52-53` `enabled()`, `record_tick_batch` returns 0 at `:299`, `record_decision` returns at `:206`), so the tenant's per-decision rows (which are subscriber-specific: `traded`, `reason`) never land in the shared DB, while tick-driven stops (`ENABLE_TICK_FEED`) keep working because only the *recording* is gated. The planner/strategy-lab reads of chain/spread data stay read-only. The `tenant_admin init` seed `.env` should write these two flags.

### Process-level assumptions to document (not change)
- **One process = one tenant = one Dhan token = one scanner.** `.env` is loaded into the process-global `os.environ` with `override=True` (`config.py:114`), so two tenants in one process would overwrite each other's `TRADING_MODE`/`ALLOW_LIVE_TRADING`. This is why D-01's instance-per-subscriber is the safe shape and why no request parameter may ever select a tenant.
- `TENANT_HOME` is read **once at `import index_ai.config`**; changing it needs a process restart. Every `from index_ai.config import MEMORY_DIR/DB_PATH/ENV_PATH` in the 38 files captures the value at import - this is fine for a process-level setting and is the reason the proof test uses subprocesses.
- A second instance on the same checkout needs its own port (`python -m uvicorn index_ai.server:app --port 8001`) and its own `.server.lock` (step 3 covers the latter).

## Per-requirement findings

### ISOL-01 - own risk state and kill switch

**How it works today (all read this session):**
- `risk_manager.py:28` `TIGHTEN_AT = 0.5`. `account_day()` (`:49-75`) computes: `india = float(today_live_realized_pnl())`; `crypto_usd = _crypto_live_usd_today()` (reads `crypto.executor._today_live_rows`); `limit = abs(float(effective_risk_limits()["max_daily_loss_rupees"]))`; and
  `state = "STOPPED" if used >= 1 else "TIGHTENED" if used >= TIGHTEN_AT else "NORMAL"`.
  The budget is `DAILY_LOSS_RUPEES_PER_LOT * lots` (`risk_policy.py:38-39`, `₹9,000 x lots`), so the **ceiling on lots is also the ceiling on the daily loss budget**.
- `risk.py:30-67` `kill_switch_state(risk)` ORs three things: India loss budget, loss streak, and `account_stopped()`; `active` is only true in LIVE (`live_only = risk.trading_mode == "LIVE"`).
- `crypto/executor.py:45-67` `kill_switch()` first asks `account_stopped()`, then its own `$` limit (`s.max_daily_loss_usd`) and loss streak (`s.max_consec_losses`) from `journal.recent(500)`. `live_gate` (`:70-89`) on a trip calls `disarm_crypto_live()` and a Telegram `notify.alert(...)`.
- The only persistent side effect of a trip is the `.env` write inside `disarm_crypto_live` (`crypto/live.py`, `update_env_values({"CRYPTO_ALLOW_LIVE": "false"})`) -> goes to `ENV_PATH`.
- Existing test shows both switches trip together: `tests/test_risk_manager.py::test_stopped_day_trips_both_kill_switches` (monkeypatches `today_live_realized_pnl` and `_crypto_live_usd_today`).

**What must change:** nothing in `risk.py`, `risk_manager.py` or `crypto/executor.py`. They become per-tenant purely because `DB_PATH` (journal), `crypto.journal.JOURNAL_PATH` and `ENV_PATH` move. The work is (a) the path switch, (b) a proof test, (c) a leak guard.

**Proof test (D-06), concrete shape:**
- `tests/_tenant_worker.py` (a tiny script, not a test) taking a scenario name; imports only `index_ai.config`, `index_ai.learning`, `index_ai.trade_lots`, `index_ai.risk_manager`, `index_ai.risk`, `crypto.journal`, `crypto.executor` (never `index_ai.server` - startup cost and side effects), prints JSON.
- The pytest test starts two `subprocess.Popen` workers concurrently with `env={**os.environ, "TENANT_HOME": str(tmp_path/"t2"), ...}` and `cwd=<repo root>`: tenant 2 journals a live loss past the budget (and a crypto live loss), tenant 3 does nothing. Assert tenant 2 reports `STOPPED` + both kill switches tripped; tenant 3 reports `NORMAL`, `kill_switch()` not tripped, its `.env` still has `CRYPTO_ALLOW_LIVE` untouched, and `list(tmp_path/"t3")` contains no tenant-2 journal rows.
- Trap: pytest sets `PYTEST_CURRENT_TEST` in `os.environ` and children inherit it. `config._load_env` returns immediately when it is set (`config.py:109`), and `single_instance.acquire_or_exit` also skips (`single_instance.py:35`). That is good for hermeticity (the real `.env` is never read) but means the worker must receive its settings as explicit env vars (e.g. `CRYPTO_MAX_DAILY_LOSS_USD`, `LOTS_PER_TRADE`) and cannot rely on the tenant's `.env` being loaded.

**Leak guard (cheap, permanent):** a test that greps `index_ai crypto commodities` for `MEMORY_DIR /` and `CRYPTO_MEMORY /` and compares against a frozen allow-list of the shared file names above. A new per-subscriber file added later with `MEMORY_DIR` fails the test until it is classified. Plus a subprocess test that sets `TENANT_HOME=<tmp>`, imports the ~24 moved modules and asserts each path constant is inside the tmp home while each shared constant is not.

### ISOL-04 - TIGHTENED surfacing (belongs here because it reads the same risk state)

**Where TIGHTENED is decided today:** only `risk_manager.account_day()` (`:59`) and consumed by `india_lots()` (`:78-83`): `return 1 if account_day()["state"] != "NORMAL" else configured` (a read failure returns `configured`, never changing size). `trade_lots.order_quantity` (`trade_lots.py:90-96`) multiplies by it; `execution_safety.validate_quantities` (`:181`) calls the same `order_quantity`, so stamp and pre-order check agree (tested by `test_tightened_day_sizes_new_india_orders_to_one_lot`).

**Where it is surfaced today:** `GET /api/risk-manager` (`server.py:1541-1549`) -> `dashboard/src/hooks/useRiskManager.ts` -> `RiskManagerPanel` in `StrategyPerformancePage.tsx:416-461` (a bar with `day.state.toLowerCase()` and `day.message`). That is the *Strategy P&L tab*, an operator view. **Nothing on the main dashboard or the Execution panel.**

**The silent part (a real finding):** `lots_settings_summary()` (`trade_lots.py:110-127`) builds `order_quantity` from `get_lots_per_trade()` (the *configured* lots), and `ExecutionPanel.tsx:211-217` prints `NIFTY {v} qty`. On a TIGHTENED day the subscriber still sees "2 lots / NIFTY 150 qty" while orders go out at 1 lot. Fix by adding `effective_lots` (and `tightened: bool`) to `lots_settings_summary()` (additive keys; `per_index[...]["order_quantity"]` must not change meaning for existing consumers - add new keys, e.g. `effective_order_quantity`).

**What the notice needs from the backend:** a pure function `tenant.exposure_notice()` (or `risk_manager.exposure_notice()`; prefer `tenant.py` to keep `risk_manager.py` untouched on the money path) built from one `account_day()` call plus `get_lots_per_trade()`:
```
{"level": "normal"|"tightened"|"stopped",
 "headline": "...", "detail": "...",
 "configured_lots": 3, "effective_lots": 1,
 "lost_rupees": 14000, "limit_rupees": 27000, "used_pct": 51.9}
```
Plain wording (no jargon; the existing `account_day()["message"]` strings are already close - `"Lost ₹{lost:,.0f} of ₹{limit:,.0f} today — new India trades are 1 lot."`): tightened -> "Your new India trades are 1 lot today instead of {n}, because you have lost ₹X - more than half of today's ₹Y safety limit. This resets tomorrow."; stopped -> "Trading is stopped for today: you have lost ₹X of your ₹Y safety limit. Your open trades keep their stops. New trades start again tomorrow." If `configured_lots == 1`, say the safety limit is half used and size is already the smallest. `account_day()` is already called on every `/api/status` poll through `kill_switch_state` (`risk.py:35`), so computing it again is no new cost class, but prefer the new endpoint's own poll (see below) over editing `_status_payload`.

**Natural home on the dashboard:** `App.tsx:229-233` already renders a banner area above the page content for "Kill switch active: ..." (`ks?.active`), and that banner only shows in LIVE. Add one `TenantNotice` component directly under it (same `rounded-md border ... px-3 py-2 text-sm` shape), driven by a `useTenant()` hook polling `GET /api/tenant/status` (20 s, same `usePollMs` pattern as `status`, App.tsx:125). Tokens: tightened `var(--warn)`, stopped `var(--down)`, paused neutral/`var(--acc)`. A one-line "Today: 1 lot (tightened)" under the Lots stepper in `ExecutionPanel.tsx:211` is the secondary place.

**Crypto and ISOL-04:** the risk manager tightens *India lots only*; crypto margin is never reduced (`crypto/lanes.py:1061` uses `s.margin_per_position_usd` unchanged). Crypto only has a STOP (account budget or its own $ limit). Do not add new tightening behaviour in this phase - only make the existing one visible. The `HIGH_VOL` tighter sell stop (`brain/regime.py`, memory `risk-gates-tighten-not-stop`) is a strategy-level tightening, not a risk-manager gate; showing it is optional/out of scope.

### ISOL-02 - own position size, absolute value, under lock

**Lots today (verbatim):**
```python
# index_ai/trade_lots.py:18-20, 80, 83-87
SETTINGS_KEY = "trade_lots"
MIN_LOTS_PER_TRADE = 1
MAX_LOTS_PER_TRADE = 10
_LOTS_LOCK = threading.Lock()
def adjust_lots_per_trade(delta: int) -> dict[str, Any]:
    with _LOTS_LOCK:
        return set_lots_per_trade(get_lots_per_trade() + int(delta))
```
`set_lots_per_trade(lots)` (`:60-74`) is a single `INSERT ... ON CONFLICT(key) DO UPDATE` into `learned_settings` - an absolute, atomic upsert; only the *delta* path needs `_LOTS_LOCK`. `_clamp_lots` (`:23-24`) silently clamps to 1..10.

**Endpoints today:**
- `GET/POST /api/settings/lots` (`server.py:1017-1046`). `POST` body `{"lots": n}` or `{"delta": ±1}`; `async def`, work done via `asyncio.to_thread(_apply)`; also runs `reconcile_all_trade_lots(open_only=True)` and returns `policy_summary()`. Validation: only "provide lots or delta" -> 400 (`:1030-1031`). `int(raw)` of a non-number raises `ValueError` -> unhandled **500** (not 400), and out-of-range values are silently clamped by `_clamp_lots` (the response carries the true `lots_per_trade`). **No `require_admin_secret`, no confirm.**
- The dashboard sends absolute (`ExecutionPanel.tsx:88-96`: `body: JSON.stringify({ lots })`, `bumpLots` computes the target client-side and clamps 1..10 at `:116`).

**Crypto margin today:**
- `POST /api/crypto/config` (`crypto/api.py:508-593`), plain `def` (FastAPI runs it in the thread pool, so non-blocking), body field `margin_per_position_usd: float | None`. Validation (`:544-545`): `values["CRYPTO_MARGIN_PER_POSITION_USD"] = str(max(1.0, float(margin_per_position_usd)))` - lower bound only, **no upper bound, no NaN/inf check** (`max(1.0, float('inf'))` writes `inf`). Written with `update_env_values(values)` then `os.environ[k] = v` (`:590-592`) - the `os.environ` write is *outside* `_ENV_WRITE_LOCK`, so two concurrent POSTs can leave the file and `os.environ` disagreeing until the next mtime-triggered `_load_env` (benign but note it). Also unprotected by admin secret ("Non-financial-in-paper knobs - plain write", `:530`).
- `update_env_values` (`config.py:350-352`) holds `_ENV_WRITE_LOCK` for the whole read-merge-atomic-replace, preserving every other key (`config.py:343-347` comment explains the double-click bug it fixed). Absolute-value semantics are already correct.
- UI: `CryptoExecutionPanel.tsx:106-122` (`adjustMargin` mutation, `commitMargin` rounds, requires `n >= 1`).
- `TOGGLEABLE_FLAGS` (`config.py:230-246`) excludes anything that moves money, and `tests/test_live_arming.py:78` asserts a forbidden flag cannot be set. **Do not put pause or sizes in `TOGGLEABLE_FLAGS`.**

**Ceiling design (D-04):**
- File `TENANT_DIR/tenant.json`: `{"tenant_id": "alice", "max_lots": 2, "max_margin_usd": 50}`. Written only by `scripts/tenant_admin.py` (offline, operator). No API raises it in this phase.
- Enforce **on write** with a plain 400: `POST /api/settings/lots` and `POST /api/crypto/config` return "Your account is set up for up to N lots" / "...up to $N per position" when the requested absolute value exceeds the ceiling (never silent). Also fix `int()` -> 400 and add `math.isfinite` for margin.
- Enforce **on read** (defence in depth, handles an operator lowering the ceiling later and any other writer of `.env`): `get_lots_per_trade()` returns `min(stored, ceiling)`; `crypto_settings()` clamps `margin_per_position_usd` to `max_margin_usd`. These two functions are the single read sources (`order_quantity` -> `get_lots_per_trade`; `crypto/lanes.py:1061` -> `s.margin_per_position_usd`), so a clamp there covers every order path. When no `tenant.json` exists the clamp is a no-op -> Richard unchanged.
- Locks: **zero new `threading.Lock`**. Lots absolute = SQLite upsert (atomic); lots delta keeps `_LOTS_LOCK`; margin keeps `_ENV_WRITE_LOCK`; `tenant.json` is read-only at runtime. The repo tripwire count is currently **14**, not 13 (see Validation) - a new lock needs written justification, and none is needed.
- Concurrency proof (success criterion 2): in each of two tenant subprocesses run N threads calling `set_lots_per_trade(random 1..max)` and `update_env_values({"CRYPTO_MARGIN_PER_POSITION_USD": ...})` simultaneously; afterwards assert the stored value equals *one of that tenant's own* submitted values (never the other tenant's), no `.env` key is lost, and the journal DB is not corrupt.

**Protection decision (item 6):** sizing endpoints should **not** be put behind `require_admin_secret`. In the isolated-instance model the dashboard user *is* the subscriber and must be able to set their own size; the operator's `ADMIN_API_SECRET` is held by the operator. The money guard is the operator ceiling (outside every API) plus the global dashboard password middleware (`server.py:518` `_basic_auth`, applies to every route except `/api/health`, `_AUTH_OPEN_PATHS = frozenset({"/api/health"})`). `require_admin_secret` stays on arming/mode/credentials exactly as today (`server.py:1049-1053,1091-1094,1455-1458`; `crypto/api.py:596-600,625-630,651-657`).

### ISOL-03 - pause

**Where new automated entries are decided (each verified):**

| Lane | Entry decision point | Exits/trails run where | Pause placement |
|------|---------------------|------------------------|-----------------|
| India options (buy + sell lanes) | `scanner._scan_index` (`scanner.py:806`): exits applied first at `:856` (`_apply_strategy_exits_for_index`), then `if not allow_entries:` at `:888-895` logs `skip_entry_window`; entries then loop `:909+` and call `execute_plan` at `:990` | `_fast_trail_loop` (`:1248`) and `_check_trails` stage run independently; tick stops via `on_index_tick` | Right after the `allow_entries` block (`:895`): `if tenant.paused(): _log("skip_paused", ...); return`. Add `"skip_paused"` to `_DECISION_EVENTS` (`:162-175`) so it is recorded. **Not** in `check_execution_gates`: that is also called by the manual `/api/execute` (`server.py:1922,1957`) and pause is "automated only" |
| Futures paper (index + stocks) | `futures/paper.py` `tick` (`:295`): position management `:322-341`, then `# look for an entry` `:343` | managed above the entry block | Insert before `:344`: `if tenant.paused(): out["reason"]="paused by you"; return out` |
| Commodities paper | `commodities/lanes.py` `tick` (`:296`): manage `:330-342`, then `# entry` `:344` | managed above | Insert after `:343` (before `entries_open` check): same pattern |
| Crypto perps (all `_SIMPLE` strategies) | `crypto/lanes.py` `_scan`: `entries_open = in_crypto_session(...)` at `:454`; when false and flat the strategy is not even stepped (`:517-528`); an entry while holding is suppressed at `:637-646`; `_apply_entry` (`:1019`) places | exits stepped regardless | `entries_open = in_crypto_session(...) and not tenant.paused()` (one line, `:454`) gives both behaviours for free; change the `"outside crypto session"` reason text to say "paused" when paused |
| BTC straddle | `btc_straddle.py` `_scan`: manage position first `:~215-245`, then window check `:~248` (`in_ny_window(...)`) | managed above | Add a paused `wait` event before the window check |
| BTC strangle | `btc_strangle.py` `_scan`: `if not s.btc_strangle_enabled: pass` (`:~196`) already means "switched off = no NEW entries, open strangles keep their stops" | managed above | Make it `if not s.btc_strangle_enabled or tenant.paused(): pass` |

Not gated: `strategy_lab` (paper research, "places no orders"), `sell_shadow` (shadows existing trades), market data recorders, all exits/trails/squares-off, manual Close/Close-all endpoints (D-03 and memory `manual-override-controls`).

**Existing pause-like controls - and how they differ (so the new one is not confused with them):**
- **Scanner stop** (`POST /api/auto/stop` -> `stop_scanner`, `scanner.py:1381-1399`): sets `_state.running=False`, cancels `_task` **and every `_trail_tasks` entry** (the fast-trail and index-scan loops). That stops candle-based trailing for open positions - it is not a safe "pause".
- **Kill switch active** (`scanner.py:1106-1111`): the combined `_run_loop` `continue`s the whole cycle (including its `trails` stage); `_index_scan_loop` and `_fast_trail_loop` keep exits alive. It is automatic, LIVE-only, and not user-controllable.
- **Index paused** (`instruments.index_paused`, `instruments.py:139`): per-index config.
- **Crypto "all strategy toggles off"** (`crypto/lanes.py:116-120` docstring: "turning every strategy toggle off is the pause switch"): `scan_crypto_paper` returns `[]` when nothing is enabled (`:408-409`), i.e. it also skips managing open crypto positions' exits. Not equivalent to D-03.
- Strangle `btc_strangle_enabled=false`: the one lane that already does D-03 semantics.

**Flag + endpoint:** `TENANT_DIR/pause.json` = `{"paused": true, "changed_at": "<IST iso>"}`, overwritten (not read-modify-written) with `atomic_write_json` - an absolute set, so no lock. `tenant.paused()` reads it each call (tiny file; or mtime-cache); a read error must mean **not paused** (fail-open for exits is irrelevant here since exits are never gated; failing *closed* would block a subscriber from trading after a corrupt file - choose fail-open and log). `POST /api/tenant/pause` body `{"paused": true|false}` (absolute, idempotent, never a toggle), `async def` + `asyncio.to_thread`. Log every change.

**Dashboard:** a clearly labelled "Pause my trading" / "Resume" switch in `ExecutionPanel.tsx` next to the Paper/Live toggle (same sliding-toggle style, `ExecutionPanel.tsx:131-163`, and a one-line explanation "Stops new automated trades. Your open trades keep their stops. You can still close them yourself."), plus the paused state in the global `TenantNotice` banner so it is visible on every tab. Crypto: the same flag covers crypto; add one line to `CryptoExecutionPanel.tsx` (it already shows the kill-switch strip) - optional.

## Don't Hand-Roll

| Problem | Don't Build | Use Instead | Why |
|---------|-------------|-------------|-----|
| Atomic small-file write on Windows | `tmp.write_text` + `os.replace` yourself | `index_ai.atomic_io.atomic_write_json` (atomic_io.py:15-38) | Already handles WinError 5 (AV/sync agent holding the file) with retries and in-place fallback |
| Safe `.env` read-merge-write | New file writer for settings | `config.update_env_values` under `_ENV_WRITE_LOCK` (config.py:347-387) | Preserves every other key, atomic, bumps the reload generation |
| Per-tenant risk state | A stored "tripped" flag or per-tenant risk object | Existing derived `account_day()` / `kill_switch_state` / `kill_switch()` over the tenant journals | No stored state to desync; isolation falls out of storage location |
| Tenant routing / `tenant_id` parameters | A header/param that selects a tenant inside one process | Process-level `TENANT_HOME` | Any request-selectable tenant is a cross-tenant attack surface and conflicts with process-global `os.environ` |
| Second kill-switch / second lot lock | New locks | Existing `_LOTS_LOCK`, `_ENV_WRITE_LOCK`, SQLite upsert | Lock-count tripwire; absolute writes need no new lock |
| Plain-language risk text | New wording engine | Extend the existing `account_day()["message"]` strings | Already plain; one source of truth |
| Dashboard banner/button styling | New CSS | `fx.panel`, `Button`, tokens `--warn/--down/--acc` (see 04-PATTERNS.md); the kill-switch banner shape at `App.tsx:229-233` | UIUX-03 visual bar |

**Key insight:** the isolation the milestone needs is a property of *where files live*, not of new logic. Every new line of "tenant logic" beyond path selection (pause flag, ceiling, notice) is small and additive; anything that tries to make one process serve two tenants fights `os.environ`, module caches and the single Dhan token.

## Runtime State Inventory

This is a path-relocation phase, so the five categories must be answered explicitly.

| Category | Items Found | Action Required |
|----------|-------------|------------------|
| Stored data | Richard's live data in `memory/` (`trade_memory.sqlite`, `crypto_*.json*`, `futures_*`, `commodity_*`, `models/`, `sell_shadow.json`, `daily_ops.json`, ...). With `TENANT_HOME` unset the default tenant home *is* `memory/` | **None for Richard** (no data migration; default unchanged). New tenants start with empty homes created by `tenant_admin init`. If Richard ever wants his data moved to `tenants/default/` that is a deliberate separate migration, not this phase |
| Live service config | Telegram bot token/chat id live in each `.env`; `market_log` writer state in the shared DB | New tenant `.env` must not reuse Richard's Telegram bot unless intended (Phase 8 handles per-subscriber notification); seed `.env` sets `ENABLE_MARKET_LOG=false`, `ENABLE_SPREAD_SAMPLING=false` |
| OS-registered state | `Start Index Options AI.cmd`, `register-autostart.ps1`, `deploy/index-options-ai.service`, `deploy/docker-compose.yml` start exactly one server | None now; a second tenant is started by another command/service with `TENANT_HOME` + a different port. Document in `deploy/README-cloud.md` (the Dockerfile already isolates by mount: `/app/.env` + `/app/memory`) |
| Secrets/env vars | `DASHBOARD_PASSWORD`, `ADMIN_API_SECRET`, `DHAN_*`, `DELTA_*`, `TELEGRAM_*` all come from the process env / that instance's `.env` | Each tenant gets its own `.env` under its home; `TENANT_HOME` itself must be a real env var, not a `.env` line. Phase 6 replaces plaintext credentials |
| Build artifacts / installed packages | `dashboard/dist/` is built from `dashboard/src` (rebuild required); no pip egg-info rename | `npm --prefix dashboard run build` after UI plan |

## Common Pitfalls

### Pitfall 1: Import-time path capture
**What goes wrong:** 38 modules do `from index_ai.config import MEMORY_DIR/DB_PATH/ENV_PATH`, copying the value at import; setting `TENANT_HOME` after `import index_ai.config` does nothing, and tests that change it mid-process see no effect.
**How to avoid:** `TENANT_HOME` is set in the launcher env before Python starts; the proof test uses subprocesses; unit tests keep patching module constants exactly as `tests/conftest.py:76-93` does (`index_ai.config.ENV_PATH`, `index_ai.strategies.strategy_params.ENV_PATH`, `index_ai.config.DB_PATH`, `index_ai.learning.DB_PATH`, `market_log.DB_PATH`, `spread_calib.SAMPLES_PATH`). Do **not** convert constants into functions.
**Warning signs:** a test passing alone but reading the real `memory/` when run in the suite.

### Pitfall 2: `ENV_PATH` default is not under `memory/`
`ENV_PATH = ROOT / ".env"` (config.py:13). Deriving it as `TENANT_DIR/".env"` unconditionally would move Richard's `.env` into `memory/`. Only use the tenant path when `TENANT_HOME` is set.

### Pitfall 3: `mkdir` left behind
`learning.init_db` does `MEMORY_DIR.mkdir(...)` (`learning.py:33`) then `sqlite3.connect(DB_PATH)`. If `DB_PATH` moves but the `mkdir` doesn't, a fresh tenant home fails with "unable to open database file". Switch every adjacent `mkdir` (list in Recommended mechanism step 4).

### Pitfall 4: A reader that does not move with its writer
`brain/store.py:86` reads `MEMORY_DIR / fname` for the futures/commodity/crypto journals to train the index brain; `cloud_backup.py` and `ops_status.py` read the log. If a writer moves and a reader stays, a tenant silently trains on (or reads) Richard's journal - a cross-tenant leak that no crash reveals. The allow-list grep test (ISOL-01) catches this class.

### Pitfall 5: `PYTEST_CURRENT_TEST` inherited by subprocess workers
`_load_env` is a no-op under it (`config.py:109`) and `single_instance.acquire_or_exit` skips (`single_instance.py:35`). Pass settings explicitly as env vars; if a test needs the tenant `.env` loaded, delete `PYTEST_CURRENT_TEST` from the child env deliberately and call `config.freeze_env()` is *not* wanted there.

### Pitfall 6: Second tenant on the same checkout exits at boot
`single_instance.py:22` locks `MEMORY_DIR/.server.lock`; two tenant servers would collide and the second `SystemExit`s. Move the lock to `TENANT_DIR` (and keep the lock's message accurate).

### Pitfall 7: Shared SQLite market log gets tenant rows or multiple writers
Tick, chain and *decision* rows are all written to the single `market_log.sqlite`. Decisions carry subscriber-specific `traded`/`reason`. A tenant instance must run with `ENABLE_MARKET_LOG=false` (verified gate) so exactly one instance (Richard's default) is the shared writer. Candle-cache sync and market-context caches still write shared files from every instance; those writes are idempotent but not locked across processes - flag for the AWS phase, do not solve here.

### Pitfall 8: Scanner stop is not a pause
`stop_scanner` cancels the trail tasks (scanner.py:1391-1397). Do not reuse it for ISOL-03.

### Pitfall 9: Gate placed before exit handling
In every lane the pause check must come *after* position management (futures `paper.py:322-342`, commodities `lanes.py:330-343`, crypto exits at `lanes.py:517+`, straddle/strangle position handling, India `:856`). A pause check at the top of `tick`/`_scan` would leave positions unmanaged.

### Pitfall 10: Silent clamp vs plain refusal
`_clamp_lots` clamps silently and the lots endpoint returns the clamped value. For a ceiling the subscriber must be told "your limit is N" (400 with a plain message), otherwise it is exactly the silent behaviour ISOL-04 forbids. Also `int(raw)` -> 500 on junk; `float('inf')` margin passes `max(1.0, ...)`.

### Pitfall 11: Tests that assume default paths in other modules
`reload_strategy_params()` / `lru_cache` on strategy params (`strategy_params.py:133`) read `ENV_PATH` lazily; a tenant subprocess must call it after env is set (it does at import). Not an issue unless a test changes env mid-process.

### Pitfall 12: Daily loss budget scales with lots
`max_daily_loss_rupees = 9000 x lots` (`risk_policy.py:38-39`). A higher ceiling is a higher possible daily loss. Operators should think of `max_lots` as "this subscriber can lose up to ₹9,000 x max_lots a day" (Open Question O1).

## Code Examples

### Tenant helper skeleton (new `index_ai/tenant.py`; names are recommendations)
```python
# Source: derived from atomic_io.py:15-38 and the config.py constants quoted above
from __future__ import annotations
import json, os
from index_ai.atomic_io import atomic_write_json
from index_ai.config import TENANT_DIR
from index_ai.market_clock import now_ist_iso

PAUSE_PATH = TENANT_DIR / "pause.json"
LIMITS_PATH = TENANT_DIR / "tenant.json"

def paused() -> bool:
    try:
        return bool(json.loads(PAUSE_PATH.read_text(encoding="utf-8")).get("paused"))
    except (OSError, ValueError):
        return False          # missing/corrupt file = not paused; exits are never gated anyway

def set_paused(value: bool) -> dict:
    atomic_write_json(PAUSE_PATH, {"paused": bool(value), "changed_at": now_ist_iso()})
    return {"paused": bool(value)}

def limits() -> dict:         # {} when no tenant.json -> no ceiling beyond today's global limits
    try:
        return json.loads(LIMITS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
```
(Tests patch `tenant.PAUSE_PATH`/`LIMITS_PATH` like every other path constant.)

### Subprocess two-tenant harness (test shape)
```python
# Source: pattern of subprocess use in index_ai/single_instance.py self-check (single_instance.py:60-75)
env = {**os.environ, "TENANT_HOME": str(tmp_path / "t2"), "LOTS_PER_TRADE": "3"}
p2 = subprocess.Popen([sys.executable, "tests/_tenant_worker.py", "trip_kill_switch"], cwd=REPO, env=env,
                      stdout=subprocess.PIPE, text=True)
env3 = {**env, "TENANT_HOME": str(tmp_path / "t3")}
p3 = subprocess.Popen([sys.executable, "tests/_tenant_worker.py", "idle"], cwd=REPO, env=env3,
                      stdout=subprocess.PIPE, text=True)
out2, out3 = json.loads(p2.communicate()[0]), json.loads(p3.communicate()[0])
assert out2["state"] == "STOPPED" and out3["state"] == "NORMAL"
```

### Entry-gate placement (India), after exits and the window check
```python
# index_ai/scanner.py ~:895, right after the existing `if not allow_entries:` block
if tenant.paused():
    _log("skip_paused", instrument=instrument_key, action=action, reason="paused by you")
    return
```

## State of the Art

| Old Approach | Current Approach | When Changed | Impact |
|--------------|------------------|--------------|--------|
| "thread `tenant_id` through all config/DB lookups, move to Postgres + per-tenant schemas" (CONCERNS.md fix approach, 2026-09-30) | Process-per-tenant with one `TENANT_HOME` setting (D-01, 2026-10-17) | 2026-10-17 | Removes the Postgres/tenant-id dependency from Phase 5; Postgres becomes an optional later scaling step |
| TIGHTENED visible only on Strategy P&L tab | Banner on every tab + effective lots on Execution panel | this phase | Closes the silent-tightening gap |
| Lots stored in the shared journal DB | Same table, now inside the tenant's own DB | this phase | Isolation by location |

**Deprecated/outdated in CONCERNS.md:** the lock/ruff/test numbers (CLAUDE.md still says "660 tests, ~7-8 min"; the real suite is 979 tests in ~4 min - see Validation).

## Assumptions Log

| # | Claim | Section | Risk if Wrong |
|---|-------|---------|---------------|
| A1 | "Pause" should also stop the paper-only automated lanes (futures, commodities, straddle/strangle), not just real-money lanes - one meaning for the subscriber | ISOL-03 | Low: if Richard wants paper to keep running, drop the four non-India gates; India + crypto perps still honour D-03 |
| A2 | `ENABLE_MARKET_LOG=false` + `ENABLE_SPREAD_SAMPLING=false` in a tenant's `.env` is enough to keep the shared DB single-writer; candle-cache and market-context cache writes from tenant instances are acceptable (idempotent) until the AWS phase | Recommended mechanism, Pitfall 7 | Medium: concurrent writers to shared files could corrupt/lock; operationally mitigated by running only Richard's instance with recorders on |
| A3 | A fresh tenant has no trained ML model; India path is then ungated (`executor.py:110` `if ml.get("ready") and ...`, VERIFIED) but crypto `crypto_model.score` behaviour with no model file was not opened | Inventory | Low-medium: crypto ML gate might block everything for a brand-new tenant; check `crypto/ml/model.py` `score` when no model |
| A4 | `brain/commentary.py` cache and `hf_learning` HF dir are classed per-subscriber (derived from the tenant's trades); they could be shared without harm | Inventory | Low |
| A5 | Fail-open (not paused) on an unreadable `pause.json` is the right default | ISOL-03 | Low: the alternative (fail-closed) would silently stop a subscriber's trading on a corrupt file; exits are unaffected either way |
| A6 | Subscribers get `tenant.json` limits through an offline operator script only in Phase 5 (no admin API) | ISOL-02 | Low: an admin-secret endpoint can be added later without changing enforcement |
| A7 | Cloud backup (`cloud_backup.py`) is left on `MEMORY_DIR` this phase (default-off flag), to be tenant-prefixed in the AWS phase | Inventory | Low |

## Open Questions

1. **O1 - Starting size limit for a new subscriber (Richard, plain, once, at provisioning time not now)**
   - What we know: the ceiling is operator-set; the daily loss limit is ₹9,000 x lots (`risk_policy.py:38-39`); global max is 10 lots.
   - What's unclear: the starting limit he wants for the first outside subscriber.
   - Recommendation: do not pick a default in code. `tenant_admin init` requires `--max-lots` and `--max-margin-usd`; ask Richard once when the first subscriber folder is created. Plain wording: "What is the biggest size you want to allow this person to trade? (e.g. 2 lots, $50 per crypto trade)."
2. **O2 - Does the first outside subscriber trade paper only at the start?** Phase 7 (SAFE-01) owns paper-by-default; Phase 5 does not change arming. No question needed now.
3. **O3 - Distribution/SEBI (CLAUDE.md: raise whenever distribution work comes up).** Per-subscriber instance + subscriber-set size under an operator limit means the platform does not decide a client's size, which is a point in its favour, but whether it changes the registration analysis is a Phase 10 legal question. Flag only; do not decide.
4. **O4 - Which instance records shared market data in production?** Recommended: Richard's default instance only. Operational note for the AWS phase, not a Phase 5 code decision.
5. **O5 - New tenant's strategy parameters.** A tenant `.env` starts empty, so strategy settings fall back to code defaults, not Richard's tuned `.env` values. Strategy parameters must not change in this phase; `tenant_admin init` should offer `--copy-strategy-from <env path>` (non-secret keys only) so the operator chooses deliberately. Needs a decision by whoever provisions, not by Richard now.

## Environment Availability

| Dependency | Required By | Available | Version | Fallback |
|------------|------------|-----------|---------|----------|
| Python | all backend work | yes | 3.14.2 [VERIFIED] | - |
| pytest | tests | yes | 9.0.3 [VERIFIED] | - |
| ruff | lint baseline | yes | `python -m ruff check index_ai/ --output-format concise` -> "All checks passed!" [VERIFIED] | - |
| node/npx, tsc, eslint | dashboard checks | yes | `npx tsc --noEmit -p tsconfig.app.json` exit 0; eslint runs [VERIFIED] | - |
| Second TCP port (8001) | optional manual two-tenant check | yes (not probed) | - | Test uses subprocess workers, no server needed |

**Missing dependencies with no fallback:** none.

## Validation Architecture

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

## Security Domain

> `security_enforcement` is enabled (`security_asvs_level: 1`).

### Applicable ASVS Categories

| ASVS Category | Applies | Standard Control |
|---------------|---------|-----------------|
| V2 Authentication | yes (inherited) | Existing `DASHBOARD_PASSWORD` HTTP Basic middleware (`server.py:518-545`) covers every new route automatically; new routes must not be added to `_AUTH_OPEN_PATHS` |
| V3 Session Management | no | No sessions in this phase |
| V4 Access Control | **yes - core** | Tenant separation by **process + folder**, never by request parameter. No `tenant`/`tenant_id` query/body/header may select data. Ceiling in `tenant.json` outside `.env` and outside every API |
| V5 Input Validation | yes | Lots: strict `int`, 1..min(ceiling, 10), 400 on junk; margin: `float`, `math.isfinite`, `>= 1`, `<= ceiling`; pause: strict `bool` |
| V6 Cryptography | no | Credentials vault is Phase 6 |
| V7/V8 Logging & data protection | yes (light) | Log pause/resume and size changes (who/when is "the dashboard user"); never log secrets; `tenant.json` and `pause.json` contain no secrets |
| V12 Files / paths | yes | `TENANT_HOME` comes from the operator's process env only; resolve to an absolute path once; never build a path from request input |

### Known Threat Patterns for this stack

| Pattern | STRIDE | Standard Mitigation |
|---------|--------|---------------------|
| One tenant reads/writes another's journal via a shared path | Information disclosure / Tampering | Path split + allow-list guard test + 2-subprocess proof |
| Subscriber raises own size past the operator limit by hitting `/api/crypto/config` or editing `.env`-backed values | Elevation of privilege | Ceiling outside `.env`, enforced on write **and** read in the two single read sources |
| Non-finite / huge margin written to `.env` (`inf`) | Tampering | `math.isfinite` + ceiling check before `update_env_values` |
| Pause used to hide a position (positions unmanaged while "paused") | Repudiation / safety | Gate strictly after exits in every lane; test that exits still run |
| Weakening live locks while touching `config.py` | Elevation of privilege | Do not edit `set_trading_mode`/`arm_live_trading`/`disarm_live_trading`/`_build_risk_settings` (config.py:161-225); path-constant edits only; `tests/test_live_arming.py` + `tests/test_admin_auth.py` must stay green |
| Event-loop stall from sync file/SQLite work in a handler | Denial of service | `asyncio.to_thread` in every new `async def` handler (`tenant_api.py`) |
| Open admin surface when `ADMIN_API_SECRET` unset | Elevation | Unchanged by this phase; sizing deliberately not behind it (see ISOL-02 decision) |

### What must NOT change (explicit list for plan acceptance criteria)
- `config.py`: `ARM_LIVE_PHRASE`, `set_trading_mode`, `arm_live_trading`, `disarm_live_trading`, `_build_risk_settings`, `TOGGLEABLE_FLAGS` (no pause/size keys), `update_env_values` semantics.
- `crypto/live.py` (own phrase `ARM CRYPTO LIVE`), `crypto/config.py` live-lock properties (`live_orders_enabled`).
- `executor.py`, `dhan_orders.py`, `exit.py`, `trailing.py`, `strategies/credit_spread.py` (`SELL_TRAIL_POINTS`), `instruments._buy_scalp_trail`, `charges.py`, `market_context/spread_calib.py`, `risk_policy.HARDCODED_RISK`.
- `risk.kill_switch_state`, `risk_manager.account_day`/`india_lots`/`stopped` semantics and thresholds (`TIGHTEN_AT = 0.5`); `crypto/executor.kill_switch`/`live_gate`.
- `scanner.on_index_tick`, `_fast_trail_loop`, `_check_trails`, `_apply_strategy_exits_for_index`, square-off; manual Close/Close-all endpoints.
- Strategy parameters and the confidence ladder; no auto size increases.
- `require_admin_secret` on arming/mode/credentials endpoints.

## Recommended plan split

Eight small plans, 2-3 tasks each, tracer first, no two plans in the same wave editing the same file (executors run sequentially on the main tree, so waves are ordering hints). `tenant.py` is created in 05-01 and extended later; `server.py` is edited only in 05-01 (mount router), 05-02 (two crypto marks) and 05-05 (lots endpoint validation), each in a different wave.

| Wave | Plan | Scope | Files (new = n) | Tasks |
|------|------|-------|-----------------|-------|
| 1 | **05-01 tracer: tenant home + lots end-to-end** | `TENANT_DIR`/`ENV_PATH`/`DB_PATH` in `config.py` (default unchanged); `tenant.py` (id, paused/limits skeletons); `tenant_api.py` stub `GET /api/tenant/status` mounted in `server.py`; `_tenant_worker.py`; first subprocess proof: two homes, different lots, never cross | `config.py`, `tenant.py` n, `tenant_api.py` n, `server.py`, `tests/_tenant_worker.py` n, `tests/test_tenant_paths.py` n, `tests/test_tenant_isolation.py` n | 3 |
| 2 | **05-02 index_ai path switch** | Switch the ~16 `index_ai` per-subscriber constants + `notify`, `brain/store`, `single_instance`, adjacent `mkdir`s; keep shared ones | the modules listed in step 3/4 | 2 |
| 2 | **05-03 crypto + commodities path switch + leak guard** | `CRYPTO_MEMORY=TENANT_DIR`, add `CRYPTO_SHARED`, repoint the 3 shared users; commodities `STATE/JOURNAL`; shared allow-list grep test + inside-home test. The two crypto marks in `server.py:288-347` are edited in 05-02 (its only `server.py` touch), not here | `crypto/*.py`, `commodities/lanes.py`, `tests/test_tenant_paths.py` | 3 |
| 3 | **05-04 ISOL-01 proof** | Two-subprocess kill-switch / STOPPED / `.env` disarm isolation test; fix whatever it finds | tests only (+ small fixes) | 2 |
| 4 | **05-05 ISOL-02 size ceiling** | `tenant.limits()`, read-side clamp in `get_lots_per_trade` and `crypto_settings`, write-side 400s in `server.py:1022` and `crypto/api.py:544`, `scripts/tenant_admin.py`, concurrency test | `tenant.py`, `trade_lots.py`, `crypto/config.py`, `server.py`, `crypto/api.py`, `scripts/tenant_admin.py` n, `tests/test_tenant_size.py` n | 3 |
| 4 | **05-06 ISOL-03 pause backend** | `set_paused` + `POST /api/tenant/pause`; six lane gates after exits; per-lane tests incl. "exits still run" | `tenant.py`, `tenant_api.py`, `scanner.py`, `futures/paper.py`, `commodities/lanes.py`, `crypto/lanes.py`, `btc_straddle.py`, `btc_strangle.py`, `tests/test_tenant_pause.py` n | 3 |
| 5 | **05-07 ISOL-04 backend notice** | `exposure_notice()`, `effective_lots` in `lots_settings_summary()`, fill `GET /api/tenant/status` | `tenant.py`, `trade_lots.py`, `tenant_api.py`, `tests/test_tenant_notice.py` n | 2 |
| 6 | **05-08 dashboard** | `useTenant` hook, `TenantNotice` banner under the kill-switch banner (`App.tsx:229`), Pause switch + effective-lots line in `ExecutionPanel.tsx`, optional crypto line; rebuild `dist/`; tsc + eslint; ui-consistency review | `hooks/useTenant.ts` n, `components/TenantNotice.tsx` n, `App.tsx`, `ExecutionPanel.tsx`, `CryptoExecutionPanel.tsx` | 3 |

Tracer rule: 05-01 must end with a green subprocess test that already shows lots, DB and `.env` separated for two homes; everything after widens coverage.

## Sources

### Primary (HIGH confidence - opened with Read/grep this session)
- `index_ai/config.py` (full), `index_ai/trade_lots.py` (full), `index_ai/risk_manager.py` (full), `index_ai/risk.py`, `index_ai/risk_policy.py`, `index_ai/admin_auth.py`, `index_ai/atomic_io.py`, `index_ai/single_instance.py`, `index_ai/notify.py` (stamp path), `index_ai/data_epoch.py`
- `index_ai/scanner.py` (1-200, 800-1290, stop at 1381-1399), `index_ai/executor.py` (50-310), `index_ai/execution_safety.py` (1-80, 175-200), `index_ai/learning.py` (1-140), `index_ai/server.py` (100-200, 480-560, 640-790, 1005-1110, 1435-1475, 1536-1556, 1823-1865)
- `crypto/config.py` (full), `crypto/live.py`, `crypto/executor.py` (1-200), `crypto/sizing.py`, `crypto/journal.py`, `crypto/lanes.py` (60-130, 395-470, 500-530, 625-665, 1019-1150), `crypto/api.py` (500-600), `crypto/btc_straddle.py`, `crypto/btc_strangle.py`
- `index_ai/strategies/futures/paper.py` (295-470), `commodities/lanes.py` (296-470)
- `tests/conftest.py`, `tests/test_trade_lots.py`, `tests/test_risk_manager.py`
- `dashboard/src/App.tsx` (84-310), `ExecutionPanel.tsx` (full), `AutoTraderPanel.tsx` (1-130), `CryptoExecutionPanel.tsx` (55-135), `hooks/useRiskManager.ts`, `pages/StrategyPerformancePage.tsx` (400-470)
- `.planning/phases/05-tenant-isolation-foundation/05-CONTEXT.md`, `.planning/REQUIREMENTS.md`, `.planning/ROADMAP.md` (Phase 5), `.planning/codebase/CONCERNS.md`, `.planning/phases/04-dashboard-ui-ux/04-RESEARCH.md` (house style), `Dockerfile`
- Measured commands: full pytest run, ruff, tsc, eslint, lock grep, path-constant greps (see Validation)
- Memory: `project-algo-bnf-vision.md`, `risk-gates-tighten-not-stop.md`, `manual-override-controls.md`

### Secondary / Tertiary
- None. No web sources were needed; this phase is entirely about the repo's own structure.

## Metadata

**Confidence breakdown:**
- Inventory and mechanism: HIGH - read from the code; counts measured by grep this session.
- Per-requirement lane gate placement: HIGH for India/futures/commodities/crypto perps (read exact insertion points); MEDIUM for straddle/strangle exact lines (read the surrounding control flow, not every line).
- Pitfalls: HIGH (each tied to a read line).
- Crypto ML behaviour for a fresh tenant: LOW (A3, not opened).

**Research date:** 2026-10-17
**Valid until:** ~30 days or until `config.py` / lane files change (this is a fast-moving repo; re-grep the 38-file path list before executing)
