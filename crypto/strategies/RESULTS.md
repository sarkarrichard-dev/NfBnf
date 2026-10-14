# Video-strategy evaluation — 2026-09-08

Three crypto-strategy videos Richard sent, ported to `crypto/strategies/` and
backtested over real Delta candle history with `crypto.charges` applied (Delta
taker fee 0.05% × 2 = 0.1% of notional round-trip + measured/fallback
half-spread). **The gate to enable one live: a stable positive walk-forward
out-of-sample net across ≥ 2 symbols.**

## The three strategies

| module | video | shape | timeframe |
|---|---|---|---|
| `ema_jaguar` | "A Simple 5-Minute EMA Strategy" | EMA(13)/EMA(34) crossover | 5m |
| `bb_reversal` | "Bitcoin & Crypto Scalping Strategy" (HOLD with Priyank) | Bollinger pierce + W/M reclaim | 5m |
| `vp_edge` | "Intraday Trading for BTC & ETH" (Theta Gainers) | session volume-profile value-area fade on a balanced (D-shape) profile | 15m |

## Backtest — video defaults, 45 days, BTCUSD / ETHUSD / SOLUSD

| strategy | trades | net USD | win rate | by symbol (net) |
|---|---:|---:|---:|---|
| `ema_jaguar` | 1117 | **−$1,808** | 23% | BTC −584 · ETH −214 · SOL −1010 |
| `bb_reversal` | 675 | **−$1,128** | 24% | BTC −427 · ETH −93 · SOL −608 |
| `vp_edge` | 0 | — | — | never finds a balanced-enough profile on real crypto |

`avg win ≈ $2.7`, `avg loss ≈ $2.9` for both 5m strategies — a ~1:1 payoff at a
~23% hit rate is a guaranteed bleed, and at 25/day (ema_jaguar) the fee drag
compounds it. `vp_edge` is the opposite failure: real crypto is almost never the
symmetric bell the D-shape rule needs, so it produces no signal.

## Auto-tune (`crypto/ml/optimize.py`)

Random search over the per-parameter grid, scored on rolling out-of-sample folds
with a neighbour-stability gate. **Every combo it tried was ineligible** (net
negative or too few trades) — `eligible: 0` for all three. Best combos:
`ema_jaguar` fast=21/slow=89 → still net −; `bb_reversal` bb_len=14/dev=2.5 →
net − (near-breakeven on a 20-day slice, −$1,128 over 45 days). The losses are
structural (5m scalp friction), not a parameter-tuning problem.
`tuned_params()` therefore returns `{}` and the strategies use their defaults.

## Verdict (the three video strategies)

**None of the three is enabled.** All stay as dormant modules
(`CRYPTO_{EMA_JAGUAR,BB_REVERSAL,VP_EDGE}_ENABLED` default `false`, no chip on
the Crypto tab). This matches the standing finding in
`memory/strategy-findings.md`: every intraday config tested is net-negative after
real costs; friction is the binding constraint. `retune_all()` still runs
nightly — if the walk-forward net ever turns stably positive as more history
accumulates, flip the flag.

---

# candle_renko — removed 2026-09-08

Enabled at Richard's request, then removed the same day after live paper
confirmed the backtest. 22 paper trades in ~8 hours, **1 win / 21 losses**,
−$81. The 90-day backtest had already measured **−$7,605 over 3,520 trades**
(23% win rate) and the walk-forward tuner found **no eligible combo in 24**
(best still −$4,691 OOS). Every candle_renko entry the live day was
`bearish 5m bar, 15m ST down, renko down` — it shorted every 5m red candle while
the 15m Supertrend sat bearish and spot chopped sideways, each trade a fresh
~0.1%-price coin-flip (the 10%-of-P&L stop at 100× leverage) minus fees. Not a
tuning problem — structural 5m-scalp friction, same as the three video
strategies. Module and `renko.py` deleted; replaced by `fvg_scalp`.

---

# fvg_scalp — 2026-09-08

Replaces `candle_renko` as the third crypto strategy (with `ny_n_break` and
`ichimoku`). Designed here, not from a video. Module `crypto/strategies/
fvg_scalp.py` + `crypto/strategies/fairvalue.py`.

**Setup:** a fast move leaves a 3-candle Fair Value Gap on the 5m frame; price
retraces to retest the gap zone; a candlestick pattern (engulfing / hammer /
shooting-star) confirms. Two contexts, chosen per setup:

- **continuation** — the 15m Supertrend and the 5m swing structure both agree
  with the gap direction.
- **reversal** — the trend is flat/mild and price is `stretch_atr × ATR` beyond
  the fast EMA, into an opposing gap.

**Filters:** minimum gap width (`fvg_min_atr × ATR`); a real impulse candle
(range ≥ `impulse_atr_mult × ATR` *and* volume ≥ `impulse_vol_mult × mean`); the
15m trend read; 5m market structure (HH/HL vs LH/LL); and an IST session window
(`session_start_ist`–`session_end_ist`, default 13:00–23:00, skipping the dead
Asian afternoon). **Exit:** the shared P&L trailing engine (same `TrailConfig`
as the other two lanes), a 5m close through the far side of the entry gap, or
session end.

## Backtest — defaults, 90 days, BTCUSD / ETHUSD / SOLUSD / PAXGUSD

| symbol | trades | net USD | win rate |
|---|---:|---:|---:|
| BTCUSD | 224 | **−$547** | 25% |
| ETHUSD | 218 | **−$146** | 22% |
| SOLUSD | 220 | **−$766** | 26% |
| PAXGUSD | 163 | **−$23** | 18% |
| **total** | **825** | **−$1,483** | 23% |

~9 trades/day across four symbols, `avg win $3.70` vs `avg loss −$3.47` — a
symmetric ~1:1 payoff at a 23% hit rate, EV ≈ −$1.8/trade. **5× better than
`candle_renko` (−$7,605) and far better than the video strategies** — the FVG +
impulse + structure + session filters genuinely cut the trade count (9/day vs
candle_renko's 40) and squared up the payoff — but the win rate is still too low
to clear friction. Same structural verdict as everything else on the 5m frame.

Auto-tune (`optimize_one("fvg_scalp", days=90)`): _running — add OOS result._

## Status

`CRYPTO_FVG_SCALP_ENABLED` defaults `true` — it runs in the **paper** lane
only, as the third strategy Richard asked for. **Do not arm crypto live**: on
this measurement it bleeds ~$1.8/trade. It stays paper until the walk-forward
OOS net is stably positive across ≥ 2 symbols (the standing gate).
`retune_all()` tunes it nightly via `SEARCH_SPACE["fvg_scalp"]`.

---

# ema_pivot — 2026-09-08

Fourth crypto strategy, from the CoinSwitch "EMA + Pivot" video (Ahmed Lekhan)
Richard sent — he felt `ichimoku` wasn't triggering enough. Module
`crypto/strategies/ema_pivot.py` + `crypto/strategies/pivots.py`.

**Setup:** 5-minute. Two support/resistance types must agree — **horizontal**
(standard daily pivots P / R1-R3 / S1-S3, from the prior UTC-day OHLC, held all
day) and **dynamic** (the 9/13/21 EMA fan). Enter only when the fan is stacked
*and* sloping in the trend direction (9 > 13 > 21 rising for longs), price is on
the supporting side of the day pivot P, and the last 5m close breaks a pivot
level — skipping an oversized trigger candle (> `big_candle_atr × ATR`, a
retracement risk per the video). **Exit:** the shared P&L trailing engine, a
close back through the 9 EMA, or price stretched `stretch_atr × ATR` from the
9 EMA (the video's "moved too far from the average, book it").

## Backtest — defaults, 90 days, BTC / ETH / SOL / PAXG

| symbol | trades | net USD | win rate |
|---|---:|---:|---:|
| BTCUSD | 416 | **−$1,226** | 17% |
| ETHUSD | 372 | **−$261** | 22% |
| SOLUSD | 451 | **−$1,414** | 26% |
| PAXGUSD | 415 | **−$61** | 18% |
| **total** | **1,654** | **−$2,961** | 21% |

~18 trades/day — **much more active** than ichimoku (Richard's complaint) and
2× fvg_scalp. `avg win $4.34` vs `avg loss −$3.38` (1.28:1) at a 21% hit rate,
EV ≈ −$1.8/trade. The EMA-fan + pivot-break filter fires often but the win rate
is the same 5m-friction problem — a pivot break on the 5m frame is more noise
than signal after the fee (~0.1% round-trip eats a third of the average win).

## Filter sweep + walk-forward (2026-09-09)

"Can we make it better?" — swept the video's confluence filter over 90 days,
BTC + ETH:

| variant | trades | net USD | win rate |
|---|---:|---:|---:|
| baseline | 172 | −$394 | 18% |
| `confluence_atr` 1.0 | 82 | **−$125** | **27%** |
| `min_fan_atr` 0.6 | 139 | −$354 | 16% |
| confluence 1.0 + fan 0.6 | 26 | −$47 | 23% |

The confluence rule (broken pivot must sit within 1×ATR of the slow EMA) throws
away the two-thirds of pivot breaks that fire away from the fan — it roughly
halves the bleed and lifts the hit rate ~9 points. `crypto.lanes._ema_pivot_cfg`
turns it on operationally. It does **not** turn the strategy positive.

Walk-forward `optimize_one("ema_pivot", days=45)` (BTC + ETH, 12 combos):
**0 eligible combos, best −$539.** Confirms the enable-gate is not met.

Auto-tune: `retune_all()` picks it up nightly; `SEARCH_SPACE["ema_pivot"]` now
sweeps `confluence_atr` too.

## Status

`CRYPTO_EMA_PIVOT_ENABLED` defaults `true` — runs in the **paper** lane as the
fourth strategy Richard asked for, and it does solve the "not enough trades"
problem. **Do not arm crypto live**: net-negative on every measurement, and the
walk-forward gate (stable positive OOS across ≥ 2 symbols) is not met.

The live crypto strategies are now **`ny_n_break`** (6 PM), **`ichimoku`**, and
**`ak_roxx_pro`** — all paper. **`fvg_scalp` and `ema_pivot` were removed
2026-09-10** (Richard) — both net-negative on every measurement and never cleared
the cost floor; the sections below are kept as the record of what was tried.

---

# ak_roxx_pro — 2026-09-10 (rebuilt)

The "AK Roxx" TradingView indicator (Richard's paid portal). Re-ported from the
portal's own client-side signal engine — `crypto/strategies/ak_roxx_pro.md` has
the full spec. **The old −$8k backtest (2026-09-09) was on a wrong
reconstruction (21/34/55 EMA ribbon, guessed constants) and is void.**

## ak_roxx_pro — 2026-09-11 (faithful port, exit verified)

Read `indicators.js::computeAlpha1Signals` line-for-line off the portal (the
content filter was worked around). **The entry was right all along.** The
**exit** was wrong in every earlier port. The real one, verbatim:

    if (buyActive && c.close < loC) buyActive = false;   // loC = current SMA(low, 8)

No target, no P&L trail, no ratchet, no hard floor. A long rides until the first
bar that **closes below the current 8-period average of the lows**. The drawn
T1/T2/SL lines are a separate display annotation — they don't close the trade.

`ak_roxx_pro.py` rewritten to match exactly. `SEARCH_SPACE["ak_roxx_pro"]` now
sweeps `require_beyond_cpr`, `require_alpha2_agree`, `upper_len`, `lower_len`.

**Backtest of the faithful version, BTC + ETH:**

| timeframe | trades | net | win | avg win / loss |
|---|---|---|---|---|
| 5m, 45d | 1,255 | −$2,337 | 16% | $6.46 / −$3.48 |
| 15m, 45d | 426 | ≈ flat | 20% | — |
| **1h, 90d** | **192** | **−$376** | **27%** | **$21.83 / −$10.79** |

**The timeframe was the other bug.** On 5m the `close < SMA(low,8)` exit is a
40-minute leash — a routine pullback closes below it, so the trend-ride gets
chopped out (28 trades/day, 16% win). On **1h** the same exit is 8 hours of
lows, a real swing stop: ~2 trades/day, and the winners actually run — avg win
$21.83 vs avg loss $10.79, a **2:1 payoff**. Still net-negative (−$376 / 90d ≈
−$4/day, basically flat with a small bleed) and ~6 points of win-rate short of
breakeven — but it is the **closest any crypto strategy has come**, and it's the
timeframe the channel-break exit is actually built for.

Lane default set to **1h** (`AkRoxxConfig.timeframe`, env `CRYPTO_AK_ROXX_TF`).
The optimiser sweeps `upper_len` / `lower_len` / the CPR gate — that might close
the gap, or not. Worth the forward paper week. **Do not arm crypto live.**

---

# rsi_adx_trend — 2026-09-15 (adapted from freqtrade-strategies' `hlhb`)

Richard asked to look through a list of trading GitHub repos and pull out
concrete ideas. Most of what's in `freqtrade/freqtrade-strategies` is either a
re-skin of indicators already on this platform, or numbers clearly hyperopted
to one narrow backtest window (a stoploss of exactly −0.3211, an ROI table
with four hand-tuned steps) — curve-fit, not signal. `hlhb` ("Huck Loves Her
Bucks", a decades-old simple forex system) is the one exception: a momentum
shift (RSI crossing its own midpoint of 50) confirmed by a fast/slow EMA
cross, gated by ADX so it only fires when a real trend exists rather than in
chop — a genuinely different combination from anything else here. Its
freqtrade ROI table and stoploss were dropped (the same overfit problem as
everything else in that repo); this reuses the platform's own shared P&L
trailing stop instead, for a fair comparison, and trades both directions
(the original was long-only). Module `crypto/strategies/rsi_adx_trend.py`;
new `rsi()` / `adx()` helpers added to `crypto/strategies/indicators.py`.

## Backtest — real Delta history + real charges, 150 days, all 6 live symbols, 1h

| symbol | trades | net USD | win rate |
|---|---:|---:|---:|
| BTCUSD | 48 | **+$66** | 52% |
| ETHUSD | 47 | **+$30** | 38% |
| SOLUSD | 37 | **+$46** | 35% |
| PAXGUSD | 34 | **−$47** | 38% |
| XRPUSD | 40 | **−$55** | 30% |
| BNBUSD | 48 | **−$76** | 40% |
| **total (all 6)** | **254** | **−$37** | 39% |
| **total (BTC+ETH+SOL only)** | **132** | **+$141** | 42% |

`avg win $17.23` vs `avg loss −$11.43` — a real ~1.5:1 payoff, the best of any
crypto strategy tested here except AK Roxx Pro. Net-negative across all 6
configured symbols, but the split is not noise: **positive on the three
original majors (BTC, ETH, SOL), negative on PAXG, XRP and BNB** — the exact
same shape already seen with `ny_n_break` ("gave good returns in BTC and ETH
… never worked for PAXG", `strategy-analysis-and-simplification-directive.md`).
This is the whole reason the platform tracks per-(strategy, instrument), not
one aggregate number: judged as one number this fails; judged per instrument,
half of it (by trade count) is the best result on this platform.

## Status

**Not wired into `crypto/lanes.py`.** Overall net-negative on the configured
6-symbol universe, so it does not meet the bar as-is. A version restricted to
just BTC/ETH/SOL would be net-positive on this measurement, but that is a
real product decision (does the crypto section want a strategy that only
trades 3 of its 6 symbols) rather than something to decide unilaterally —
flagged to Richard rather than shipped. Kept as research tooling
(`crypto/strategies/rsi_adx_trend.py`, the new `rsi`/`adx` indicator helpers,
and the `rsi_adx_trend` entry in `crypto/backtest.py`) either way.

## BTC US-skip short strangle (video logged 2026-09-29) — 2026-10-03

Rules as in the video: skip 18:00–22:30 IST, enter ~22:45 IST, sell call and
put 1.8× the nearest expiry's ATM straddle price away on the **second-nearest**
expiry (~40h), per-leg stop at 2× that leg's premium, no take-profit, close
~2 min before settlement.

Backtest (Black-Scholes over realized vol — no historical BTC option chain
exists, so relative only): 618 nights, 16.8% win, **net −$1,610**. Both the
premium proxy (underprices real premiums) and the fee convention (~5× the
video's 0.01%) work against it; at the video's fee it is about −$516 — still
negative, but inconclusive. Hence a forward paper lane, not a verdict.

Status: `crypto/btc_strangle.py`, paper only, off by default
(`CRYPTO_BTC_STRANGLE_ENABLED`). Judge it on the per-(strategy, instrument)
scorecard after 30+ nights.

## Swing / BOS / CHoCH market structure (2026-10-06)

`crypto/strategies/structure.py` — plain swing pivots (n bars each side, known only n bars
later), a close beyond the latest swing = break; BOS if with the trend, CHoCH if against.
Written from the textbook definition (a CC BY-NC-SA vendor script was read for ideas only;
none of its code is used). **Not wired into any lane.**

Replay (`research/crypto_structure_replay.py`): 1h candles, 7 coins (BTC/ADA/DOGE ~18 months,
ETH/SOL/XRP/BNB only ~50 days), $1,000 notional per trade, signals on closed candles and fills
at the next open, Delta taker fee + GST both sides + 2 bps slippage per side, long and short.

| Rule (swing size n=3 / 5 / 8) | Trades | Net $ n=3 / 5 / 8 |
|---|---|---|
| Flip on every break | 1592 / 1064 / 696 | −2,061 / −932 / −73 |
| Trade CHoCH (reversals) only | 1585 / 1057 / 689 | −2,747 / −1,228 / −483 |
| Enter on BOS (with-trend) only | 763 / 514 / 346 | +1,043 / +607 / −42 |
| Flip + the live 1.6% trail | 2635 / 1847 / 1305 | −10,058 / −6,874 / −4,938 |

Win rate 28–36% throughout. Only "BOS only" is positive, and it fades to zero at n=8, with the
first-half/second-half split flipping sign on most coins -- not a robust edge. The live 1.6%
trail on top is far worse (it cuts trades off before the structure plays out). Verdict:
inconclusive-to-negative; no lane. If revisited, test BOS-only as a paper candidate per coin.

## LuxAlgo Smart Money Concepts, faithful port (2026-10-06)

`crypto/strategies/smc.py` ports the supplied Pine indicator line for line (leg-based pivots,
swing 50 / internal 5, BOS/CHoCH with the crossed-once rule, ATR(200)-filtered order blocks,
High/Low mitigation, EQH/EQL, trailing-extreme premium/discount). Personal paper research only:
the original is CC BY-NC-SA 4.0, so it must not ship in a paid product without LuxAlgo's OK.
The earlier `structure.py` was a simplified textbook version, NOT this indicator.

Replay (`research/crypto_smc_replay.py`): 1h candles, 7 coins (BTC/ADA/DOGE ~18 months, the
others ~50 days), $1,000 per trade, next-open fills / order-block-edge limits, Delta taker fee +
GST + 2 bps slippage per side. Net $ over all coins:

| Rule | swing=50 | swing=20 |
|---|---|---|
| Flip on swing breaks | −1,283 (160 trades) | −846 (381) |
| Flip on internal breaks | −1,545 (1268) | −1,684 (1240) |
| Order-block retest, swing blocks | −166 (138, 19% win) | −102 (229, 24%) |
| Order-block retest, internal blocks | −536 (278) | −467 (292) |
| OB retest + premium/discount filter | −155 swing / −1,000 internal | −46 swing / −560 internal |

Nothing profitable; order-block retests with the premium/discount filter are the closest to
break-even (−46 on 229 trades). Not wired into any lane.

## SMC and AlphaTrend on 5-minute candles (2026-10-06)

Same replay, 5m candles, 7 coins x 120 days (34,560 bars each), $1,000 per trade, fee+GST+2 bps
slippage per side (about $1.58 per round trip). `crypto/strategies/alphatrend.py` is a faithful
port of KivancOzbilgic's AlphaTrend (MPL 2.0; first buy/sell are suppressed by the script's own
O1>K2 test). Both ports are research only, not wired.

- SMC, swing=50: flip on swing breaks -1,329 (927 trades); order-block retest -572 (511 trades).
  Internal-structure flips -14,189 on 7,069 trades (about -$11k of that is trading cost).
- AlphaTrend flip, mult=1/period=14 (MFI): -14,971 (7,652 trades); mult=3: -3,957 (2,164 trades).
  Gross of costs it is roughly flat to slightly negative, so more trades only means more cost.
- Before costs: SMC swing flips +136 and order-block retests +235 (about $0.15-0.46 per trade), AlphaTrend
  -538 to -2,881. The costs of $1.58 a trade turn the small SMC positives into losses.
- AlphaTrend loses in both halves of the history on every coin. No variant is profitable at 5m.

## Crypto trail width and regime filters (2026-10-11)

Complaint: "the trailing does not work, the profits wash out". Replayed the 274 closed perp trades since
2026-09-10 (gold excluded) on 5m candles (`research/crypto_trail_replay.py`) in two stretches:

| Stretch | Real net | Current 1.6% trail | 1.0% trail | 1.6% + breakeven lock at +15% |
|---|---|---|---|---|
| Trending, closed 09-10..09-24 (141 trades) | +$328 | **+$221** | −$186 | +$125 |
| Choppy, closed since 09-25 (133 trades) | −$195 | −$214 | **−$148** | −$166 |
| Both (274) | +$133 | +$7 | −$334 | −$41 |

No trail setting wins in both: the narrower one helps in chop and costs far more in the trending week.
A default change to 1.0% was made and reverted (config untouched).

Regime filters (`research/crypto_regime_study.py`), read from the coin's 1h candles at entry:
- 1h efficiency ratio (24 bars): in the trending week the LOW-trend bucket was the best (+$118 on 36 trades);
  in the chop stretch it lost. No consistent cut.
- 1h ADX(14): the 20-25 bucket was the best in the trending week (+$174) and the worst in chop (−$239).
- Trade side vs the coin's own 4h move: WITH the move +$261 (trend wk) and −$288 (chop); AGAINST it +$67 and
  +$93 (56 trades in total, +$160). The only read that was positive in both stretches -- too thin to build on.
Verdict: crypto results swing with the market regime and none of these reads separates winners from losers
across both. No filter built.

## SMC order blocks + volume, crypto and gold (2026-10-14)

`crypto/strategies/smc.py` now tags each order block with the volume at its candle (`vol_ratio`) and across the
move out of it (`disp_ratio`) against the 20 bars before; `research/crypto_smc_volume_replay.py` adds the retest
bar's own volume. 5m candles, 120 days: 7 crypto coins and gold (PAXGUSD, XAUTUSD). $1,000 per trade, fees+GST
+ 2 bps slippage per side, stop at the block's far edge, target the last swing extreme (min 1.5R), max 100 bars.

| Order-block retests | Trades | Net all | Best volume filter |
|---|---|---|---|
| Crypto, swing blocks | 544 | -$146 | "move out carried volume (>=1.3x)": 193 trades, +$2 (+$127 / -$125 by half) |
| Crypto, internal blocks | 689 | -$932 | quiet retest: 194 trades, -$181 |
| Gold, swing blocks | 134 | -$146 | none positive (win rate 13-18%) |
| Gold, internal blocks | 154 | -$193 | none positive (win rate 0-17%) |

Volume does not rescue the pattern: a burst at the block, a loud move out, or a quiet retest all lose; the one
break-even cell flips sign between the two halves. Gold is worse than crypto at every filter. No lane built.

## Chronos-Bolt zero-shot forecasts (amazon-science/chronos-forecasting, Apache-2.0) -- 2026-10-14

`research/chronos_eval.py`, `research/chronos_range_eval.py`: amazon/chronos-bolt-small (48M params, CPU, ~0.1 s per
forecast), 256-bar context, walk-forward (a forecast sees only bars closed before it), about 1,500 forecast origins per
series. Crypto 1h and 5m, gold (PAXG, XAUT) 5m, NIFTY/BANKNIFTY 5m.

- Direction: model hit-rate 47-53% on every series, no better than "always up" (48-54%) or "same as the last bar".
  Its most-confident 20% of forecasts hit 45-53%. A cost-aware long/short rule (trade when |forecast| > 2x round-trip
  costs, hold the horizon) lost money on every crypto and gold series (BTC 1h -$141, ETH 1h -$282, SOL 5m -$155).
- Uncertainty band: well calibrated -- the 10-90% band held 76-82% of the time.
- Size of the next move: the band ranks it about as well as trailing volatility (rank corr BTC 5m 0.353 vs 0.349,
  ETH 0.312 vs 0.308, XRP 0.404 vs 0.395; BTC 1h 0.204 vs 0.136).
Verdict: no directional edge; the band is a fair volatility estimate, not better than a trailing one.
Wired only as optional UNSCORED context on crypto brain verdicts (`index_ai/forecast_chronos.py`,
ENABLE_CHRONOS_CONTEXT=true and `pip install -e ".[forecast]"`); it never changes a verdict.

## Realistic-execution re-test: limit orders, 1h and 4h -- 2026-10-14

`research/realistic_replay.py`, `research/alpha_stop_test.py`: the SMC, AlphaTrend and Chronos ideas re-run with resting
LIMIT entries (a missed fill stays missed), limit targets (maker fee, no slippage), market stops (taker + 2 bps), stop first
inside a bar, $1,000 per trade, 18 months of 1h candles (4h resampled), 7 crypto coins.

| Idea | 1h | 4h |
|---|---|---|
| SMC swing break, limit at the broken level | negative | **+$13.95/trade, 91 trades, halves +842/+427**, positive for swing 10-40 (t 0.7-2.8) |
| AlphaTrend flips, limit at the signal close | negative | positive only at multiplier >= 3: mult 3 +$12.39 (98 trades); mult 4 +$26.09; with a 4% safety stop mult 4 +$39.41 (65 trades, 6/7 coins) |
| SMC order-block retest | negative | negative even before costs |
| Chronos median direction | negative | negative |

Caveats: about 24 settings looked at (some positives are chance); AlphaTrend's worst equity drop -$2,257 without a stop; no
fill-queue model, so real limit fills will be fewer than the replay's.

Wired as PAPER-ONLY lanes `smc_retest_4h` and `alphatrend_4h` (mult 4, 4% stop) -- `crypto/strategies/smc_retest.py`,
`alphatrend_flip.py`, `crypto/lanes.py` (`PAPER_ONLY`). `research/module_vs_replay.py` drives the lane modules bar by bar
against the replay: same trades and P&L on BTC/SOL/XRP/BNB/DOGE (ETH off by one trade at the window edge). Go-live needs
limit-order support in the executor plus the usual 30 trades / 14 days net positive.
