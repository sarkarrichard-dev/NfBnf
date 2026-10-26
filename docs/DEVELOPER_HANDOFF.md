# Developer handoff

What is NOT in git, what it holds, and how to rebuild it. Read `CLAUDE.md` first
(architecture, money-path rules, checks before committing), then `START HERE.md`.
**No secret values appear here, only setting names.**

Reading order for a new developer: `docs/README.md` (index) -> this file -> `docs/STRATEGY_CATALOGUE.md` (**every strategy: what it does, status,
results**) -> `docs/LIVE_PATH_AND_RISK_RULES.md` (how a trade lives and
dies) -> `docs/RUNBOOK.md` (operating it) -> `docs/CHANGELOG_2026-10-22_to_24.md` (recent changes) -> `docs/PRODUCT_REVIEW.md` and
`docs/V1_SIMPLIFICATION_PLAN.md` (where the product is going).

## 1. Run it

```powershell
python -m uvicorn index_ai.server:app --port 8000      # backend
npm --prefix dashboard install; npm --prefix dashboard run build   # dashboard (served from dashboard/dist)
python -m pytest -q          # ~1,100 tests, ~5 min
ruff check index_ai/         # must stay at 0 errors
```

Rebuild the dashboard after any `dashboard/src` change. Restart the server after any `.env` change.
Paper trading is the default; real orders need BOTH `TRADING_MODE=LIVE` and `ALLOW_LIVE_TRADING=true`
plus the arming phrase in the app.

## 1b. The strategies

Every strategy, signal and research candidate is catalogued in [`STRATEGY_CATALOGUE.md`](STRATEGY_CATALOGUE.md): the two live-engine lanes (index option
buy and sell), the paper-only futures / stock-futures / commodities lanes, the 13 crypto strategies (5 live-capable, 2 paper-only, 2 BTC option
strategies, 3 dormant, 1 backtest-only), the 39 strategy-lab candidates, and the list of ideas already tested and rejected. It also records which are
on by default, which can ever send a real order, and a dated results snapshot with how to recompute it.

## 2. What lives in `memory/` (git-ignored, private)

| What | Files | Rebuildable? |
|---|---|---|
| Trade journal (all Indian-options trades, paper + live) | `trade_memory.sqlite` | No. Irreplaceable history. |
| Recorded option chains + every scan decision (the research database, several GB) | `market_log.sqlite` (tables `chain`, `decisions`, `ticks`) | No. Collected live since 2026-09-23; the strategy lab and the replay tests read it. |
| Crypto / futures / commodity journals | `crypto_journal.jsonl`, `futures_journal.jsonl`, `commodity_journal.jsonl`, `*_state.json` | No. |
| Real bid-ask measurements (cost model) | `spread_samples.jsonl`, `crypto_spread_samples.jsonl` | No. Re-measured daily when `ENABLE_SPREAD_SAMPLING` is on. |
| Cached candles | `candles/<INSTRUMENT>_<1m|5m|15m>`, `crypto_candles/` | Yes: re-pulled from Dhan / Delta on start (`scripts/pull_history.py`, `scripts/resample_candles.py`). |
| ML models | `models/` | Yes: retrain from the journals (see `scripts/research_ml_seed.py`, `crypto/ml/`). |
| Day reviews / reports | `daily_reports/`, `day_review.json`, `ai_commentary.json` | Yes, regenerated nightly. |
| Login state and tokens | `dhan_oauth_state.json`, `dhan_token_schedule.json` | Yes: log in again from the dashboard. **Never commit or share.** |
| Reference lists | `commodity_universe.json`, `crypto_products.json`, `oi_snapshots.json`, `participant_oi.json` | Yes (below). |
| Logs | `server.log`, `server_boot*.log` | Disposable. Can contain account identifiers. |

Per-subscriber data goes under `config.TENANT_DIR` (`/tenants/<name>/` when started with `TENANT_HOME`);
see `tests/test_tenant_paths.py`. A fresh clone starts with an empty `memory/`; the app creates what it needs.
`scripts/fresh_start.py` resets state deliberately: read it before running.

## 3. Regenerating data

| Need | Command |
|---|---|
| Historical candles | `python -m scripts.pull_history`, then `python -m scripts.resample_candles` |
| Stock futures universe | `python -m scripts.fetch_stock_universe` |
| Commodity front contracts (roll monthly) | `python -m scripts.fetch_commodity_universe` |
| ML seed research | `python -m scripts.research_ml_seed` |
| Backtests | `scripts/backtest_options_cpr.py`, `backtest_futures.py`, `backtest_stock_futures.py`, `walkforward.py` |
| Does an index have edge after costs? | `python -m scripts.measure_viability_gross` |
| Why isn't a scan trading? | `python -m scripts.scan_diagnostic` |
| Strategy lab (paper-replay of candidates on the recorded chain) | `python -m index_ai.strategy_lab [INSTRUMENT ...]`, or `GET /api/strategy-lab` |
| Per-subscriber limits | `python -m scripts.tenant_admin` |

The option-chain history (`market_log.sqlite`) **cannot be backfilled**: Dhan does not serve past chains.
Back it up (`ENABLE_S3_BACKUP` + `S3_BACKUP_BUCKET`) before moving machines.
The NSE/MCX holiday list (`index_ai/market_holidays.py`) is hardcoded: refresh it every January.

## 4. Settings (names only; put values in `.env`, copied from `.env.example`)

**Secrets (never commit):** `DHAN_CLIENT_ID`, `DHAN_API_KEY`, `DHAN_API_SECRET`, `DHAN_ACCESS_TOKEN`,
`DHAN_PIN`, `DHAN_TOTP_SECRET`, `DELTA_API_KEY`, `DELTA_API_SECRET`, `TELEGRAM_BOT_TOKEN`,
`TELEGRAM_CHAT_ID`, `HF_TOKEN` (or `HUGGINGFACE_TOKEN`), `GEMINI_API_KEY`, `ANTHROPIC_API_KEY`,
`OPENROUTER_API_KEY`, `DASHBOARD_PASSWORD`, `ADMIN_API_SECRET`, `WORKER_TOKEN`.

**Money-moving (changed only by hand, never via the feature-toggle API):** `TRADING_MODE`, `ALLOW_LIVE_TRADING`,
`LIVE_INSTRUMENTS` (e.g. `NIFTY`; only these indices send real orders while LIVE, unset = all), `LOTS_PER_TRADE`, `DHAN_ORDER_PRODUCT_TYPE`, `DHAN_SELL_PRODUCT_TYPE`, `DHAN_ORDER_CONFIRM_SEC`.

**Broker / auth:** `DHAN_API_BASE_URL`, `DHAN_AUTH_BASE_URL`, `DHAN_TOKEN_EXPIRY`, `DHAN_TOKEN_SOURCE`,
`AUTO_RENEW_DHAN_TOKEN`, `AUTO_RENEW_THRESHOLD_MINUTES`, `AUTO_RENEW_POLL_SECONDS`, `RENEW_DHAN_TOKEN_ON_STARTUP`.

**Scanner / strategy:** `INDEX_SCAN_INTERVAL_SECONDS`, `INDEX_SCAN_OWN_LOOP`, `INDEX_SCAN_CONCURRENCY`,
`TRAIL_FAST_SECONDS` (open-trade check interval, default 5, floor 2),
`AUTO_START_SCANNER`, `CANDLE_INTERVAL_MINUTES`, `STRATEGY_STYLE`, `ENFORCE_REGIME_GATE`,
`OPTIONS_REQUIRE_VIABLE`, `ENABLE_BRAIN_GATE`, `TRADE_BRAIN_ENFORCE`, `LOSS_GUARD_ENABLED`,
`LOSS_GUARD_MIN_TRADES`, `LOSS_GUARD_MAX_LOSS_RATE`, `LOSS_GUARD_CONSECUTIVE_LOSSES`,
`LOSS_GUARD_LOOKBACK_TRADES`, `RECONCILE_AUTO_REPAIR`.
- `SELL_OI_FLOW=paper|on|off` (default `paper`): sell direction from the OI-flow bias.
- `BUY_OI_AGREES=paper|on|off` (default `paper`): keep a buy only when the OI-flow bias agrees
  (added 2026-10-22). `paper` = applies only when not LIVE.
- `SELL_SHADOW_STOP`, `SELL_SHADOW_STOP_MULT(S)`: shadow-trade stop multipliers.
- `LIVE_INSTRUMENTS` (e.g. `NIFTY`): only these indices send real orders while LIVE; unset = all (2026-10-24).
- `TRAIL_FAST_SECONDS`: how often open trades are re-priced and their stops run (default 5, floor 2).
- `TRADE_BRAIN_ENFORCE`: unset = the trade brain only records its verdict; `buy`, `sell`, `buy,crypto` or `true` make a SKIP binding for those lanes.
- `ENABLE_TICK_FEED=true` is needed for tick-driven stops, including the option-leg Rs 3,000 watcher; check `GET /api/tick-feed` (`watched_legs`).

**Data collection:** `ENABLE_MARKET_LOG`, `MARKET_LOG_TICK_DAYS`, `ENABLE_TICK_FEED`, `TICK_FEED_INSTRUMENTS`,
`ENABLE_SPREAD_SAMPLING`, `SPREAD_SAMPLE_INSTRUMENTS`, `ENABLE_SENSEX`.

**Other lanes:** `ENABLE_FUTURES_PAPER`, `ENABLE_STOCK_FUTURES_PAPER`, `FUTURES_PAPER_INSTRUMENTS`,
`ENABLE_COMMODITIES_PAPER`, `COMMODITY_SYMBOLS`, `CRYPTO_SYMBOLS`, `CRYPTO_USDINR`, `CRYPTO_ML_GATE`,
`CRYPTO_SESSION_START/END`, `CRYPTO_NY_START/END`, `CRYPTO_ICHIMOKU_TF`, `CRYPTO_AK_ROXX_TF`,
`CRYPTO_NBREAK_MAX_TRADES`, `CRYPTO_BTC_STRADDLE_ENTRY_START/END`, `DELTA_BASE_URL`.

**Costs:** `CHARGE_FUT_EXCH_TXN_PCT`, `CHARGE_FUT_STT_SELL_PCT`, `CHARGE_FUT_STAMP_BUY_PCT`,
`CHARGE_MCX_FUT_TXN_PCT`, `CHARGE_MCX_CTT_SELL_PCT`, `CHARGE_MCX_STAMP_BUY_PCT`.

**Server / deploy:** `ALLOWED_HOSTS`, `PUBLIC_DEPLOY` (cloud mode: refuses to start without a 12+ char
`DASHBOARD_PASSWORD` or a `WORKER_TOKEN`), `TENANT_HOME`, `KEEP_AWAKE`.

**Optional AI / backup:** `ENABLE_AI_COMMENTARY`, `AI_COMMENTARY_MODEL`, `GEMINI_MODEL`, `OPENROUTER_MODEL`,
`ENABLE_CHRONOS_CONTEXT`, `CHRONOS_MODEL`, `HF_SENTIMENT_MODEL`, `HF_DATASET_REPO`, `HF_BUCKET`, `HF_USE_LOCAL`,
`HF_MIN_POSITIVE_PROB`, `ENABLE_S3_BACKUP`, `S3_BACKUP_BUCKET`.

Some flags can be toggled from the dashboard (Setup tab, `POST /api/settings/features`); money-moving ones cannot.

## 5. Gotchas

- With `DASHBOARD_PASSWORD` set the whole API needs HTTP Basic auth (any username); `/api/health` is open.
- Never put blocking I/O (SQLite, `.env` writes) in an `async def` handler: use `asyncio.to_thread`.
- Tests must not send real messages: `tests/conftest.py` clears the Telegram settings; do not re-set them.
- `reference/openalgo/` is a read-only submodule: check it before implementing any Dhan protocol detail.
- Paper-only flags (`SELL_OI_FLOW`, `BUY_OI_AGREES`) mean paper results differ from live for those rules by design.
- Windows / PowerShell: use `$env:NAME = "value"`, not `NAME=value`.
- A tripped live kill switch stops new entries only; the fast trail loop keeps the stops running and `_exits_while_entries_are_off` still squares off at 15:10.
- Formatter hook: editing a file with the Edit tool can reformat unrelated lines (it happened to `scanner.py` and `server.py`); for money-path files apply
  exact-match patches by script and check `git diff` shows only the intended hunks.

## 6. Where the tests for the recent work are

`tests/test_api_hardening.py`, `tests/test_v1_risk_rules.py`, `tests/test_option_tick_stop.py`, `tests/test_kill_switch_exits.py`,
`tests/test_lab_pema_pivot.py`, `tests/test_decisions_today.py`, plus additions to `tests/test_risk.py`, `tests/test_oi_flow_bias.py`,
`tests/test_strategy_lab.py`. The mapping of each test file to what it proves is in `docs/LIVE_PATH_AND_RISK_RULES.md` section 8.
