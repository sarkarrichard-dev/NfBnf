# Change log, 2026-10-22 to 2026-10-24

Everything that changed in this stretch of work, why, where, how it was verified, and how to undo it. Written for the next developer.
All code changes are on `main`; PR #190 is a read-only snapshot of the diff (`review-base-2026-10-22` -> `review/2026-10-24-session`,
merging it changes nothing on `main`). Nothing here sends a real order by itself: the app is in **paper mode**.

Test status at the end of this work: `python -m pytest -q` all green (1,170+ tests, about 6 minutes), `ruff check index_ai/` clean,
`npm --prefix dashboard run build` succeeds.

## 1. At a glance

| # | Commit | What | Kind | Live money affected? |
|---|---|---|---|---|
| 1 | `e97d13c` | Buy lane: keep a buy only when the OI-flow bias agrees (`BUY_OI_AGREES`) | feature (paper-only default) | no, until set to `on` |
| 2 | `2cc878d` | Developer handoff doc | docs | no |
| 3 | `f5794b4`, `248c8a9` | Reference repos list; Kronos test result; static audit of YouPI-PG | docs/research | no |
| 4 | `d2a157e` | Deep product review: bugs, pros/cons, MVP-to-product roadmap | docs | no |
| 5 | `01e09cf` | **API hardening**: failed broker close no longer recorded as Rs 0; slow calls moved off the event loop; read-only guard without a password | bug fixes | reduces risk |
| 6 | `00cd75a` | v1 simplification plan | docs | no |
| 7 | `daa1b58` | **v1 risk rules**: Rs 3,000/lot hard stop, kill switch on any 3 losing trades, `LIVE_INSTRUMENTS`, 5 s checks | money-path | yes (when live) |
| 8 | `1a57542` | **Tick-driven rupee stop** on the option legs | money-path | yes (when live) |
| 9 | `eb610f7` | PEMA + pivots research (19 candidates) | research | no |
| 10 | `8ead02b` | `x_sell_pivot_agree` added to the strategy lab | lab candidate | no (lab places no orders) |
| 11 | this commit | **Kill switch no longer skips the 15:10 square-off**; `watched_legs` on `/api/tick-feed`; dashboard wording; full documentation pass | bug fix + docs | reduces risk |

---

## 2. The changes in detail

### 2.1 Buy lane: OI-agrees filter (`e97d13c`)
- **What:** in `scanner._scan_index`, after the brain-regime check, a buy now also needs `oi_flow_bias.buy_agrees(mode, action, flow)`: the
  OI-flow bias must be BULLISH for `BUY_CALL` / BEARISH for `BUY_PUT`; no OI read yet means no buy. Logged as `skip_entry_guard`
  ("OI flow does not agree with this buy"). The read runs through `asyncio.to_thread` (it reads SQLite).
- **Setting:** `BUY_OI_AGREES=paper|on|off`, default `paper` (applies only when not LIVE), same meaning as `SELL_OI_FLOW`.
- **Why:** lab replay on 20 recorded sessions: +Rs 6.0k on 20 trades versus -Rs 0.5k for the current buy lane (thin sample, mostly SENSEX).
- **Verify:** `tests/test_oi_flow_bias.py::test_buy_agrees_only_with_the_flow_and_never_in_live_by_default`.
- **Undo:** set `BUY_OI_AGREES=off`, or `git revert e97d13c`.

### 2.2 API hardening (`01e09cf`), from the product review
- **H1, `/api/outcome` closed trades at Rs 0 on a failed broker close.** The endpoint swallowed the broker error and then recorded the
  trade as closed with P&L 0 while a live position could still be open. Now `server._record_outcome_sync`: a failed broker close returns
  **502** and leaves the trade open; a live trade with no broker connection returns **409** unless the caller supplies the real P&L; all
  of it runs on a worker thread. (Nothing in the dashboard calls this endpoint; it was a leftover.)
- **H2, handlers that froze the event loop.** About 20 async handlers and 2 background loops made broker/network/ML/destructive calls
  directly on the loop, stalling the dashboard, the scanner and the tick-stop logic while Dhan answered. They now use
  `asyncio.to_thread`. Details that matter: the manual `/api/trades/check-trails` takes the scanner's `_trail_lock` (one closer per
  position); the Dhan login handlers keep `queue_bootstrap_scanner()` **on the loop** because it silently does nothing without a running
  loop. The scan in `tests/test_api_hardening.py` fails if anyone adds a blocking call to an async handler.
  (`/api/execute` was already correct; an earlier draft of the review wrongly listed it.)
- **H3, no protection without a dashboard password.** New middleware `server._no_remote_changes_without_password`: with no
  `DASHBOARD_PASSWORD`, any non-GET request from a non-local Host (e.g. `*.ts.net`) or carrying a `Tailscale-User-Login` header gets
  **403** ("Read-only while shared ..."). With a password set it does nothing; the Basic gate covers every route. The admin-secret
  comparison now uses `secrets.compare_digest`. `Share on Tailnet.cmd` prints a reminder when `.env` has no 12+ character password.
  Not done on purpose: making `ADMIN_API_SECRET` mandatory (it would break the dashboard's arm/disarm buttons).
- **Verify:** `tests/test_api_hardening.py` (18 tests; 8 fail on the old code). **Undo:** `git revert 01e09cf`.

### 2.3 v1 risk rules (`daa1b58`), Richard's numbers (2026-10-24)
- **Rs 3,000 per lot hard stop on every open trade**, both lanes. `trailing.max_loss_exit` / `trade_loss_limit`; called from
  `evaluate_open_trade` (buys) and `strategies/credit_spread.evaluate_credit_open_trade` (sells). Before this a credit spread only stopped
  at its defined max loss (width minus credit, often more than Rs 3,000) and a buy only on its index trail. Limit = Rs 3,000 x the trade's
  lots (quantity / lot size). Applies in paper and live. Needs a mark-to-market; without one there is no verdict that check.
- **Kill switch on any 3 losing live trades in a day** (was 3 *in a row*; a win used to reset it). `learning.today_live_losing_trades`,
  `risk.kill_switch_state`. The old test `test_kill_switch_consecutive_losses_not_total` was replaced because the rule changed.
  This is a deliberate, stricter reading of "max 3 losses a day then kill switch"; revert the one line (`loss_streak_hit = losing >= ...`
  back to `streak`) if "in a row" was meant.
- **`LIVE_INSTRUMENTS=NIFTY`**: only listed indices may send real orders while LIVE (`risk_policy.live_instruments`, gate in
  `execution_safety.validate_execution_plan`, code `instrument_not_live`). Others keep scanning and recording. Unset = unchanged. Paper never
  restricted. (First idea, journalling the others as paper trades inside LIVE mode, was dropped: they would never be trailed or closed.)
- **`TRAIL_FAST_SECONDS` 20 -> 5** (env override, floor 2). Richard: "20 seconds is too long". Dhan's LTP endpoints allow about one request
  per second and a check makes about two, so 5 s is near the floor for polling.
- **Verify:** `tests/test_v1_risk_rules.py`. **Undo:** `git revert daa1b58`.

### 2.4 Tick-driven rupee stop (`1a57542`)
- The option legs of open trades are streamed on the existing websocket; a loss worked out from the ticks reaching the limit **only
  triggers** the normal check (`_trigger_tick_check`), which re-prices over REST and closes through the usual path if confirmed. See
  `LIVE_PATH_AND_RISK_RULES.md` section 5 for the mechanics: `scanner._refresh_loss_watch`, `_on_leg_tick`, `tick_feed.request_subscribe`,
  `is_watched` (option ticks are kept out of the tick log), 3 s per-trade cooldown, re-subscribe after reconnect.
- **Needs `ENABLE_TICK_FEED=true`.** Without it the 5 s fast loop still applies.
- **Not verified against the real Dhan feed** (market was closed). First trading day: confirm `watched_legs` in `/api/tick-feed` rises
  when a paper trade opens and that `loss_stop_tick` lines appear in `memory/server.log` as a trade nears the limit.
- **Verify:** `tests/test_option_tick_stop.py` (fake websocket). **Undo:** `git revert 1a57542`.

### 2.5 Kill switch no longer skips the 15:10 square-off (this commit)
- **Found while documenting.** `scanner._run_loop` runs the 15:10 square-off after its kill-switch gate, and the gate `continue`s, so with
  the live kill switch active nothing squared off open trades at 15:10. A short spread leg uses product type `MARGIN`
  (`DHAN_SELL_PRODUCT_TYPE`), which the broker does not auto-close like `INTRADAY`; a position could have been carried. My stricter kill
  switch (2.3) made this more likely to matter, so it is fixed in the same pass.
- **Fix:** when the switch is active the cycle still calls `scanner._exits_while_entries_are_off`: sync live orders (LIVE), close leftover
  positions from earlier days, and square off in the window. No entries happen. The fast trail loop was already independent and keeps the
  stops running. A failure in this path is logged and cannot stop the loop.
- **Verify:** `tests/test_kill_switch_exits.py` (5 tests, all fail on the old code). **Undo:** `git revert` this commit's scanner hunk.

### 2.6 Strategy lab candidate `x_sell_pivot_agree` (`8ead02b`)
- The OI-flow credit-spread sell, kept only when yesterday's pivots/CPR confirm the direction. `strategy_lab._pivot_levels`, `_pivot_dir`,
  `_pivot_agree`; `signals()` now carries a `pivot` field. Registered as a **default** lab candidate, so it appears in the dashboard
  Strategy Lab and collects a verdict (COLLECTING until 30 trades / 14 days). Places no order. See `PEMA_PIVOT_TEST.md`.
- If `CANDLE_INTERVAL_MINUTES` is not 1 there are no previous-day candles for the pivots and the candidate simply never trades.

### 2.7 PEMA + pivots research (`eb610f7`)
- `scripts/lab_pema_pivot.py` registers 19 candidates into the lab at run time (PEMA ribbons 13/21/34 and 21/34/55, prior-day pivots, as
  agree/veto filters and as stand-alone strategies) with point-in-time features and look-ahead tests. Result: **not proven**; as a stand-alone
  strategy it earns only on the short side. Full numbers in `PEMA_PIVOT_TEST.md`.

### 2.8 Observability and wording (this commit)
- `GET /api/tick-feed` now reports `watched_legs` (option legs asked for by the rupee-stop watcher).
- Dashboard text (`DataHealthPanel.tsx`, `StatusPills.tsx`) said "stops are checked every 20 seconds"; it now says "every few seconds"
  (the interval is configurable). Code comments in `data_health.py`, `exit_recheck.py`, `risk_manager.py` updated.
- Documentation: this file, `LIVE_PATH_AND_RISK_RULES.md`, `RUNBOOK.md`, `docs/README.md` (index), plus updates to `README.md`,
  `STATUS.md`, `CLAUDE.md`, `guides/Strategy Guide.md`, `DEVELOPER_HANDOFF.md`, `V1_SIMPLIFICATION_PLAN.md`, `PRODUCT_REVIEW.md`.

---

## 3. Decisions made by Richard in this stretch (so nobody re-litigates them)

| Date | Decision |
|---|---|
| 2026-10-22 | Keep the max-pain **pin** rule as is; re-check the `veto_pin` replay once it passes 30 trades (it was 25 trades, +Rs 9.8k skipped) |
| 2026-10-22 | Add the OI-agrees buy filter, paper-only default, via `BUY_OI_AGREES` |
| 2026-10-24 | v1 numbers: **Rs 3,000 per lot per trade; max 3 losses a day then the kill switch** |
| 2026-10-24 | "20 seconds is too long": poll every 5 s **and** react to option ticks (sub-second) |
| 2026-10-24 | Do not wire Kronos in (coin flip on NIFTY/BANKNIFTY/SENSEX 5m); do not use YouPI-PG for subscriber payments |
| 2026-10-24 | Add `x_sell_pivot_agree` as a paper-only forward lab candidate |
| 2026-10-24 | Push everything, with documents, to GitHub for the developer |

## 4. Changes made on Richard's PC that are NOT in git

`.env` is git-ignored. On 2026-10-24 these were saved through the app's own function (`config.set_feature_flag`):
`ENABLE_FUTURES_PAPER=false`, `ENABLE_STOCK_FUTURES_PAPER=false`, `ENABLE_COMMODITIES_PAPER=false`, `ENABLE_TICK_FEED=true`.
Still to add by hand **when going live**: `LIVE_INSTRUMENTS=NIFTY`. `TRADING_MODE` is `PAPER` and `ALLOW_LIVE_TRADING` is `false`.
A restart is needed for these to take effect.

## 5. Corrections to things said or written earlier

- `/api/execute` was **not** blocking the event loop (it already used a worker thread and per-instrument locks).
- The **trade brain only blocks buys if `TRADE_BRAIN_ENFORCE` is set; default is shadow** (it records its verdict, blocks nothing). The
  "29 buy signals blocked" in the 6-19 Oct decision log came from a brief enforced period on 12 Oct that was switched off on 13 Oct after it
  blocked a winning up-day. Richard's `.env` has it unset. The breakout-at-resistance pattern still has a 1-in-13 record; the lab variant
  `live_buy_no_breakout` made no real difference (-Rs 559 vs -Rs 451).
- YouPI-PG: the README points to a `LICENSE` file that does not exist and `package.json` says `"license": "Commercial"` (not "no licence").
- Index candles **do** carry volume in `memory/candles/` (an earlier note said they did not).
- The Kronos first test run was invalid (Hugging Face Hub < 2.0 leaves the model in training mode); it was stopped and re-run with `.eval()`.
- H3 in the review was rated too high at first: with a password set a global Basic gate already covers every route.

## 5b. Addendum 2026-10-26: the crypto replay bug

**Symptom:** after the server restarted on 26 Oct (it had been off since 16 Oct) the crypto journal filled with the same losing ETHUSD trade
every ~3 minutes (about 49 rows, -$3,411 of paper loss and a Telegram alert each) and three phantom positions from 18-21 Oct were left open.

**Cause:** `smc_retest_4h` and `alphatrend_4h` keep a cursor (`last_ts`) and replay every bar after it. After a 10-day outage the first scan
treated the ten missed days as live: it "filled" a limit from 21 Oct and stopped it out on 24 Oct. The exit returns without moving the
cursor, so the next scan replayed the same days and did it again. The lane's duplicate guard could not catch it because the exit id contains
the time the lane opened the position, which is new each loop. Paper-only strategies, so no real money was touched.

**Fix (`crypto/strategies/smc_retest.py`, `alphatrend_flip.py`, `crypto/lanes.py`):**
- `MAX_CATCHUP_BARS = 1`: missed bars are still replayed (structure, and managing a position that really was open) but an entry may only be
  filled on the newest closed bar. (It was first 2; a sandbox scan after the repair showed BTC taking a limit fill 5-9 hours old, so it was tightened.) A limit that filled while nobody was scanning is consumed, not taken.
- On a fill the cursor now goes to the bar *before* the fill, so the next scan cannot manage the new position against older bars that were never
  processed (a latent flaw that only multi-bar catch-ups exposed). Normal one-bar-per-scan behaviour is byte-for-byte unchanged (a recorded
  baseline of 51 events is in `tests/test_crypto_catchup.py`).
- Lane backstop `lanes._signal_is_stale`: an entry whose signal bar is more than 72 h older than the newest candle it was computed from is
  refused ("stale signal ... not entered"), for every strategy, measured against the data so replays of old data still work.
- Repair tool `python -m scripts.repair_crypto_replay` (dry run by default; `--apply` backs up, then removes the phantom rows and positions;
  refuses while the server is running). It only touches `smc_retest_4h` / `alphatrend_4h` rows whose signal bar is >72 h older than the open.
- Tests: `tests/test_crypto_catchup.py` (10), `tests/test_repair_crypto_replay.py` (6).

**To clean up after restarting on the fixed code:** stop the server, `python -m scripts.repair_crypto_replay` (read the dry run), then
`python -m scripts.repair_crypto_replay --apply`, then start the server. The strategy-ML / scorecard data recompute from the journal, so
nothing else needs resetting.

## 6. Open items

See `PRODUCT_REVIEW.md` (status table at the top) and `V1_SIMPLIFICATION_PLAN.md`. Short list: CI does not run the tests; unused heavy
dependencies; log rotation; backups off by default; confirm the option-leg watcher on the first trading day; re-run the pin and PEMA
replays as sessions accumulate; legal/SEBI track not started.
