# Runbook: running, checking and (later) going live

Practical steps for whoever operates the app. Windows / PowerShell assumed (the owner's PC); on the Linux container the same
endpoints and files apply. For how the logic works see `LIVE_PATH_AND_RISK_RULES.md`. **Never paste or commit `.env`, tokens or the
contents of `memory/`.** Today the app is in **paper mode**; nothing below sends a real order until section 4 is followed deliberately.

---

## 1. Start, stop, restart

| Task | How |
|---|---|
| Start | double-click `Start Index Options AI.cmd` -> Start, or `python -m uvicorn index_ai.server:app --port 8000`; open <http://127.0.0.1:8000> |
| Stop | the launcher's Stop (frees port 8000). **Stopping the server stops every stop-loss.** Close or hedge open real positions first (section 5) |
| Restart | after any `.env` change, and after the dashboard is rebuilt (`npm --prefix dashboard run build`) |
| Share with the team | `Share on Tailnet.cmd` (Tailscale proxies to the loopback server). Without `DASHBOARD_PASSWORD` the shared view is **read-only** (403 on any change). Set a 12+ character `DASHBOARD_PASSWORD` in `.env` and restart to allow changes |
| Tests / lint before any commit | `python -m pytest -q` (about 6 min), `ruff check index_ai/`, `npm --prefix dashboard run build` |

Only one server may use a given `.env` + database: a second instance exits at once (`single_instance.py`).

---

## 2. First trading day after this change set (paper mode): verify it

Do this on the first market day after restarting. All of it is read-only.

1. **Health.** `GET /api/health` returns `ok`. The dashboard loads; the Index Options page's Data health panel is green during market hours.
2. **Live feed is on.** `GET /api/tick-feed` (or the Ticks pill, top bar): `connected: true`, `stalled: false`, `ticks` increasing,
   `subscribed` lists the three index ids. If `connected` is false, check `last_error`, the Dhan token, and that `ENABLE_TICK_FEED` is true.
3. **The option-leg watcher subscribes (new, unproven against the real feed).** Wait for a paper trade to open (or open one from the
   dashboard planner). Then `GET /api/tick-feed` should show **`watched_legs` of 1 (a buy) or 2 (a spread)** per open trade, and `ticks`
   should climb faster than before. If `watched_legs` stays 0 with an open trade, look for `stage_error ... loss_watch` in
   `memory/server.log`. If `watched_legs` is right but you suspect Dhan refused the subscription, `last_error` on the same endpoint is the
   first place; nothing breaks either way, the 5 s polling still covers the stops.
4. **The rupee stop is armed.** In `memory/server.log` search for `loss_stop_tick`. It only appears when a trade's tick loss reaches
   Rs 3,000 x lots, so it may not show on a quiet day; that is fine. A closed trade with the exit reason `Max loss per trade: ...` in the
   journal is the polled or triggered version of the same rule.
5. **Lanes.** Futures, stock-futures and commodities paper lanes should be off (Setup tab shows the flags). NIFTY / BANKNIFTY / SENSEX options
   and crypto still run in paper.
6. **Decision log.** Why the app did or did not trade (read-only):

```powershell
python -m scripts.decisions_today                         # today
python -m scripts.decisions_today 2026-10-19 --reasons    # a past session, with the most common reasons
```

7. **Strategy lab.** Dashboard Strategy Lab (or `GET /api/strategy-lab`) now lists `x_sell_pivot_agree` next to `oi_bias_spread`; both are
   `COLLECTING` until 30 trades and 14 days.
8. **Kill switch panel.** `GET /api/status` -> `kill_switch`: `today_losing_trades`, `max_consecutive_losing_trades` (=3, now "losing trades
   in a day"), `today_realized_pnl`, `max_daily_loss_rupees`. In paper it can read `triggered: true` but `active: false` (paper is never blocked).

---

## 3. Settings that matter for v1 (names only; edit `.env` or use the Setup tab where noted)

| Setting | v1 value | Notes |
|---|---|---|
| `TRADING_MODE` / `ALLOW_LIVE_TRADING` | `PAPER` / `false` | both must be changed, by hand, to go live |
| `LIVE_INSTRUMENTS` | `NIFTY` (when going live) | not in the Setup tab; edit `.env`. Unset = every index may trade live |
| `SELL_OI_FLOW`, `BUY_OI_AGREES` | `paper` (default) | `on` makes live use the same rule, only after 30+ forward paper trades each |
| `ENABLE_TICK_FEED` | `true` | required for sub-second stops; Setup tab toggle; restart |
| `TRAIL_FAST_SECONDS` | `5` | do not go below 2 (Dhan rate limit) |
| `ENABLE_FUTURES_PAPER`, `ENABLE_STOCK_FUTURES_PAPER`, `ENABLE_COMMODITIES_PAPER` | `false` | parked for v1; Setup tab |
| `TRADE_BRAIN_ENFORCE` | unset (shadow) | setting it blocks the buy lane's SKIP verdicts; was tried 12-13 Oct and reverted |
| `DASHBOARD_PASSWORD` | 12+ characters | required to share the dashboard with controls, and always in cloud mode |
| `ENABLE_S3_BACKUP`, `S3_BACKUP_BUCKET` | on, before real money | `memory/` holds data that cannot be re-downloaded |

The per-trade limit (Rs 3,000/lot), the 3-losing-trades kill switch and the Rs 9,000/lot daily budget are **hard-coded** in
`index_ai/risk_policy.py` on purpose; they are not settings.

---

## 4. Going live (do not start until the v1 pass bar is met)

The bar (`V1_SIMPLIFICATION_PLAN.md`): after the paper run, enough forward trades with the same rules, net positive after real costs.
Then, with the owner present:

1. Confirm `git status` is clean and `main` passes tests; confirm backups are on and a restore has been tried.
2. `.env`: set `DASHBOARD_PASSWORD` (12+ chars), `LIVE_INSTRUMENTS=NIFTY`, `LOTS_PER_TRADE` / the dashboard lot dial at **1**, and
   `SELL_OI_FLOW=on`, `BUY_OI_AGREES=on` only if those rules passed their own bar. Confirm Dhan static-IP whitelisting for the machine.
3. Restart. Check section 2 again, with `ENABLE_TICK_FEED=true` and a fresh Dhan token (`GET /api/auth/health`).
4. Set `TRADING_MODE=LIVE` and `ALLOW_LIVE_TRADING=true`, restart, then arm in the app by typing **`ARM LIVE ORDERS`** (`POST /api/trading/arm-live`).
   Switching to Paper always disarms.
5. First day: watch it. Telegram alerts should arrive for orders and risk events. After each close check the journal row, the exit reason
   and the broker's order book (`GET /api/reconcile`).
6. End of day: compare the journal with Dhan's own P&L; read the decision log; note anything the app refused and why.
7. Expect: BANKNIFTY / SENSEX scans log `plan_blocked ... not in LIVE_INSTRUMENTS`; that is the allowlist working, not an error.

## 5. Emergencies

| Situation | Do this |
|---|---|
| Stop new entries but keep managing open trades | the dashboard's Pause control (`POST /api/tenant/pause` with `{"paused": true}`). Exits, stops and the 15:10 square-off keep running |
| Close everything now | dashboard **Close all** (`POST /api/trades/positions/close-all`); then confirm in the Dhan app |
| Go back to paper | Setup -> mode Paper (`POST /api/trading/mode`); this disarms. Open real positions are NOT closed by this: close them first |
| Kill switch tripped (3 losing live trades, or Rs 9,000/lot lost) | nothing to do: no new entries until the next IST day; open trades still get stops and the 15:10 square-off. There is deliberately no override |
| App crashed / PC off with real positions open | open positions are unmanaged: close or hedge them in the **Dhan app** now, then restart and run `GET /api/reconcile` |
| Dhan token expired / `auth_blocked` | re-login from the dashboard's Dhan panel (or `POST /api/auth/renew-token`); the scanner resumes by itself |
| An order result is unknown | the trade is held "unconfirmed" and nothing is re-sent; check the Dhan order book, then `GET /api/reconcile` |

## 6. Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| A button returns 403 "Read-only while shared ..." | request came through Tailscale with no dashboard password set | set `DASHBOARD_PASSWORD` (12+ chars), restart; or use the app from the PC itself |
| A buy is skipped with "OI flow does not agree with this buy" | `BUY_OI_AGREES` is on for this mode and the OI read disagrees or is missing (needs two chain snapshots, newest under 10 minutes) | expected; check `GET /api/oi-signals` |
| A sell never trades on a day | the decision log shows why: usually "spot pinned near max pain" or "5m tape is DOWN/UP" | see `PRODUCT_REVIEW.md` section on blockers |
| `plan_blocked ... LIVE_INSTRUMENTS` | index not in the allowlist while LIVE | intended |
| Trades close with "Max loss per trade ..." | the Rs 3,000/lot stop did its job | review the entry that preceded it |
| No `loss_stop_tick` ever | feed off, or no trade came near the limit | normal; check `watched_legs` while a trade is open |
| `/api/tick-feed` `stalled: true` | no ticks for 90 s | it reconnects by itself; check Dhan token and network; polling still covers stops |
| The crypto journal fills with the same trade over and over (same entry time and price, a new row every few minutes) | the 2026-10-26 replay bug on an old build, or a new strategy that replays history after a long gap | stop the server, `python -m scripts.repair_crypto_replay` (dry run) then `--apply`, start the server on the fixed code; see `CHANGELOG_2026-10-22_to_24.md` 5b |
| Disk filling | `market_log.sqlite` grows fast (about 7.7 GB in 20 sessions, more with the tick feed on), `server.log` never rotates | back up, then prune old ticks (`MARKET_LOG_TICK_DAYS`); rotate the log |
| A scan or request seems to hang | a blocking call crept into an async handler | run `python -m pytest tests/test_api_hardening.py` |
| Strategy lab shows `x_sell_pivot_agree` with 0 trades | prior-day candles missing, or `CANDLE_INTERVAL_MINUTES` is not 1 | ensure `memory/candles/<INDEX>_1m` is current (the candle cache loop syncs it) |

## 7. Routine upkeep

- **Daily:** glance at the Data health panel, the kill-switch panel and the journal; Telegram alerts should be quiet.
- **Weekly:** Strategy P&L tab per (strategy, instrument); re-run the replays (below); update `STATUS.md`.
- **Every two weeks / as sessions grow:**
  - `python -m scripts.lab_pema_pivot > out.json` (PEMA / pivot candidates; see `PEMA_PIVOT_TEST.md` for the promotion rule),
  - the pin-rule replay (`strategy_lab.run(..., names=["veto_pin","veto_pin_trendday","veto_pin_rangeday"])`); decide at 30+ trades.
- **Every January:** refresh `index_ai/market_holidays.py` from the new NSE/MCX circular.
- **Before moving machines:** back up `memory/` (option-chain history cannot be re-downloaded). `ENABLE_S3_BACKUP` + `S3_BACKUP_BUCKET`.
- **After any change:** the three checks in section 1; update `CHANGELOG_*` and, if behaviour changed, `LIVE_PATH_AND_RISK_RULES.md`.
