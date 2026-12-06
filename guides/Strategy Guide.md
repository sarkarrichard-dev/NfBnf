# Strategy Guide

NIFTY and BANKNIFTY index options (NSE FNO) using Dhan intraday charts and live option-chain OI.

## Apex Pivot-Trend (Theta Gainers style)

Based on [this walkthrough](https://youtu.be/bLVNs9HD1dw) — **Apex / Momentum option selling** on 5m NIFTY, SENSEX (and BANKNIFTY in the same codebase).

| Piece | Rule |
|-------|------|
| Pivots | Standard PP/R1/S1 from **previous day** HLC (not Camarilla) |
| Supertrend | **(7, 3)** on 5m spot (tighter than default 10,3) |
| Long / sell put | 5m **close > R1** and ST **bullish** → `SELL_ATM_PUT` |
| Short / sell call | 5m **close < S1** and ST **bearish** → `SELL_ATM_CALL` |
| Sideways | Price **between S1 and R1** → **no entry** |
| Exit | Supertrend flip or **15:15** square-off |
| Limits | Max **3** trades per index per day; **no entry after 15:00** IST |

Enable:

```env
STRATEGY_STYLE=APEX
SENSEX_SECURITY_ID=51
APEX_USE_HEDGED_SPREADS=true
```

`APEX_USE_HEDGED_SPREADS=true` (default) maps ATM sells to **bull put / bear call spreads** for defined risk. Set `false` only if you accept **naked** short ATM options like the video (unlimited risk on the short leg).

## CPR + EMA (spot 5m)

- CPR from the previous session (pivot, BC, TC).
- Default EMAs: **8** (fast) and **20** (slow) on index spot — set `EMA_FAST_PERIOD` / `EMA_SLOW_PERIOD` in `.env`.
- **Long premium:** price above TC and fast EMA > slow → `BUY_CALL`; below BC and fast < slow → `BUY_PUT` (plus Supertrend when enabled).

### AUTO autopilot (default)

When `STRATEGY_STYLE=AUTO`, `AUTO_INTELLIGENT_ROUTING=true`, and `AUTO_INCLUDE_APEX=true` (all default), **each scan** picks the best subsystem:

| Priority | Market read | Entry | `strategy_mode` |
|----------|-------------|--------|-----------------|
| 1 | **Above R1** or **below S1** + Apex Supertrend (7,3) aligned | Bull put / bear call (hedged if `APEX_USE_HEDGED_SPREADS=true`) | `apex` / `apex_hedged` |
| 2 | Fresh **8/20 cross** (no CPR conflict) | Directional credit spread | `ema_cross` |
| 3 | **Sideways CPR** + flat EMA | Iron condor | `cpr_sideways` |
| 4 | **Trending CPR** + EMA aligned | Bull put / bear call | `cpr_trend` |
| 5 | Conflicts / no setup | Buy rules or wait | `conflict` / `wait` / `apex_wait` |

Apex session limits (09:16–15:00 entries, max 3 trades/index/day) apply to Apex picks inside AUTO as well.  
Force Apex-only: `STRATEGY_STYLE=APEX`. Disable Apex inside AUTO: `AUTO_INCLUDE_APEX=false`.

**SENSEX** runs with the other indices when `SENSEX_SECURITY_ID=51` (Dhan BSE INDEX / IDX_I).

Exits also switch automatically: EMA flip closes directional credit; range end or EMA cross closes iron condor; CPR regime flip closes `cpr_trend` positions.

Fixed cross-only mode: `AUTO_INTELLIGENT_ROUTING=false` + `REQUIRE_EMA_CROSS_FOR_CREDIT=true`.  
Legacy CPR-only credit: `AUTO_INTELLIGENT_ROUTING=false` + `REQUIRE_EMA_CROSS_FOR_CREDIT=false`.

## CPR regime (sideways vs trending)

Before each scan the app measures **CPR width** = (TC − BC) as % of pivot:

| Width | Typical day | `day_bias` | Hedged credit structure (`STRATEGY_STYLE=AUTO`) |
|-------|-------------|------------|--------------------------------------------------|
| **Wide** (≥ ~0.75%) | Range / sideways | `SIDEWAYS` | **Iron condor** — sell OTM call + put, buy wings |
| **Narrow** (≤ ~0.35%) | Breakout / trending | `TRENDING_BULL` / `TRENDING_BEAR` | **Bull put spread** or **bear call spread** |
| Normal | Mixed | `MIXED` | Falls back to buy premium + Supertrend filters |

Also tracked:

- **Virgin CPR** — today has not traded through yesterday’s BC–TC zone.
- **CPR type** — prior close above high (bullish), below low (bearish), or inside range.
- **Price position** — above / below / inside CPR.

Set in `.env` (see `.env.example`; **restart the server** after edits). The dashboard **Strategy tuning** panel shows active values.

| Variable | Default | Purpose |
|----------|---------|---------|
| `STRATEGY_STYLE` | `AUTO` | `AUTO` / `CREDIT` / `BUY` |
| `EMA_FAST_PERIOD` | `8` | Fast EMA on spot |
| `EMA_SLOW_PERIOD` | `20` | Slow EMA on spot |
| `AUTO_INTELLIGENT_ROUTING` | `true` | AUTO picks cross / range / trend credit per scan |
| `REQUIRE_EMA_CROSS_FOR_CREDIT` | `true` | Used when intelligent routing is off |
| `EXIT_CREDIT_ON_EMA_CROSS_FLIP` | `true` | Exit credit when EMA flips against position |
| `CREDIT_IRON_CONDOR_WITHOUT_CROSS` | `false` | Sideways iron condor without a cross |
| `ENABLE_CREDIT_STRATEGIES` | `true` | Allow credit structures in AUTO |
| `CPR_NARROW_WIDTH_PCT` | `0.35` | At or below → trending bias |
| `CPR_WIDE_WIDTH_PCT` | `0.75` | At or above → sideways bias |
| `CREDIT_SHORT_STRIKE_STEPS` | `2` | Short leg distance from ATM (× strike step) |
| `CREDIT_WING_STRIKES` | `2` | Hedge wing width (× strike step) |
| `CPR_CREDIT_CONFIDENCE_GATE` | `0.45` | Sell-lane floor — emitted confidence base *and* entry gate (mode rules raise it) |
| `BUY_MIN_LEG_OI` | `0` | Min OI on the chosen buy leg (0 = off) |
| `BUY_MIN_LEG_VOLUME` | `0` | Min volume on the chosen buy leg (0 = off) |
| `BUY_BLOCK_CONTRA_OI` | `true` | Skip a buy when the ATM OI bias fights the direction |
| `BUY_BLOCK_CONTRA_CPR` | `false` | Skip a buy against the CPR day direction or on a sideways CPR day (buy lane only) |
| `BUY_BLOCK_INTO_OI_WALL` | `false` | Skip a buy when the opposing OI wall is closer than about one trail distance (0.1% of the index) |
| `ENTRY_CONFIRMATION_BARS` | `2` | Closes that must hold beyond the range before a breakout buy counts |
| `REQUIRE_SUPERTREND_ALIGN` | `true` | Block buys against Supertrend |
| `REQUIRE_BREAKOUT_TAG` | `false` | Require Break Res/Sup for buys |

**Presets** (copy into `.env`):

- More sideways credit: `CPR_WIDE_WIDTH_PCT=0.65`, `CPR_NARROW_WIDTH_PCT=0.30`
- Stricter trending buys: `REQUIRE_BREAKOUT_TAG=true`, `CPR_NARROW_WIDTH_PCT=0.40`
- Buy only: `STRATEGY_STYLE=BUY`

## Supertrend + Break Res / Break Sup (AK Roxx / CPR by AAK style)

After CPR+EMA aligns, the scanner applies:

| Filter | Long (`BUY_CALL`) | Short (`BUY_PUT`) |
|--------|-------------------|-------------------|
| **Supertrend** (10, 3) | Must be bullish (+1) | Must be bearish (−1) |
| **Break Res** | Close above prior 20-bar high → +confidence | Blocks short if fired |
| **Break Sup** | Blocks long if fired | Close below prior 20-bar low → +confidence |

- **Break Res / Break Sup** — rolling range break on 5m closes (tags like your TradingView labels).
- **Supertrend** — ATR bands; mismatched trend blocks the trade.
- **Exit** — open trades also exit on Supertrend flip or price through the live Supertrend stop (refreshed each trail cycle).

Tunables in `index_ai/strategies/strategy_params.py` (`require_breakout_tag` for stricter Roxx-style entries only on Break Res/Sup).

## Open interest (Dhan option chain)

On each scan the app loads the nearest expiry chain and reads:

- **PCR** — put OI / call OI near ATM (±5 strikes).
- **Bias** — call-heavy, put-heavy, or balanced.
- **Strike pick** — ATM ±2 strikes with best OI + volume (not only nearest strike).

OI adjusts confidence: +6% when OI agrees with direction, −8% when it fights it. Trades below the confidence gate are skipped.

## ML learning (scikit-learn)

After **8+ closed trades**, the app trains a **logistic regression** model on journal features (confidence, EMA spread, CPR distance, PCR, index, time of day). The model is saved under `memory/models/` and **versioned on each retrain**.

- **Auto-retrain** when a trade closes or you open the Learning panel.
- **ML gate** — new setups below the learned min win-probability (default ~45%) are blocked (scanner and manual execute).
- **Retrain ML** button forces a fresh train from all closed trades.
- Requires `scikit-learn` (`pip install scikit-learn`).

Rule-based feedback learning (min confidence ±%) still runs alongside the ML gate.

## Hugging Face (FinBERT)

Set `HF_TOKEN` in `.env` (free token at huggingface.co). The app uses **ProsusAI/finbert** via the Inference API to score each setup narrative (bullish/bearish language from CPR, EMA, OI context).

- Blocks entries when FinBERT is strongly **negative** or below `HF_MIN_POSITIVE_PROB` (default 42%).
- Exports closed trades to `memory/hf/outcomes.jsonl` for datasets / future fine-tuning.
- **Sync HF dataset** / **Upload to Hub** on the Learning panel (`HF_DATASET_REPO=you/index-options-outcomes`).
- Optional offline mode: `HF_USE_LOCAL=true` and `pip install -e ".[hf-local]"`.

## Credit spread exits (hedged selling)

When `STRATEGY_STYLE=AUTO` or `CREDIT` fires an iron condor / bull put / bear call spread:

| Exit | Default | Meaning |
|------|---------|---------|
| `ENABLE_PROFIT_TRAIL` | true | No fixed profit cap — trail peak MTM profit and exit on giveback. |
| `PROFIT_TRAIL_ARM_RUPEES_PER_LOT` | 500 | Start trailing after this much profit per lot (× dashboard lots). |
| `PROFIT_TRAIL_GIVEBACK_PCT` | 0.25 | Exit when profit falls 25% from the session peak (e.g. peak ₹1000 → floor ₹750). |
| `CREDIT_PROFIT_TARGET_PCT` | 0.50 | Used only if `ENABLE_PROFIT_TRAIL=false`. |
| `CREDIT_STOP_LOSS_PCT` | 0.60 | Close when loss reaches 60% of defined max loss (wing width − credit). |
| Short-strike breach | — | Bull put: index below short put; bear call: above short call; iron condor: beyond either short. |

MTM marks **all legs** (net debit to close vs entry credit). Dashboard shows each leg, net credit, and max loss.

For bull put and bear call spreads on NIFTY, BANKNIFTY and SENSEX, the 1:1 index trailing stop (next section) replaces the profit-trail, profit-target and stop-loss rows above. The max loss and the short-strike breach still apply. Those rows still govern iron condors, which have no direction to trail.

## Trailing stop: one rule for both lanes

There is one trailing-stop rule, used by both option buying and credit-spread selling. The stop starts a fixed number of index points away from the index price at entry. Then it moves one point for every point the index moves in the trade's favour, and it never moves back. When the index falls back to the stop, the trade closes.

| Index | Buy (option buying) | Sell (credit spreads) |
|-------|---------------------|-----------------------|
| NIFTY | 25 index points | 60 index points |
| BANKNIFTY | 82 index points | 150 index points |
| SENSEX | 120 index points | 195 index points |

The buy numbers are `instruments._buy_scalp_trail` and the sell numbers are `SELL_TRAIL_POINTS` in `credit_spread.py`. The SENSEX numbers are the NIFTY numbers scaled up for the bigger index, not numbers Richard picked himself.

- **Buys** trail from the very first tick. There is no wide starting stop and no waiting to "arm". A buy closes on the trail, on the 15:10 square-off, or on a manual close. The Supertrend backstop has been off for buys since 2026-09-28.
- **Sells** keep three backstops beside the trail: the rupee max loss, the short-strike breach and the Supertrend stop.
- **Profit trail:** the rupee profit trail (the `ENABLE_PROFIT_TRAIL` settings above) stays on as a fallback for buys and iron condors. It locks in profit if a trade gives back a lot of it. Bull put and bear call spreads leave it off while the index trail is running.
- **How often the stop is checked** is in the next section.

The old percent-of-option-price trail was deleted in Phase 3. This is the only trailing stop that runs.

Square-off still closes open positions in the last minutes of the session (IST).

## Stop checks: live ticks and the 5-second fallback

A trade's stop is checked in three layers, so one layer going quiet never means
the stop stops being watched:

1. **Every tick** — only when `ENABLE_TICK_FEED=true` and the live Dhan tick
   stream is actually flowing. The stop is checked the instant a real traded
   price crosses it — no waiting for the next scheduled check. The same feed
   also carries the **option prices of your open trades**: when a trade's loss
   reaches the **Rs 3,000-per-lot limit** the check runs immediately (it only
   triggers the normal check, which re-prices from Dhan before closing).
2. **Every 5 seconds (`TRAIL_FAST_SECONDS`), whenever the market is open** — always, regardless of
   whether the tick feed is on, off, or stuck. This re-prices the index from
   Dhan's own REST price and checks the stop again from scratch. This is the
   fallback: it does not depend on the tick feed in any way.
3. **Every 90 seconds, the full scan** — also refreshes the candle-based
   Supertrend stop used by credit (selling) trades.

**When ticks lag or stop arriving:** the 5-second check keeps closing any
trade whose stop has been crossed, so the worst-case extra delay is about 5
seconds instead of instant — it never just waits for ticks to come back. The
feed also reconnects on its own: after 90 seconds of silence, on any error,
or right away if Dhan sends an explicit disconnect message. It resubscribes
automatically, and any ticks it did receive before a drop are flushed to the
tick log before reconnecting — a hard shutdown mid-flush can still lose the
last few seconds (see `tick_feed.py`'s own comment for the exact ceiling).

**The dashboard's Ticks pill, top bar, next to "Dhan OK":**

- **Ticks live** (green) — the feed is on and flowing; stops react to every tick.
- **Ticks: fallback** (amber) — the feed is on but down right now while the
  market is open; stops are being checked every few seconds (5 by default) instead.
- **Ticks idle** — the feed is on but down while the market is closed (normal
  after hours, not a warning).
- **Ticks off** — `ENABLE_TICK_FEED` is off; stops always run on the
  5-second check only.

**Where to look if something seems wrong:** `GET /api/tick-feed` — connected,
stalled, seconds since the last tick, reconnect count, the last error, and
`on_tick_errors` (failures inside the stop-trigger handler itself).

## Execution safety (finance-grade gates)

Every entry and live exit passes centralized checks in `index_ai/execution_safety.py`:

- **Strategy**: blocks `conflict` / `wait` AUTO modes and EMA-vs-credit mismatches (e.g. bear call while EMA bullish).
- **Structure**: action must match option legs (iron condor = 4 legs, spreads = 2, single buy = 1).
- **Quantity**: each leg matches NSE lot × dashboard lots (1–10).
- **Duplicates**: no second open position on the same index + mode.
- **Live**: requires `ALLOW_LIVE_TRADING`, Dhan token, kill switch clear. Closing a trade whose entry order is still pending at Dhan cancels that order first and exits only if it actually filled before the cancel landed — it is not assumed closed just because **LIVE_TRADED** was expected.
- **Lost replies**: an order whose confirmation never came back is looked up in Dhan's own order book by our own order tag, never re-sent blind.
- **Reconciliation**: mismatches between our journal and Dhan's own book, and any order left unresolved, are sent to Telegram.
- **Lock**: per-index mutex so two scans cannot double-post orders.

The scanner uses the **plan** from `plan_instrument` (not a bypass). Live orders are validated again immediately before each Dhan API call.

## Risk (hard-coded)

- Lots per trade: use **Execution mode → Lots per trade** (+/−) on the dashboard (1–10 NSE lots). Saved in `memory/`; applies to new scanner trades and re-syncs open journal quantities. Optional default: `LOTS_PER_TRADE` in `.env`.
- **Risk scales with lots**: daily loss cap = **₹9,000 × lots** (2 lots → ₹18,000). Credit spread profit/stop targets scale with order quantity automatically.
- **Hard stop per trade: Rs 3,000 per lot** (times the lots the trade was opened with), on every open trade, buys and sells, paper and live. It is a trigger, not a guaranteed ceiling: exits are market orders, so a fast move can fill past it. See `docs/LIVE_PATH_AND_RISK_RULES.md`.
- Kill switch (**Live only**): **any 3 losing closed trades** in one IST day (wins in between do not reset it; changed 2026-10-24 from "3 in a row"), or daily realized loss hits the scaled cap. It stops new entries only: open trades keep their stops and are still squared off at 15:10. Paper mode is not blocked.
- `LIVE_INSTRUMENTS=NIFTY` (in `.env`): only the listed indices send real orders while Live; the others keep scanning and recording. Unset = all.
- ₹9,000 daily loss cap (per lot)
- Paper or Live via dashboard toggle
