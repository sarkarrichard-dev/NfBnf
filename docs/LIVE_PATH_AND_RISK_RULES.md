# The live path and the risk rules, step by step

How an Indian index-options trade (NIFTY / BANKNIFTY / SENSEX) goes from a market read to a closed position, which check can stop it at
each step, and which rules are in force. Written 2026-10-24 against `main` after the v1 risk-rule work; every statement below was
read from the code, and the function names are given so you can check. For the *why* behind the rules see `V1_SIMPLIFICATION_PLAN.md`
and `CHANGELOG_2026-10-22_to_24.md`; for operating it see `RUNBOOK.md`.

Everything here runs in **paper mode** by default. Real orders need BOTH `TRADING_MODE=LIVE` and `ALLOW_LIVE_TRADING=true`, and the
arming phrase `ARM LIVE ORDERS` in the app (`config.arm_live_trading`). Switching to Paper always disarms.

---

## 1. What is running

| Loop / task | Where | Cadence | Does |
|---|---|---|---|
| Per-index scan | `scanner._index_scan_loop` -> `_scan_index` | every `INDEX_SCAN_INTERVAL_SECONDS` (default 30, floor 15); stands down when the market is shut, in the square-off window, or **while the live kill switch is active** | reads the market, builds the buy and sell opportunities, applies the entry checks (section 2), runs the strategy exits |
| Combined cycle | `scanner._run_loop` | `SCAN_INTERVAL_SECONDS` = 90 | the stages, in order: market context, live order sync, pre-open brief, stale positions, trails, futures paper, reconcile, spread sampling, end-of-day report; then the **15:10 square-off** (in the window) or, if the per-index loop is switched off, the index scans |
| **Fast trail loop** | `scanner._fast_trail_loop` | every `TRAIL_FAST_SECONDS` (default **5**, floor 2; was 20) while the market is open | re-prices open trades and runs their stops (section 3) |
| Tick feed | `tick_feed.run_feed` (needs `ENABLE_TICK_FEED=true`) | continuous websocket | index ticks, plus the option legs of open trades (section 5) |
| Token renewal | `server._auto_renew_loop` | `AUTO_RENEW_POLL_SECONDS` | renews the Dhan access token |
| Candle cache sync | `server._candle_cache_loop` | every 30 min | keeps `memory/candles/` current |
| Market log | `market_log` (`ENABLE_MARKET_LOG`) | every scan | records option chains and every decision |

All of these run on one asyncio event loop in one process. Anything slow (broker, network, SQLite writes, ML) must go through
`asyncio.to_thread`; `tests/test_api_hardening.py` fails if a blocking call is added directly to an async handler.

Market hours (`market_clock.py`): session 09:15-15:30 IST; pre-open analysis from 09:00; **new entries only 09:20-15:00**; **hard
square-off from 15:10** (`SQUARE_OFF_TIME`). NSE/MCX holidays are hardcoded in `market_holidays.py` (refresh each January).

---

## 2. Entry: from a market read to an order

### Stage A: the plan (`planner.plan_instrument`)

1. Fetch 1m candles and resample: the **buy lane** reads the fast interval; the **sell lane** reads 5m for the setup and 15m for the trend
   and swing support/resistance (selling never uses 1m/3m).
2. Fetch the option chain (expiry list, nearest expiry, chain). It is recorded to `market_log.chain` in the background; one extra call
   records the next expiry. The OI summary (`options_oi.analyze_option_chain`) feeds both lanes.
3. If `SELL_OI_FLOW` allows it (`oi_flow_bias.active`), compute the OI-flow bias (`oi_flow_bias.current`): the combined OI read (walls,
   writing, PCR, max pain) of today's first vs latest snapshot of the nearest expiry. It needs two snapshots and no snapshot older than 10 min.
4. `strategy_router.evaluate_dual_opportunities` produces a **buy signal** (candlestick pattern at support/resistance, bar volume and OI
   checks: `buy_strategy.evaluate_buy_signal`) and a **sell signal** (credit spread direction from the OI-flow bias or OI walls/CPR,
   with the tape veto, 15m trend, volume and max-pain pin checks: `sell_strategy.evaluate_sell_signal`, `strategy_mode`).
5. `plan_builder.build_opportunity` picks the strikes and runs `executor.build_execution_plan`, which calls
   **`execution_safety.validate_execution_plan`**: the full gate, in this order:

| # | Check (code) | Blocks when | Reason code |
|---|---|---|---|
| 1 | no trade action | the signal is `NO_TRADE` | `no_trade` |
| 2 | entry session (`is_entry_session_timestamp`) | outside 09:20-15:00 or a holiday | `market_closed` |
| 3 | an option was selected | none found | `no_option` |
| 4 | instrument match | plan and instrument differ | `instrument_mismatch` |
| 5 | **`LIVE_INSTRUMENTS`** (LIVE mode only) | the index is not in the list | `instrument_not_live` |
| 6 | `risk.check_execution_gates` | LIVE without `ALLOW_LIVE_TRADING`; outside the entry window; **LIVE kill switch active**; lane disabled; confidence below the gate | `risk_gate` |
| 7 | strategy coherence | the router marked the setup `conflict` / `wait` | |
| 8 | action matches the option legs | iron condor needs 4 legs, spreads 2, a buy 1 | |
| 9 | quantities | the order quantity is outside the min/max lots, or a leg's quantity differs from lots x lot size | `qty_invalid`, `qty_mismatch` |
| 10 | credit economics | a spread with no positive net credit, no defined max loss, or reward/risk under the low floor (`credit_min_reward_to_risk`, 0.05); abstains when the metrics are absent | |
| 11 | cost economics | the expected edge cannot clear the round-trip cost (measured half-spread + real charges) | |
| 12 | open position | there is already an open position on this instrument **in this lane** and mode (a buy and a sell may coexist) | |
| 13 | buy liquidity | leg OI / volume floors (default 0 = off) and the contra-OI-bias skip (on by default) | |
| 14 | readiness | `premium_sell_entry_ready` / `credit_spread_entry_ready` | `premium_not_ready`, `credit_not_ready` |
| 15 | intelligent AUTO | credit action while the router says `conflict` / `wait` | `strategy_mode` |
| 16 | LIVE only: live entry allowed, and real bid/ask quotes present | broker not ready / no quotes | |

The confidence gate in (6) is `executor._min_confidence_gate`: buys use the learned gate but never below **0.60**
(`HARDCODED_RISK.min_confidence`); credit spreads use the CPR credit floor (`credit_confidence_gate`, about 0.45).

A plan that fails any of these is not an opportunity. If the signal was real but the plan was refused, the scanner logs
`plan_blocked` with the reason (so a `LIVE_INSTRUMENTS` refusal shows up as `plan_blocked ... not in LIVE_INSTRUMENTS`).

### Stage B: the scanner's entry loop (`scanner._scan_index`, after the plan)

For each allowed opportunity (the buy and the sell can both run on one index, each in its own lane slot), in this order:

| Step | Skips when | Logged as |
|---|---|---|
| entry window | `market_status` says entries are closed | `skip_entry_window` |
| pause switch | the operator paused trading (`tenant.paused`): exits keep running | `skip_paused` |
| session timestamp | not an entry session minute | `skip_entry_window` |
| open position | this index + lane already has an open trade in this mode | `skip_open_position` |
| cooldown | the same action on this index in the last `COOLDOWN_MINUTES` = 20 | `skip_cooldown` |
| **entry guard, sell lane** (`entry_guard.check`) | brain regime stands the lane down; (opt-in) index not viable; **daily trade cap** (`DAILY_TRADE_CAP_<INDEX>`: NIFTY 6, BANKNIFTY 4, SENSEX 4 per lane per mode); **re-entry cooldown** 4 min after any close; **chop lockout** (3 closes in an hour, then 45 min); no-trend regime (wide CPR and a range-bound tape) | `skip_entry_guard` with the reason |
| **entry guard, buy lane** | brain regime stands the lane down (`entry_guard.regime_blocks_lane`); then **`oi_flow_bias.buy_agrees`**: with `BUY_OI_AGREES` on for this mode, a buy needs the OI-flow bias to point the same way, and no OI read yet means no buy ("OI flow does not agree with this buy") | `skip_entry_guard` |
| trade brain | `trade_brain.assess_live` says SKIP **and** `TRADE_BRAIN_ENFORCE` covers this lane. **Default is shadow: it records the verdict on the trade and blocks nothing.** | `skip_brain` |

Then `executor.execute_plan` runs on a worker thread: it re-validates the plan (the gate above, again, under the **per-instrument
execution lock** so two entries cannot be placed at once for one index), and if the mode is LIVE and `dhan_orders.live_orders_enabled`
it places the real orders (`place_live_entry_orders`; correlation ids; a lost broker reply is held as *unconfirmed* and never re-sent;
partly filled spreads raise an alert; `reconcile.py` repairs drift between the broker and the journal). Either way the trade is
journalled (`learning.record_trade`) as `PAPER_RECORDED`, `LIVE_SENT`, `LIVE_TRADED`, and so on, and a paper sell also opens a
wider-stop shadow (`sell_shadow`) for the stop research. The outcome is logged as `executed` or `execute_blocked`.

**Position size:** `trade_lots.get_lots_per_trade` (default 1, set from the dashboard). `risk_manager.india_lots` drops every new India
trade to **1 lot once half the daily loss budget is gone** (`TIGHTENED`); at the whole budget (`STOPPED`) there are no new entries.

**Every scan decision is recorded** in `market_log.decisions` (events `no_trade`, `plan_blocked`, `skip_*`, `executed`,
`execute_blocked`, with the reason): this is how "why isn't it trading" is answered. Roughly 98% of decisions end in no trade, mostly
"no candlestick pattern at support/resistance" on the buy side and "spot pinned near max pain" on the sell side.

---

## 3. Exit: what manages an open trade

### What triggers a check

1. **The fast loop**, every `TRAIL_FAST_SECONDS` (5 s) while the market is open (`_fast_trail_loop` -> `_check_trails`).
2. **An index tick that crosses a trail stop** (needs `ENABLE_TICK_FEED=true`): `on_index_tick` -> `_trigger_tick_check`.
3. **An option-leg tick whose loss reaches the rupee limit** (same feed): `_on_leg_tick` -> `_trigger_tick_check` (section 5).
4. The full scan cycle (also refreshes Supertrend and the strategy exits), the 15:10 square-off, stale-open cleanup, and the manual Close
   / Close-all buttons.

`_check_trails` holds **`scanner._trail_lock`** so the fast loop, the tick trigger and the manual `/api/trades/check-trails` endpoint can
never both decide to close the same position. `_check_trails_locked` then: loads the open trades for the active mode; refreshes the
option-leg watch (section 5); fetches one index price per index with open trades; makes **one batched LTP request per exchange segment**
for all open legs (`mtm._build_ltp_cache`); attaches the mark-to-market (`mtm.enrich_open_trade_mtm` -> `option["mtm_pnl"]`); and
evaluates each trade.

### The exit rules (any one closes the trade; code in `trailing.py` and `strategies/credit_spread.py`)

**Buy lane** (`trailing.evaluate_open_trade`):
1. **Rupee hard stop** (`trailing.max_loss_exit`): mark-to-market loss reaches **Rs 3,000 x the trade's lots**. New 2026-10-24.
2. The 1:1 **index-point trail**: the stop starts a fixed number of index points from entry and moves with the index
   (NIFTY 25 / BANKNIFTY 82 / SENSEX 120; `instruments._buy_scalp_trail`; no wide initial stop, no arming).
3. The rupee **profit-giveback trail** (`profit_trail`): a fallback that locks profit if a trade gives a lot of it back.
4. The Supertrend backstop is **off for buys** (since 2026-09-28).

**Sell lane, credit spreads** (`credit_spread.evaluate_credit_open_trade`):
1. The 1:1 **index-point trail** (`SELL_TRAIL_POINTS`: NIFTY 60 / BANKNIFTY 150 / SENSEX 195; widened 1.5x on 2026-10-17 after replays).
2. **Rupee hard stop, Rs 3,000 x lots** (`max_loss_exit`). New 2026-10-24: before this, a spread only stopped at its *defined* max loss
   (width minus credit, times quantity), which is often more than Rs 3,000.
3. The spread's defined **max loss**, and (only when the index trail is not running) the stop-loss %, profit target and profit trail.
4. **Short-strike breach** (index through the short strike).
5. **Supertrend** stop.

`position_exits.strategy_exit_reason` (a CPR/EMA flip or an opposing new signal) is **skipped** for index-trailed credit spreads: the
entry signal was the thesis and the trail owns the exit. Everything else closes at the **15:10 square-off** (`is_mandatory_square_off_due`).

### Closing (`exit.close_open_trade`)

Serialized per trade id (so a manual Close racing the sweep cannot send two real orders). For a still-working entry it first cancels the
pending entry and exits only if it actually filled. A LIVE exit is an **opposite MARKET order**; a paper exit is a journal entry at the
estimated price. The realised P&L, exit reason and exit price are journalled, then the learning/ML/notification hooks run (a failure
there is swallowed and can never undo the close; see `PRODUCT_REVIEW.md` M1 on making those failures visible).

**Consequence worth knowing:** because exits are market orders and checks are 5 s apart (or tick-triggered), the Rs 3,000 stop is a
**trigger, not a guaranteed ceiling**. A fast move can fill beyond it.

---

## 4. The rules in force

| Rule | Value | Applies | Defined in |
|---|---|---|---|
| Hard stop per open trade | **Rs 3,000 per lot x the trade's lots** (lots = quantity / lot size) | paper and live, both lanes | `risk_policy.HardcodedRiskPolicy.max_loss_per_trade_rupees`; `trailing.max_loss_exit` / `trade_loss_limit` |
| Kill switch, count | **3 losing live trades in a day** (wins in between do not reset it; was "3 in a row") | LIVE only | `risk.kill_switch_state`, `learning.today_live_losing_trades` |
| Kill switch, money | realised live loss reaches **Rs 9,000 x lots** | LIVE only | `risk_policy.DAILY_LOSS_RUPEES_PER_LOT` |
| Shared budget | India live P&L + crypto live P&L (USD x `CRYPTO_USDINR`) against Rs 9,000 x lots: **TIGHTENED** at half (new India trades become 1 lot), **STOPPED** at the whole (no new entries, India or crypto) | LIVE | `risk_manager.account_day` |
| What a tripped kill switch does | refuses **new entries** (gate 6, and both scan loops stop scanning); open trades keep being managed: stops by the fast trail loop, 15:10 square-off by `_exits_while_entries_are_off`. Resets at the next IST day. | LIVE | `risk.check_execution_gates`, `scanner._run_loop` |
| Live instruments | `LIVE_INSTRUMENTS=NIFTY`: only listed indices send real orders; others keep scanning and recording. Unset = all. Paper is never restricted. | LIVE | `risk_policy.live_instruments`, gate 5 |
| Confidence | buys >= 0.60, credit spreads >= the CPR credit floor (about 0.45) | both | `executor._min_confidence_gate` |
| Daily trade cap | NIFTY 6, BANKNIFTY 4, SENSEX 4 per lane per mode | both | `entry_guard.daily_cap` |
| Cooldowns | same action on the same index: 20 min; any close: 4 min re-entry; 3 closes in an hour: 45 min lockout | both | `scanner.COOLDOWN_MINUTES`, `entry_guard` |
| Windows | entries 09:20-15:00, square-off 15:10 | both | `market_clock` |

The Rs 3,000 per lot and 3 losing trades together keep a one-lot day at about Rs 9,000, which is the same as the daily budget.
The per-trade limit, the loss count and the daily budget are deliberately **hard-coded in `risk_policy.py`**, not dashboard settings.

---

## 5. Tick-driven stops (needs `ENABLE_TICK_FEED=true`)

Two kinds of tick can start an immediate check; neither closes anything by itself.

**Index ticks** (`scanner.on_index_tick`): each open trade's 1:1 trail is mirrored in `_tick_stops`; a tick that crosses it records the
crossing price and triggers `_check_trails`, which closes through the normal path at the crossing price.

**Option-leg ticks** (new 2026-10-24):
- Every check, `scanner._refresh_loss_watch` rebuilds the watch from the open trades: for each leg (a buy has one, a spread two) it keeps the
  Dhan segment code, security id, side (+1 buy / -1 sell), entry price (`entry_ltp`, else `ltp`) and quantity, plus the trade's rupee limit
  (`trade_loss_limit`). A trade with any missing price data is skipped, never guessed. It then calls `tick_feed.request_subscribe`.
- `tick_feed` keeps the requested legs in `_wanted`, subscribes them on connect, while connected (the next packet drains the queue,
  `_drain_subscriptions`) and after any reconnect, and **keeps them out of the tick log** (`is_watched`) so option ticks never reach SQLite.
- `scanner._on_leg_tick` stores the last traded price per leg. When every leg of a trade has a price it works out
  `loss = -sum(side x (price - entry) x quantity)` (the same arithmetic as the REST mark-to-market). If the loss reaches the limit it logs
  `loss_stop_tick` and calls `_trigger_tick_check`, **at most once per trade per `LOSS_TICK_COOLDOWN_S` = 3 s**.
- The triggered check re-prices over REST and closes through the usual path **only if the REST mark-to-market confirms**. So a stray tick
  costs one extra check, never an unconfirmed close. The cost of that safety: a loss that bounces back before the REST price is read does
  not close.
- If the feed is off or refuses the subscriptions, nothing breaks: the 5 s fast loop still applies.
- Observability: `GET /api/tick-feed` (connected, stalled, seconds since the last tick, reconnects, last error, **`watched_legs`**), the
  `loss_stop_tick` line in `memory/server.log`, and the Ticks pill in the dashboard.
- **Not yet proven against the real Dhan feed** (written with the market closed; tested with a fake feed, see section 8).

---

## 6. Paper vs live: where behaviour differs on purpose

| Thing | Paper | Live |
|---|---|---|
| Sell direction from OI flow (`SELL_OI_FLOW`) | on by default (`paper`) | off unless set to `on` |
| Buy needs OI-flow agreement (`BUY_OI_AGREES`) | on by default (`paper`) | off unless set to `on` |
| `LIVE_INSTRUMENTS` | ignored | enforced |
| Kill switch (3 losing trades / Rs 9,000) | never blocks | blocks new entries |
| Rs 3,000 hard stop | applies | applies |
| Sell shadow trades (`sell_shadow`) | opened for each paper sell | not opened |
| Orders | journal only | real Dhan orders |

Setting `SELL_OI_FLOW=on` / `BUY_OI_AGREES=on` is the step that makes live use the same rules; the plan is to do that only after 30+
forward paper trades per rule (see `V1_SIMPLIFICATION_PLAN.md`).

---

## 7. Failure behaviour

| Situation | What happens |
|---|---|
| Dhan does not answer an order | the trade is held *unconfirmed*; nothing is re-sent; an alert goes out; `reconcile` checks it next scan |
| Option price fetch fails for an open trade | no `mtm_pnl` this check, so no rupee-stop verdict; the index trail and the 15:10 square-off still apply; the next check retries |
| Tick feed down or stalled (90 s silence) | reconnects with backoff and re-subscribes the legs; meanwhile the 5 s fast loop covers the stops |
| Server restarts with open trades | they are in the journal; trails and stops resume on the next check |
| Alert/notification fails | logged only; it must never break an order or a close |
| `ADMIN_API_SECRET` / `DASHBOARD_PASSWORD` unset | local use works; remote changes from a non-local Host or Tailscale header get 403 (`Read-only while shared ...`) |
| **Kill switch trips with positions open** | new entries stop (the per-index loop stops scanning, the combined cycle pauses), but the **fast trail loop keeps running the stops**, and since 2026-10-24 the paused cycle still syncs live orders, closes leftover positions and **squares off at 15:10** (`scanner._exits_while_entries_are_off`). Before that fix the 15:10 square-off lived only in the skipped cycle, so a trade open when the switch tripped would not have been squared off, and a short spread leg is `MARGIN`, which the broker does not auto-close. Resets next IST day. |

---

## 8. Tests that pin this down

| File | Proves |
|---|---|
| `tests/test_v1_risk_rules.py` | the Rs 3,000 stop (both lanes, lot scaling, no-MTM case), the losing-trade count, `LIVE_INSTRUMENTS` parsing and gate, the 5 s interval |
| `tests/test_option_tick_stop.py` | leg subscription (connect, mid-session, reconnect), option ticks kept out of the log, the trigger maths for buys and spreads, the cooldown, `watched_legs` |
| `tests/test_risk.py` | kill switch semantics (loss budget, lots scaling, losing-trade count, paper never blocks) |
| `tests/test_kill_switch_exits.py` | with the switch tripped the main loop still squares off at 15:10, syncs live orders and cleans leftovers, enters nothing, and survives an error there |
| `tests/test_api_hardening.py` | `/api/outcome` never records a failed close, no handler blocks the loop (heartbeat test + code scan), the read-only guard, admin-secret comparison |
| `tests/test_oi_flow_bias.py` | the OI-flow read and `buy_agrees` |
| `tests/test_strategy_lab.py`, `tests/test_lab_pema_pivot.py` | the lab replay, the pivot read and `x_sell_pivot_agree`, no look-ahead in the PEMA/pivot features |
| `tests/test_tick_feed.py`, `tests/test_index_scan_loop.py`, `tests/test_exit_credit.py`, `tests/test_order_cancel_race.py` | the feed under drops, the scan loop, credit exits, double-close protection |

Run them all with `python -m pytest -q` (about 5-6 minutes, 1,166+ tests) and `ruff check index_ai/`.

## 9. Known limits and open items

- The Rs 3,000 stop is a trigger, not a ceiling (market exits, 5 s / tick-triggered checks). A gap can cost more.
- The option-leg watcher is untested against the real feed: confirm on the first trading day (`RUNBOOK.md`).
- The loss count is by the trade's *opening* IST date (`created_at`); acceptable because positions are intraday and squared off at 15:10.
- Paper and live deliberately differ for `SELL_OI_FLOW` / `BUY_OI_AGREES` until those are switched to `on`.
- Each scan of a non-listed index in LIVE mode writes a `plan_blocked` decision row; harmless, but it is the loudest line in the decision log.
- Findings still open from `PRODUCT_REVIEW.md`: CI does not run the tests, unused heavy dependencies, log rotation, backups off by default.
