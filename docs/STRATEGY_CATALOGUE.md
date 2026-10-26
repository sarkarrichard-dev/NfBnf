# Strategy catalogue: every strategy in the project

One place that lists every strategy, signal and research candidate in Algo BNF / QuantHawk: what it does, how it decides, where the code is,
whether it is switched on, whether it can ever send a real order, and how it has performed. Written 2026-10-26 from the code (module docstrings
and rules were read, not recalled); results are a **dated snapshot** and go stale, so section 8 says how to recompute them.

How a trade then flows through gates and exits is in `LIVE_PATH_AND_RISK_RULES.md`. Why the project is shaped this way, and what to do next, is in
`PRODUCT_REVIEW.md` and `V1_SIMPLIFICATION_PLAN.md`.

## 0. Status words used below

| Word | Meaning |
|---|---|
| **LIVE-CAPABLE** | can send real orders once the owner arms live (two locks plus the typed phrase); paper until then |
| **PAPER** | runs and journals paper trades; has no path to an order |
| **PAPER-ONLY** | cannot ever go live, by design (for example it needs limit orders the executor cannot send) |
| **LAB** | replayed on recorded option chains by the strategy lab; never places anything |
| **DORMANT** | built and tested, switched off by default |
| **BACKTEST-ONLY** | script or module for research; not wired to any loop |
| **RETIRED** | tested, rejected, deleted or left as history; do not rebuild without new evidence |

Everything is **paper today**. "LIVE-CAPABLE" describes the code path, not what is armed.

---

## 1. At a glance

| # | Strategy | Market | Timeframe | Direction logic | Status (default) | Can go live? |
|---|---|---|---|---|---|---|
| 1 | **Index option BUY lane** (`buy_strategy`) | NIFTY / BANKNIFTY / SENSEX options | fast candle (1m default) | candlestick pattern at support/resistance | PAPER (on) | yes (India live lane) |
| 2 | **Index option SELL lane** (`sell_strategy`) | same | 5m setup, 15m trend | OI-flow bias, else OI walls + max pain, else CPR/EMA | PAPER (on) | yes |
| 3 | Index futures (directional) | NIFTY / BANKNIFTY / SENSEX futures | 15m trend, 5m entry | CPR bias + EMA + Supertrend agree | PAPER, **switched off 2026-10-24** | no order path |
| 4 | Stock futures | 20 NSE F&O stocks | same engine | same | PAPER, **switched off 2026-10-24** | no order path |
| 5 | Commodities | MCX crude / gas / gold / silver minis | same engine | same | PAPER, **switched off 2026-10-24** | no order path |
| 6 | `ny_n_break` ("6 PM") | crypto (BTC, ETH) | 5m / 15m | EMA25 + VWAP bias, swing re-break | PAPER (on) | yes, if it clears the bar |
| 7 | `ichimoku` | crypto | 1h | Tenkan/Kijun cross with cloud | PAPER (on) | yes, if it clears the bar |
| 8 | `ak_roxx_pro` | crypto | 1h in practice | 8-condition confluence | PAPER (on) | yes, if it clears the bar |
| 9 | `cpr_trend` | crypto | 5m / 15m | the futures engine, on crypto | PAPER (on) | yes, if it clears the bar |
| 10 | `rsi_adx_trend` | crypto (BTC, ETH, SOL) | 1h | RSI + EMA cross, ADX trend filter | PAPER (on) | yes, if it clears the bar |
| 11 | `smc_retest_4h` | crypto | 4h | swing break, limit retest | PAPER-ONLY (on) | **never** |
| 12 | `alphatrend_4h` | crypto | 4h | AlphaTrend flip, limit entry | PAPER-ONLY (on) | **never** |
| 13 | `btc_daily_straddle` | BTC options | daily | sell ATM straddle each evening | PAPER (enabled in the owner's `.env`) | no (single-leg perp orders only) |
| 14 | `btc_us_skip_strangle` | BTC options | nightly | sell 1.8x-range strangle after 22:45 IST | PAPER (enabled in the owner's `.env`) | no |
| 15 | `bb_reversal`, `ema_jaguar`, `vp_edge` | crypto | 5m / 5m / 15m | Bollinger W/M; EMA 13/34 cross; value-area fade | DORMANT (flag off) | n/a |
| 16 | `tma_phoenix` | crypto | 5m | SMMA ribbon + engulfing / 3-line strike | BACKTEST-ONLY | no |
| 17 | `options_cpr` (CPR breakout, PEMA pullback) | index options | 1m / 5m | CPR breakout; PEMA pullback | BACKTEST-ONLY (paper lane retired 2026-09-09) | no |
| 18 | **Strategy lab**: 39 candidates (11 shown by default) | index options, recorded chain | 5m / chain snapshots | many (section 6) | LAB | no, by construction |

Counting rule: the **live engine** is rows 1 and 2 only. Everything else is research, a paper side-lane, or the crypto section (its own broker and journals).

---

## 2. Index options: the live engine (rows 1 and 2)

Code path: `scanner._scan_index` -> `planner.plan_instrument` -> `strategy_router.evaluate_dual_opportunities` -> `strategies/buy_strategy.py` and
`strategies/sell_strategy.py` -> `plan_builder` -> `executor.execute_plan`. Buy and sell run **independently** on each index (one open position per
index **per lane**), so an index can hold one buy and one sell at once. The two strategies do not share a signal.

### 2.1 Buy lane: "long premium, candlestick at support/resistance"

**Idea:** a quick directional scalp. Buy the call or put when a recognisable candle pattern prints at a support or resistance level and the move
is supported by volume.

| Piece | Rule | Code |
|---|---|---|
| Timeframe | the fast candle interval (`CANDLE_INTERVAL_MINUTES`, default 1m) | `planner` |
| Support / resistance | the **option chain's OI walls** (max put-OI strike = support, max call-OI strike = resistance) when the chain gives a clean read, else the recent candle range | `options_oi.oi_walls`, `candlestick_sr.swing_levels` |
| Patterns | `bullish_engulfing`, `bearish_engulfing`, `hammer`, `shooting_star`, `breakout_resistance`, `breakdown_support`, `trend_pullback_long`, `trend_pullback_short` | `candlestick_patterns.detect_candlestick_setup` |
| Breakout look-back / confirmation | 20 bars; 2 confirming closes | `strategy_params.breakout_lookback`, `entry_confirmation_bars` |
| Volume gate | last bar volume >= 0.85x the 20-bar average, else "Buy setup skipped" | `bar_volume.volume_confirms` |
| Supertrend alignment | long needs Supertrend up, short needs it down (`require_supertrend_align`, default on) | `supertrend.py` |
| Breakout on a sideways day | a breakout pattern is vetoed when the CPR reads SIDEWAYS (added 2026-09-16 after a bad breakout loss) | `buy_strategy` |
| Optional blocks (default **off**, can be switched on) | no buy against the CPR day bias or on a sideways CPR day (`BUY_BLOCK_CONTRA_CPR`); no buy within 0.10% of price of the opposing OI wall (`BUY_BLOCK_INTO_OI_WALL`) | `strategy_params` |
| Extra gate added 2026-10-23 | `BUY_OI_AGREES`: the OI-flow bias must point the same way (paper only by default) | `oi_flow_bias.buy_agrees` |
| Confidence | base 0.58; 0.68 for an engulfing; 0.72 for a breakout/breakdown; +0.04 when the intraday trend agrees (cap 0.78); -0.05 when the 9/21 EMA disagrees (floor 0.55) | `buy_strategy` |
| Execution floor | buys need >= **0.60** (`HARDCODED_RISK.min_confidence`), so a plain 0.58 pattern only trades when something raises it (an engulfing, a breakout, or an agreeing trend) | `executor._min_confidence_gate` |
| Strike | chosen by delta: target 0.35-0.55 (`buy_use_greeks_strike_selection`), at least 1,000 OI and 200 volume; contra-OI-bias skip on by default | `options_oi`, `execution_safety.validate_buy_liquidity` |
| Exit | the 1:1 index-point trail (NIFTY 25 / BANKNIFTY 82 / SENSEX 120), the Rs 3,000-per-lot hard stop, 15:10 square-off | `instruments._buy_scalp_trail`, `trailing.py` |

**Known weak spots:** the "breakout at resistance" buy has a 1-in-13 record on the journal (the trade brain would skip it, but it is shadow-only by
default); BANKNIFTY and SENSEX buys lose money; only NIFTY buys are positive (section 8).

### 2.2 Sell lane: "directional credit spread"

**Idea:** sell a **two-leg** credit spread in the direction the market is leaning. The sell lane emits only `SELL_BULL_PUT_SPREAD` and
`SELL_BEAR_CALL_SPREAD`: no iron condors, no naked legs (owner rule, 2026-09-10). Selling uses 5m for the setup and 15m for trend and swing levels,
never 1m or 3m.

**Where the direction comes from (first match wins):**

| Priority | Source | Rule |
|---|---|---|
| 1 | **OI-flow bias** (`SELL_OI_FLOW`; `paper` by default = used when not LIVE) | compare today's first recorded option-chain snapshot with the newest; four things vote (support/resistance walls moving, put-vs-call writing near spot, put/call OI ratio, max pain late on expiry day); two or more the same way = BULLISH or BEARISH. BULLISH sells a bull put, BEARISH a bear call, NEUTRAL sits out. `oi_flow_bias.py`, `oi_signals.py` |
| 2 | **OI walls + max pain** (`sell_oi_primary`, default on) | `oi_credit.decide`: lean toward the nearer wall (sell a bull put when closer to the put wall, a bear call when closer to the call wall). **No OI direction, so the caller falls back to priority 3** when: spot is within 0.15% of a wall, walls are crossed or missing, spot is dead-centre with no max-pain tilt (needs 0.40% of pull), or max pain pulls against the lean. **Hard veto, no fallback,** when spot is within 0.20% of max pain ("pinned") |
| 3 | **CPR + EMA read** (`pick_auto_credit`, mode names `cpr_trend`, `cpr_sideways`, `ema_cross`, `conflict`, `wait`) | used when the chain is down or the OI has no direction; CPR width/day bias, 5m EMA 9/21 cross and alignment, 5m volume, a trend override |

**Checks applied to every path** (these are the "entry checks" counted in `PRODUCT_REVIEW.md`):

| Check | Rule | Blocked as |
|---|---|---|
| 5m tape veto | never sell a bull put while the 5m tape is DOWN, or a bear call while it is UP (`intraday_candle_trend`, 15-bar look-back) | `conflict` ("OI sell blocked" / "OI flow sell blocked") |
| Holding breakout veto | do not fight a breakout that is still holding: price beyond the prior ~21-bar range (last 3 bars excluded) | `wait` ("Sell vetoed") |
| 15m trend / swing veto (`sell_require_trend15`, default on) | the 15m trend must not oppose, price must not have broken the 15m swing low (for a bull put) or high (bear call); "too early in the session for a confirmed 15m" also blocks | `wait` |
| Volume gate | 5m bar volume >= 0.85x its 20-bar average | `wait` ("wait for participation") |
| Confidence | floor `credit_confidence_gate` 0.45; raised for `ema_cross` (0.60), `cpr_sideways` (0.62), `cpr_trend` (0.59), wide+sideways CPR (0.64), narrow+trending (0.62), virgin CPR (+0.04), volume >= 1.2x (+0.03) | `risk_gate` |
| Brain regime | the market-regime classifier can stand the lane down (QUIET stands both down, HIGH_VOL allows selling on a tighter stop) | `entry_guard.regime_blocks_lane` |
| Entry guard | daily cap (NIFTY 6, BANKNIFTY 4, SENSEX 4), 4-minute re-entry cooldown, chop lockout, no-trend regime | `entry_guard.check` |

**Structure:** short strike = ATM +/- 2 strikes (`credit_short_strike_steps`); hedge strike picked inside a per-index premium band, else 2 strikes
further out (`credit_wing_strikes`); 1 lot x the lots dial; `option_structures.build_bull_put_spread` / `build_bear_call_spread`. Cost gates: net
credit must be positive and clear the measured round-trip cost (`validate_credit_economics`, `validate_cost_economics`, minimum edge 1.5x cost).

**Exit:** the 1:1 index-point trail (NIFTY 60 / BANKNIFTY 150 / SENSEX 195, widened 1.5x on 2026-10-17), the Rs 3,000-per-lot hard stop, the spread's
defined max loss, a short-strike breach, Supertrend, 15:10 square-off. A CPR/EMA flip does **not** close an index-trailed spread.

**Known weak spots:** about 60% of sell-lane "no trade" scans are "spot pinned near max pain" (priority 2 hard veto); that rule may be costing money
(replay: skipped trades would have made +Rs 9.8k on 25 trades, too thin to loosen); BANKNIFTY sells are the weakest (section 8).

### 2.3 Building blocks (used by both lanes; not strategies on their own)

| Module | What it provides |
|---|---|
| `cpr_regime.py` | CPR width class (narrow < 0.35%, wide > 0.75%), virgin CPR, day bias TRENDING_BULL / TRENDING_BEAR / SIDEWAYS |
| `pivot_points.py` | classic pivots (PP, R1-R3, S1-S3) used as take-profit *references* (`option["pivot_target"]`), never stops |
| `candlestick_sr.py`, `candlestick_patterns.py` | swing S/R, `intraday_candle_trend` (HH/HL vs LH/LL), the pattern list above |
| `breakout.py` | break of resistance / support with confirmation closes |
| `ema_cross.py`, `supertrend.py`, `bar_volume.py` | EMA 9/21 alignment and crossover, ATR Supertrend, volume vs average |
| `ichimoku.py` | an optional cloud-re-entry **exit** for buys; `EXIT_BUY_ON_CLOUD_REENTRY` is off and unvalidated |
| `oi_signals.py`, `oi_flow_bias.py`, `options_oi.py`, `oi_credit.py` | OI reading: walls, writing, PCR, max pain, and the live OI-flow bias |
| `option_structures.py`, `credit_spread.py` | spread construction, mark-to-market, exits, `SELL_TRAIL_POINTS` |
| `premium_sell.py` | naked ATM short-option structure: built, **not used** (the sell lane emits only the two spreads) |
| `strategy_mode.py`, `strategy_router.py` | AUTO mode selection and the independent buy / sell routing |
| `strategy_params.py` | every tunable above, with environment overrides and the confidence-ladder tuning rules |
| `trade_brain.py`, `brain/` | a plain TAKE / SKIP read stamped on each trade; **shadow-only unless `TRADE_BRAIN_ENFORCE` is set** (it was enforced 12 Oct and reverted 13 Oct); an ML win-probability gate (`ENABLE_BRAIN_GATE`) also exists |

---

## 3. Futures, stock futures, commodities (rows 3-5; paper, switched off 2026-10-24)

One shared engine, `index_ai/strategies/futures/engine.py`:

| Piece | Rule |
|---|---|
| Trend (15m bars) | long only when CPR bias, EMA 9/21 and Supertrend (10, 3) all agree up; short only when all three agree down; otherwise flat |
| Entry (5m bars) | in the trend direction, on a reclaim of the 5m EMA(9) that is not extended more than 0.30% from it; no new entries after 15:00 (index) |
| Exit (dataclass defaults in `futures/config.py`; per-instrument values may differ) | 15m trend flips, a 40-point initial stop, a trail that arms at +30 points then trails 22, a tighter phase-2 trail (8 points) after +90, a 120-point daily stop per instrument, square-off |

- **Index futures** (`futures/paper.py`, `ENABLE_FUTURES_PAPER`): NIFTY, BANKNIFTY, SENSEX. **Stock futures** (`ENABLE_STOCK_FUTURES_PAPER`): the ~20 most
  liquid NSE single-stock futures (`stock_universe.py`, security ids cached by `scripts/fetch_stock_universe.py`).
- **Commodities** (`commodities/`, `ENABLE_COMMODITIES_PAPER`): the same signal on MCX minis (`CRUDEOILM`, `NATGASMINI`, `GOLDM`, `SILVERMIC`), 09:00-23:30 IST,
  percent-of-price risk, MCX charges. Front contracts roll monthly (`scripts/fetch_commodity_universe.py`).
- None of these can send an order. All three flags were switched **off** on 2026-10-24 to keep v1 small (they still work if switched back on).
- Evidence is too thin to judge: futures 30 trades over 2 days (net -Rs 63,178); commodities 27 trades over 3 days (+Rs 1,780).
- Rejected on these markets: the prior-day-range failed-breakout reversal (net negative everywhere, **deleted, do not rebuild**) and a liquidity-sweep + OI
  + volume-profile version (500 days, 48 trades, -Rs 17,261; `commodities/README.md`).

---

## 4. Crypto section (rows 6-16): Delta Exchange India, paper by default

Own broker, own keys, own journals (`memory/crypto_*`), own scan task; separate from the Indian code. Read `crypto/README.md` for the layout (parts of it
are older than this document; see section 9).

### 4.1 How the crypto lane works

| Piece | Rule |
|---|---|
| Entry window | **16:00-06:00 IST** (`CRYPTO_SESSION_START/END`); open positions are managed around the clock, only new entries are gated |
| Coins | active set `BTCUSD, ETHUSD, SOLUSD, XRPUSD, BNBUSD, DOGEUSD` (`CRYPTO_SYMBOLS`); allowlist also has TRXUSD, ADAUSD; gold tokens removed 2026-09-25. `ny_n_break` is limited to BTC/ETH and `rsi_adx_trend` to BTC/ETH/SOL (`lanes._STRATEGY_SYMBOLS`) |
| Sizing | paper bankroll $2,000 (`CRYPTO_PAPER_BANKROLL`); 20x leverage (`CRYPTO_LEVERAGE`); whole contracts, 90% wallet guard (`sizing.py`) |
| Caps | 2 open per strategy, 2 per coin (`CRYPTO_MAX_CONCURRENT`, `CRYPTO_MAX_OPEN_PER_COIN`); each strategy trades its own isolated book |
| Trailing stop | by default a fixed **1.6% of entry price, 1:1** (`CRYPTO_POINT_TRAIL_PCT`); the older P&L-% version (-24% stop at 20x, ratchet 10%, take-profit floor at 45%, 6% peak trail) is used when the point trail is 0 (`strategies/trailing.py`) |
| Hold limit | positions are force-closed after 1 UTC-day boundary (`CRYPTO_MAX_HOLD_DAYS`; the 4h strategies allow 20 and 60 days) |
| Costs | Delta fees + GST + the measured half-spread; limit entries / target fills cost maker fees with no slippage, stops cost taker + slippage (`charges.py`) |
| Kill switch (live) | $50 realised loss a day or 3 consecutive live losses (`crypto/executor.py`), plus the shared India + crypto budget (`risk_manager.py`) |
| Going live | its own two locks (`CRYPTO_TRADING_MODE=LIVE` + `CRYPTO_ALLOW_LIVE=true`) and the phrase `ARM CRYPTO LIVE`. Even when armed, only (strategy, coin) pairs that cleared the bar go live: the strategy has >= 30 trades over >= 14 days and is net positive, **and** that coin is net positive over >= 5 trades (`strategy_performance.crypto_live_pairs`). Everything else keeps paper-trading |
| ML gate | `CRYPTO_ML_GATE`, off by default; only filters once the model has "earned" it |
| Safety against old signals | strategies that replay history may only enter on the newest closed bar, and the lane refuses an entry older than 72 hours than its data (added 2026-10-26 after the replay incident, `CHANGELOG_2026-10-22_to_24.md` 5b) |

### 4.2 The strategies

**`ny_n_break`, the "6 PM" strategy** (`crypto/strategies/ny_n_break.py`, from `ny_n_break.pine`). A 5-minute bias from EMA(25) and a day-anchored VWAP;
it arms off the most recent on-side swing high/low and enters on the closing-basis re-break (an "N" shape). Exit on the 15-minute opposite-N or the trail.
Trades the **18:00-23:00 IST** window, at most 3 trades a session, force-close at 23:00. `CRYPTO_NBREAK_ALLROUND=true` takes it at any hour in the lane window
but 24/7 N-breaks lost money, so it ships off. BTC and ETH only. Weak: net negative.

**`ichimoku`** (`ichimoku.py`). 1h (`CRYPTO_ICHIMOKU_TF`). Long when Tenkan crosses above Kijun, price is above the cloud and the forward cloud agrees;
mirror for short. Exit: price back inside the cloud (`cloud_reentry_exit`), or the trail. Reuses the index Ichimoku math.

**`ak_roxx_pro`** (`ak_roxx_pro.py`, spec in `ak_roxx_pro.md`, reference `ak_roxx_pro.pine`). A faithful port of a paid indicator's "Alpha 1" signal, verified line by
line against the vendor's own client script. A long fires on the first bar where **all eight** are true while flat: both SMA(8) high/low channel bands
rising; close above the upper band; close above the close two bars back; EMA(7) above EMA(14); both EMAs rising; close beyond the previous hour's CPR;
and the PEMA ribbon (EMAs 13/21/34 of typical price) stacked and sloping. Short mirrors. It exits on its own channel band (or the lane's bracket stop), not
the shared trail. Entries land on the hour, so it runs on **1h** candles in practice (`CRYPTO_AK_ROXX_TF`; the older README says 5m). Its backtest was
negative (-$2,100 / 45 days on BTC) but forward paper results are the best of the crypto set (section 8). The owner's standing rule: when he shares an
external indicator, study it live in his browser rather than guessing.

**`cpr_trend`** (`cpr_trend.py`). The **same signal as the futures engine** (CPR bias + EMA 9/21 + Supertrend on 15m, 5m EMA reclaim entry), brought to crypto at the
owner's request (2026-09-14). "Previous day" for the CPR is the prior UTC day. Exits on the shared trail.

**`rsi_adx_trend`** (`rsi_adx_trend.py`). Adapted from the freqtrade-strategies "HLHB" system: RSI(10) crossing its midpoint, confirmed by an EMA 5/10 cross,
only when ADX(14) is at least 25 (a real trend). 1h. Signal exits are **off** (the shared trail and the 1-day hold close it); the repo's hyper-optimised
ROI table and stoploss were deliberately discarded. BTC, ETH, SOL only (net negative on PAXG, XRP, BNB).

**`smc_retest_4h`** (`smc_retest.py`, `smc.py`). A LuxAlgo-port smart-money-concepts reader: when a **swing** break of structure prints, rest a limit order at the
broken level, stop at the opposite swing extreme, target 2R, valid for 20 bars, stop-first inside a bar, 4h candles. Decided on closed candles from state
saved between scans. **PAPER-ONLY** (needs limit orders). The smc.py licence is CC BY-NC-SA: personal research only, **not for the subscription product**.
Backtest (realistic-execution re-test 2026-10-14): +$13.95/trade over 91 trades; forward paper is too new to judge.

**`alphatrend_4h`** (`alphatrend_flip.py`, `alphatrend.py`). A BUY/SELL flip of the AlphaTrend indicator known at the close of bar t-1 rests a limit at that close for
two bars after the next; an opposite flip while in a trade exits at the next open. Multiplier 4, a 4% safety stop (20x leverage liquidates near -5%).
4h. **PAPER-ONLY** and the fragile one: positive only at multiplier 3 and above; the replay's worst equity drop was -$2,257.

**`btc_daily_straddle`** (`crypto/btc_straddle.py`, `CRYPTO_BTC_STRADDLE_ENABLED`). Each evening sell the at-the-money call and put on Delta (a naked short straddle, unlike
the project's usual hedged rule, tested at the owner's request), take profit at 50% of the credit, stop at 100% of the credit, otherwise hold to next-day
expiry. Its own tiny loop, journalling to the shared files. Paper only: the executor places single perp legs only.

**`btc_us_skip_strangle`** (`crypto/btc_strangle.py`, `CRYPTO_BTC_STRANGLE_ENABLED`). Skip the US-open stretch; after 22:45 IST sell a call and a put at 1.8x the nearest expiry's ATM
straddle price, on the **second-nearest** expiry; each leg has its own stop at 2x its entry premium; no take-profit; close just before that expiry. A new one
opens nightly, so positions overlap. Paper only; fills read from the mark (no spread or slippage modelled), so real results would be worse.

**Dormant:** `bb_reversal` (Bollinger-band W/M double bottom/top, 5m), `ema_jaguar` (EMA 13/34 cross, 5m), `vp_edge` (value-area edge fade on a balanced
volume profile, 15m). Built, walk-forward tuned (`memory/crypto_strategy_params.json`), flags default off.

**Backtest-only:** `tma_phoenix` (SMMA 21/50/100/200 ribbon + engulfing or 3-line-strike, ATR bracket exit; a clean-room port of a locked indicator).

**Removed:** `fvg_scalp` and `ema_pivot` (2026-09-10, net negative).

---

## 5. Backtest-only index research (row 17)

`index_ai/strategies/options_cpr/` is tooling for `scripts/backtest_options_cpr.py`; its paper lane was retired 2026-09-09. It holds a CPR breakout entry
and the **PEMA pullback** entry (stacked, sloping 21/34/55 ribbon of typical price, enter on a pullback to the fast line with a same-bar rejection). The PEMA
pullback was run on the full history with real charges, all three indices, both lanes, twice (once with a wrong-sided stop, once fixed): **-Rs 19 lakh over
10,311 trades, every lane negative. Do not re-test it** (`memory/strategy-findings.md`). `index_ai/backtest_options.py` uses a Black-Scholes proxy and is
good for relative comparisons only, never absolute rupees.

---

## 6. The strategy lab (row 18)

`index_ai/strategy_lab.py`: replays candidate strategies on the **real recorded option chain** (`market_log.chain`, every scan since 2026-09-23), buying at the
ask and selling at the bid, with real Dhan charges, 1 lot, entries 09:30-14:30, at most 2 trades a day, everything closed by 15:10, the live 1:1 index
trails. It never places an order. Verdicts: `COLLECTING` (under 30 trades or under 14 days), `PASSING`, `DROPPED`; buy candidates also need a 65% win rate.
39 candidates are registered: 11 appear by default (`GET /api/strategy-lab`, the dashboard tab) and 28 are on-demand.

**Default candidates**

| Candidate | Lane | Idea |
|---|---|---|
| `oi_bias_spread` | sell | credit spread in the direction of the combined OI bias (this is the live sell lane's `oi_flow` rule) |
| `oi_writing_spread` | sell | spread on the side option writers are adding to |
| `oi_bias_buy` | buy | buy the ATM option in the direction of the OI bias |
| `pa_structure_spread` | sell | spread with today's 5m price structure (higher highs/lows -> bull put) |
| `pa_fade_spread` | sell | spread against the 5m structure (sell into the move) |
| `vrp_structure_spread`, `vrp_bias_spread` | sell | the two above, only when implied vol is >= 1.2x today's actual move ("options are expensive") |
| `pa_pullback_buy` | buy | buy ATM when the 5m structure resumes after a one-candle dip |
| `oi_wall_bounce_buy` | buy | buy ATM call when the index taps the biggest put-OI strike and closes back above (puts mirrored) |
| `pa_structure_next_spread` | sell | `pa_structure_spread`, sold on the next expiry when this expiry's ATM premium is thin |
| `x_sell_pivot_agree` | sell | the OI-flow spread, only when yesterday's pivots/CPR confirm the direction (forward test added 2026-10-24) |

**On-demand (slower, evaluated by name):** `live_buy_lane` and its variants (`_tuned`, `_wide`, `live_buy_oi_agrees`, `live_buy_no_breakout`,
`live_buy_block_contra_cpr`, `live_buy_both`) replay the live buy lane's own entry; `ema_trend_spread`, `early_momentum_buy`; the **gate audit**
`veto_pin`, `veto_trend15`, `veto_early15`, `veto_tape`, `veto_volume`, `veto_breakout`, `veto_all` (trade what each sell-lane check refused, to see
whether that check earns its place) plus `veto_pin_trendday` / `veto_pin_rangeday`; and the `*_stop_xN` family (the index trail at 0.5x-3x the live width).

Run from code: `python -m index_ai.strategy_lab [INSTRUMENT ...]` (on-demand set) or `strategy_lab.run(instruments, sessions, names=[...])`. Research
scripts on top: `scripts/lab_pema_pivot.py` (19 PEMA / pivot candidates, `PEMA_PIVOT_TEST.md`).

---

## 7. Researched and rejected: do not rebuild without new evidence

| Idea | Verdict | Where |
|---|---|---|
| Prior-day range failed-breakout reversal (indices + MCX) | net negative on every setting; code **deleted** | `memory/strategy-findings.md` |
| Liquidity sweep + OI + volume profile (MCX) | -Rs 17,261 over 500 days | `commodities/README.md` |
| PEMA pullback entry (index options) | -Rs 19 lakh, every lane negative, twice | section 5 |
| PEMA + pivots as a filter or strategy on the OI-flow trades | not proven; only the "pivots agree" check kept as a lab candidate | `PEMA_PIVOT_TEST.md` |
| AK Roxx Pro on a backtest | -$2,100 / 45 days (forward paper is positive; keep watching) | `crypto/strategies/RESULTS.md` |
| `fvg_scalp`, `ema_pivot`, `bb_reversal`, `ema_jaguar`, `vp_edge`, `tma_phoenix` | all net negative; first two deleted, rest dormant / backtest-only | `memory/strategy-findings.md` |
| Chronos forecast as a direction signal | coin flip | `index_ai/forecast_chronos.py` (context only) |
| Kronos candlestick forecasts (450 one-hour forecasts, NIFTY / BANKNIFTY / SENSEX) | 50.7% right (+-4.6), a coin flip; not wired in | `REFERENCE_REPOS.md` |
| Percent-of-premium trailing stop | deleted in Phase 3; the index-point trail is the only trail | `CLAUDE.md` |
| Naked / range selling (iron condor) in the live sell lane | excluded by owner rule | section 2.2 |
| FinBERT / Hugging Face scoring | advisory learning layer, not a signal | `index_ai/hf_learning.py` |

---

## 8. Results snapshot (2026-10-26 evening; **paper**, small samples, recompute before trusting)

**Indian index options, closed paper trades since 2026-09-24** (`trade_memory.sqlite`):

| Index | Lane | Trades | Net | Win |
|---|---|---:|---:|---:|
| NIFTY | buy | 15 | +Rs 1,732 | 33% |
| NIFTY | sell | 34 | -Rs 845 | 47% |
| BANKNIFTY | buy | 20 | -Rs 7,084 | 25% |
| BANKNIFTY | sell | 39 | **+Rs 5,823** (see below) | 36% |
| SENSEX | buy | 12 | -Rs 7,047 | 17% |
| SENSEX | sell | 28 | +Rs 1,526 | 46% |

> **Caveat on BANKNIFTY sells:** they include one +Rs 8,134 trade, a bear call spread opened on 19 Oct that sat **unmanaged for seven days** while the server
> was off and was closed on restart (26 Oct 09:11) with the index 1,300 points lower. An intraday strategy would have been stopped or squared off within
> hours. Without that one trade BANKNIFTY sells are about -Rs 2,300 on 38 trades. Treat the +5.8k as an accident of downtime, not as edge. (Closing a stale
> position at today's prices rather than its last managed price flatters paper results; worth fixing, see open items.)

**Crypto, closed paper trades 2026-09-12 to 2026-10-16** (journal after the 2026-10-26 repair that removed 53 phantom rows): 364 trades, +$158.90.

| Strategy | Trades | Net (USD) | Win |
|---|---:|---:|---:|
| `ak_roxx_pro` | 93 | +177.5 | 45% |
| `cpr_trend` | 128 | +95.7 | 41% |
| `ichimoku` | 21 | +36.8 | 29% |
| `btc_daily_straddle` | 12 | -6.5 | 75% |
| `btc_us_skip_strangle` | 9 | -8.1 | 33% |
| `rsi_adx_trend` | 18 | -52.9 | 33% |
| `ny_n_break` | 83 | -83.5 | 34% |
| `smc_retest_4h`, `alphatrend_4h` | 0 | n/a | no genuine trade closed yet |

**Futures / commodities:** 30 futures trades over 2 days -Rs 63,178; 27 commodity trades over 3 days +Rs 1,780 (not judgeable).

**Strategy lab, 21 recorded sessions 2026-09-23 to 2026-10-26** (11 default candidates, pooled over NIFTY / BANKNIFTY / SENSEX; per-index trades / net rupees in the last column):

| Candidate | Lane | Trades | Win | Net | NIFTY | BANKNIFTY | SENSEX |
|---|---|---:|---:|---:|---|---|---|
| `oi_bias_spread` | sell | 47 | 47% | +Rs 9,539 | 19 / +2,829 | 10 / -760 | 18 / +7,470 |
| `oi_writing_spread` | sell | 67 | 40% | +Rs 8,424 | 21 / +4,846 | 26 / -1,292 | 20 / +4,870 |
| `vrp_bias_spread` | sell | 30 | 63% | +Rs 11,504 | 11 / +7,868 | 7 / +924 | 12 / +2,712 |
| `x_sell_pivot_agree` | sell | 34 | 53% | +Rs 11,047 | 14 / +5,353 | 6 / -142 | 14 / +5,835 |
| `pa_structure_spread` | sell | 60 | 32% | -Rs 9,504 | 20 / -937 | 22 / -7,425 | 18 / -1,142 |
| `pa_structure_next_spread` | sell | 60 | 32% | -Rs 9,504 | identical to the row above: the thin-premium switch to the next expiry never fired | | |
| `vrp_structure_spread` | sell | 54 | 41% | -Rs 10,744 | 18 / -118 | 19 / -8,192 | 17 / -2,435 |
| `pa_fade_spread` | sell | 65 | 25% | **-Rs 27,384** | 21 / -9,093 | 23 / -11,764 | 21 / -6,527 |
| `oi_bias_buy` | buy | 61 | 49% | +Rs 5,326 | 26 / +1,122 | 11 / +1,432 | 24 / +2,771 |
| `pa_pullback_buy` | buy | 56 | 29% | +Rs 457 | 15 / +5,502 | 20 / +6,615 | 21 / -11,661 |
| `oi_wall_bounce_buy` | buy | 36 | 19% | -Rs 10,828 | 18 / -5,411 | 10 / -742 | 8 / -4,675 |

Reading it: **every verdict is still COLLECTING** because no (candidate, index) pair has 30 trades. What the shape says, as direction and not proof: the OI-based
directions (`oi_*`, `vrp_bias`, `x_sell_pivot_agree`) are positive while the price-structure directions (`pa_*`) lose, and fading the structure
(`pa_fade_spread`) loses most. BANKNIFTY is the weakest index across the sell candidates. The buy candidates with a win rate under 65% could never pass the buy
bar even if positive. `vrp_bias_spread` (OI-flow spread only when implied vol is rich) has the best win rate at only 30 trades: worth watching, not acting on.

**How to recompute any of this:** the dashboard Strategy P&L tab (`strategy_performance.strategy_scorecard()`); `python -m scripts.decisions_today` for why scans
did or did not trade; `strategy_lab.run(...)`; the crypto journal at `memory/crypto_journal.jsonl`.

---

## 9. Gaps and drift in the existing docs (so nobody trusts the wrong page)

- `crypto/README.md` lists only three enabled strategies, calls AK Roxx a 5m strategy and has no entry for `cpr_trend`, `rsi_adx_trend`, `smc_retest_4h`, `alphatrend_4h` or
  the two BTC option strategies. This catalogue is the current list. The README's layout section is still useful.
- `guides/Strategy Guide.md` describes the Apex / momentum **sell** lane in plain language, and its stops and risk sections were refreshed on 2026-10-24; its
  entry description is older than the OI-flow direction and the buy lane's current gates. Prefer section 2 here for entry logic.
- Some tuning comments in `strategy_params.py` describe phase-1 defaults that may have been switched on in the owner's `.env` since; read the live values from the
  Setup tab, not from the comments.

## 10. Adding or changing a strategy (the house process)

1. Write it as a **lab candidate** or a `scripts/backtest_*.py` using the recorded chain / real candles, real charges, **all three indices** (or all coins), forward-only
   and walk-forward where possible. State up front that the prior on any public-repo idea is "probably no edge".
2. Put it in **paper** (a new lane starts paper-only from day one). Judge on the 30-trade / 14-day bar; buy candidates also need a 65% win rate.
3. Never change a live number from a backtest alone: the confidence ladder is 15 observe-only trades, then 40 trades for a human-approved suggestion
   (`strategy_tuning_summary`). Parameter changes go through `strategy_params` and the Setup tab, not ad hoc.
4. Report the honest result next to the feature, including a negative one, and keep the module only if it is wired in or clearly labelled research.
5. A strategy that can reach an order must pass the money-path review in `CLAUDE.md` (executor, risk, exits) and get its own tests.
6. Update this catalogue and `CHANGELOG_*` when you add, switch on, switch off or retire one.

## 11. Open items found while writing this

- Stale paper positions are closed at **current** prices on restart ("Missed 15:10 square-off"), which can book large P&L for a trade the strategy would have exited
  the same day. Closing at the last managed mark would keep the evidence honest.
- `crypto/README.md` and the older parts of `guides/Strategy Guide.md` need refreshing against this catalogue.
- The lab's gate-audit candidates (`veto_*`) are the evidence for loosening or tightening any sell-lane check; re-run them as sessions accumulate.
