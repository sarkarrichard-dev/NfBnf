# Where things stand (2026-10-24)

Everything is **paper trading**. Nothing sends real orders unless BOTH `TRADING_MODE=LIVE` and `ALLOW_LIVE_TRADING=true` are set
and live is armed with the phrase `ARM LIVE ORDERS`. To stop cleanly: set Paper (this disarms), close real positions, stop the server.
The journal holds paper trades only (about 180, net about -Rs 17.6k recorded); the strategy has no live-money track record yet.

## What changed this week (details: `docs/CHANGELOG_2026-10-22_to_24.md`; how it works: `docs/LIVE_PATH_AND_RISK_RULES.md`)
- **v1 risk rules (Richard):** hard stop Rs 3,000 per lot on every open trade (both lanes); live kill switch after any 3 losing trades
  in a day; `LIVE_INSTRUMENTS=NIFTY` lets only NIFTY send real orders (not yet set); open trades re-checked every 5 s.
- **Tick-driven rupee stop:** option legs of open trades are streamed on the websocket and a loss at the limit triggers the check at
  once (needs `ENABLE_TICK_FEED=true`, now on). **Not yet proven against the real feed.**
- **Fixed:** a failed broker close recorded as closed at Rs 0 (`/api/outcome`); slow calls freezing the event loop; a shared
  dashboard with no password is now read-only; a tripped kill switch no longer skips the 15:10 square-off.
- **Buy lane** keeps a buy only when the OI-flow bias agrees (`BUY_OI_AGREES`, paper-only default).
- **Parked for v1:** futures, stock-futures and commodities paper lanes are off (saved in `.env`, applies after a restart).
- **Research, not wired in:** Kronos (coin flip on NIFTY/BANKNIFTY/SENSEX 5m), PEMA + pivots (not proven; `x_sell_pivot_agree` is now a
  paper-only lab candidate).

## What the data supports
- NIFTY is the only index with a positive slice (buys +Rs 2.6k on 14 trades; sells about break-even). BANKNIFTY sells and buys lose,
  SENSEX buys lose. OI-flow direction beat the CPR/EMA read in the replay (+Rs 16.0k vs -Rs 2.5k); all samples are small.
- Crypto paper: 364 trades, +$159, carried by `ak_roxx_pro` and `cpr_trend`; the 4h limit-order lanes are paper-only (no limit-order support in the executor).
- Chronos and Kronos have no direction edge.

## Next
1. Restart the server (applies the lane/feed settings and the new rules). First trading day, paper: follow `docs/RUNBOOK.md` section 2
   (`watched_legs` on `/api/tick-feed`, `loss_stop_tick` in `memory/server.log`).
2. Collect forward paper data for `SELL_OI_FLOW`, `BUY_OI_AGREES` and `x_sell_pivot_agree`; re-check the max-pain pin replay at 30 trades.
3. Then the small NIFTY-only live trial in `docs/V1_SIMPLIFICATION_PLAN.md`. Start the SEBI conversation in parallel.
4. Open engineering items: `docs/PRODUCT_REVIEW.md` status table (CI doesn't run the tests, backups, log rotation, dependencies).

## Reminders
- `.env` and `memory/` are not in git. Back up `memory/` (the option-chain history cannot be re-downloaded).
- Tests: `python -m pytest -q` (about 6 min); `ruff check index_ai/`; `npm --prefix dashboard run build`.
- The app is headed for subscription distribution: multi-tenancy and SEBI rules apply before that.
