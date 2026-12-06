# V1 simplification plan: the smallest live path that your own data supports

Drafted 2026-10-24; **status updated at the end of that day** (see the step list in section 3). It answers the worry that there are too many strategies and checks:
v1 keeps only what the recorded evidence supports, parks the rest (still recording data), and puts every change on the
same ladder the project already uses (paper first, then small live money).

Evidence used: closed trades since 24 Sep (`trade_memory.sqlite`), the gate replays on 20 recorded sessions (23 Sep to
19 Oct), and the scan-decision log. All samples are small, which is why every step is reversible and paper-first.

---

## 1. The v1 rule set

**One market, NIFTY index options, two lanes, one lot.**

| Piece | v1 decision | Evidence |
|---|---|---|
| Instruments traded live | **NIFTY only** | NIFTY is the only index with a positive slice: buys +Rs 2.6k (14 trades), sells about break-even. BANKNIFTY sells -Rs 2.3k, BANKNIFTY buys -Rs 7.1k, SENSEX buys -Rs 5.2k. |
| Sell lane direction | **OI-flow bias** (`SELL_OI_FLOW`) | Replay +Rs 16.0k vs -Rs 2.5k for the CPR/EMA read, equal widths. Currently paper-only. |
| Sell lane checks kept | **5-min tape**, **15-min trend**, breakout, cooldown, daily cap | Tape check blocked trades that would have lost Rs 30.4k (the best check by far); 15-min trend -Rs 3.8k; breakout about neutral. |
| Sell lane checks to test loosening (paper only) | **Max-pain pin** and **low volume** | Skipped trades would have made +Rs 9.8k (25 trades) and +Rs 6.1k (14 trades). Too thin to loosen live. |
| Buy lane | NIFTY scalp buy, 25-point trail, **OI-agrees filter** (`BUY_OI_AGREES`) | Filter replay +Rs 6.0k on 20 trades vs -Rs 0.5k without it. Thin. |
| Breakout-at-resistance buys | **Left alone for now.** The trade brain would skip them, but it is shadow-only by default (`TRADE_BRAIN_ENFORCE` unset: it was enforced on 12 Oct and reverted on 13 Oct after it blocked a winning up-day). | The pattern has 1 win in 13 on record, but the lab variant `live_buy_no_breakout` made no real difference (-Rs 559 vs -Rs 451 over ~50 trades). |
| Size | **1 lot**, tighten-then-stop loss budget already in place | Keeps the risk manager's existing behaviour. |

## 2. What gets parked (kept recording, off the live path)

- **BANKNIFTY and SENSEX trading** (keep scanning and recording their option chains in paper; they feed research).
- **Futures, stock futures, commodities lanes** (`ENABLE_FUTURES_PAPER`, `ENABLE_STOCK_FUTURES_PAPER`,
  `ENABLE_COMMODITIES_PAPER` = false). Journals show 30 futures trades in 2 days at -Rs 63k and 27 commodity trades in
  3 days at +Rs 1.8k: too little to judge, and a distraction for v1.
- **Crypto** stays paper-only and is a separate decision (364 paper trades, +$159, two strategies carry it).
- **Strategy lab** stays as research; the ~40 candidates are not part of v1. Only the few under test are shown.

## 3. The steps, in order (each is small and reversible)

1. **Decide the numbers** (you). **Decided 2026-10-24:** max loss Rs 3,000 per lot per trade (hard stop on every open trade, both
   lanes); kill switch after 3 losing trades in a day (any 3, wins in between do not reset it); which also bounds the day at about
   Rs 9,000 per lot, matching the existing daily budget. Still open: who gets the Telegram alerts, review day each week.
2. **Per-index live allowlist and the two risk rules. DONE 2026-10-24 (in code; paper mode, nothing live).** Today `TRADING_MODE=LIVE` is
   global, so the only way to keep BANKNIFTY/SENSEX out of live was `ENABLE_BANKNIFTY=false`, which also stops recording their data.
   `LIVE_INSTRUMENTS=NIFTY` now lets only NIFTY send real orders; other indices keep scanning and recording, and paper mode is never
   restricted. (The first idea, journalling the others as paper trades while LIVE, was dropped: those trades would never be
   trailed or closed in LIVE mode.) Also done: the Rs 3,000-per-lot hard stop and the 3-losing-trades kill switch (and the kill switch no longer skips the 15:10 square-off, a gap
   found while documenting; see `CHANGELOG_2026-10-22_to_24.md` 2.5). To switch on,
   add `LIVE_INSTRUMENTS=NIFTY` to `.env`. Tests: `tests/test_v1_risk_rules.py`.
   Open trades are now re-priced and checked every 5 seconds (was 20); that is close to Dhan's request-rate floor. **Also built
   (2026-10-24):** with `ENABLE_TICK_FEED=true` the option legs of open trades are streamed on the live websocket and a rupee-loss
   breach in the ticks triggers the close check immediately (it only triggers; the close path and its REST re-price are unchanged;
   option ticks are kept out of the tick log; falls back to the 5-second check if the feed is off). Proven in tests with a fake
   feed; **still to be confirmed against the real Dhan feed on the first trading day (paper mode)**: that the extra
   subscriptions are accepted and the triggers show up as `loss_stop_tick` lines in the scanner log.
3. **Switch the lane flags in the running app** (Setup tab, no `.env` editing): futures / stock futures / commodities paper
   lanes off. No code. **DONE 2026-10-24** (saved with `config.set_feature_flag`; also `ENABLE_TICK_FEED=true`). Takes effect at the
   next server restart.
4. **Retire dead weight** (after archiving to git history): the lab's `ON_DEMAND` variants nobody reads, the five unused
   heavy libraries (QuantLib, mibian, backtrader, TA-Lib, matplotlib) from the core install, and the legacy
   `options_cpr` paper remnants. Pure deletion, tests prove nothing breaks.
5. **Make paper and live run the same rules.** Once `SELL_OI_FLOW` and `BUY_OI_AGREES` each have 30+ forward paper trades over
   14+ days and are no worse than the baseline, set both to `on`. Until then they stay paper-only. Retire the flag afterwards.
6. **One "why no trade today" panel** on the dashboard, fed by the decision log that already exists (about 4,900 decisions in two
   weeks, only about 80 became trades). This answers "why isn't it trading" without anyone reading code.
7. **Small live trial:** 1 lot NIFTY, your loss cap, 3 months. Pass bar (suggested): 100+ live trades, net positive after real
   costs, drawdown within your cap, zero unreconciled orders, zero silent failures. Weekly review against the scorecard.
8. **If it fails the bar,** stop and take the "sell the analytics, not the signals" route from `PRODUCT_REVIEW.md`. Do not build
   the subscriber machinery on an unproven strategy.

## 4. Risks and how each step is contained

- **Step 2 touches order routing.** Mitigation: tests for "allowlisted index sends an order", "other index never does", "absent
  setting changes nothing"; trading-safety review; goes in while still in paper mode.
- **Thin samples.** Every verdict above rests on 14-25 trades. Treat them as direction, not proof; the live trial is the proof.
- **Loosening checks later** (pin, volume) happens in paper first, using the same replay that found them.
- **Rollback:** every step is a setting or a small commit; nothing is deleted without git history.

## 5. What this does not do

It does not add strategies, change stop widths, or touch the order, exit or risk code beyond step 2. It makes the live path small
enough to reason about, and puts a clear pass/fail bar in front of real money.
