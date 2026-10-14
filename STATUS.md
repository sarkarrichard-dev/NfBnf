# Where things stand (2026-10-14)

Paused by Richard. Everything below is paper trading; nothing sends real orders unless BOTH `TRADING_MODE=LIVE` and
`ALLOW_LIVE_TRADING=true` are set and live is armed with the phrase `ARM LIVE ORDERS`. To stop cleanly: set Paper, stop the server.

## What the data supports
- NIFTY credit selling was net positive after the cost-model fix (+Rs 1,016 over 9 trades, 2026-09-24) -- thin, re-check
  `strategy_performance.strategy_scorecard()` before trusting it. BANKNIFTY/SENSEX sells are weaker.
- Everything else tested net-negative after real costs (see `crypto/strategies/RESULTS.md`, `memory/strategy-findings.md`).
- 2026-10-14 re-test with limit orders on 4h candles: SMC break + retest (+$13.95/trade, 91 trades) and AlphaTrend mult 4
  with a 4% stop (+$39/trade, 65 trades) came out positive. Marginal, about 24 settings tried, no fill-queue model.
  Wired as paper-only lanes `smc_retest_4h`, `alphatrend_4h`; judge after ~30 trades each. Chronos has no direction edge.

## If picked up again
- Restart the server to load the new lanes. Dashboard: `npm --prefix dashboard run build`.
- Tests: `python -m pytest -q` (~8 min). Last full run was not repeated after the 4h lanes; the crypto subset passes.
- The 4h lanes cannot go live: the executor has no limit-order support (`crypto/lanes.py` `PAPER_ONLY`).
- Open threads: buy-lane breakout rule rests on one trend day; sell-stop shadows need ~40 pairs; copy
  `../backups/algo-bnf-2026-10-08.bundle` off this disk; local commits since Oct 8 are unpushed (push to a new branch, not `main`).
- The app is headed for subscription distribution: multi-tenancy and SEBI rules apply before that.
