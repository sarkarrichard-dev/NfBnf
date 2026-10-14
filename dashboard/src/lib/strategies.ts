/** The strategy catalog.
 *
 *  The set of strategies is fixed and small (three crypto engines + the two
 *  index lanes), so it lives here rather than behind an endpoint. Each entry
 *  mirrors the frozen config dataclass in `crypto/strategies/*.py` /
 *  `index_ai/` so the Builder can render a parameter form and the "READS"
 *  sentence without a round-trip. Live status is layered on at render time
 *  from `/api/{futures,crypto}/status` (index options report via Trade History).
 *
 *  When Phase 4 adds per-user custom strategies, this becomes the seed list
 *  and saved permutations come from the user store.
 */

export type ParamGroup = 'market' | 'signal' | 'risk'

export type ParamDef = {
  key: string
  label: string
  group: ParamGroup
  type: 'int' | 'float' | 'bool' | 'select'
  default: number | boolean | string
  min?: number
  max?: number
  step?: number
  options?: string[]
  hint?: string
}

export type StrategyDef = {
  id: string
  name: string
  kind: 'crypto' | 'index'
  /** which lane / status block reports it */
  statusKey: 'ny_n_break' | 'ichimoku' | 'ak_roxx_pro' | 'cpr_trend' | 'rsi_adx_trend' | 'smc_retest_4h' | 'alphatrend_4h' | 'index_options' | 'futures'
  engine: string
  instrument: string
  timeframe: string
  blurb: string
  /** buy vs sell nature — the only mechanic shown when internals are redacted */
  side: 'buying' | 'selling' | 'mixed'
  /** one deliberately vague line shown in place of blurb/engine/params when
   *  HIDE_STRATEGY_INTERNALS is on (shared team view) */
  teaser: string
  /** plain-English template; {tokens} are param keys */
  reads: string
  /** backtest headline, already measured — see crypto/strategies/RESULTS.md */
  backtest?: { window: string; net: string; trades: number; note?: string }
  /** default-on in the paper lane? */
  paperDefault: boolean
  /** exposed in the Builder (index lanes tune via .env, not here) */
  builder: boolean
  params: ParamDef[]
}

const TRAIL: ParamDef[] = [
  { key: 'stop_pnl_pct', label: 'Initial stop', group: 'risk', type: 'float', default: 10, min: 2, max: 40, step: 1, hint: '% of P&L on margin — price-based stops are meaningless at 100×' },
  { key: 'ratchet_step_pnl_pct', label: 'Ratchet step', group: 'risk', type: 'float', default: 5, min: 1, max: 20, step: 1, hint: 'every N% of peak P&L lifts the stop by N%' },
  { key: 'tp_trigger_pnl_pct', label: 'Profit-floor trigger', group: 'risk', type: 'float', default: 25, min: 5, max: 100, step: 5 },
  { key: 'peak_trail_pnl_pct', label: 'Peak trail', group: 'risk', type: 'float', default: 2, min: 1, max: 10, step: 1 },
]

export const STRATEGIES: StrategyDef[] = [
  {
    id: 'ny_n_break',
    name: 'NY N-Break',
    kind: 'crypto',
    statusKey: 'ny_n_break',
    engine: 'EMA25 + VWAP bias · first-swing re-break',
    instrument: 'BTC / ETH perp',
    timeframe: '5m entry · 15m exit',
    side: 'buying',
    teaser: 'Intraday momentum entries on BTC/ETH perps with a trailing exit.',
    blurb:
      'The "6 PM" strategy, now around the clock. Bias needs price on one side of both EMA25 and VWAP; entry is a closing-basis re-break of the first swing after a retrace — the "N" shape. Exit watches the 15m structure or the P&L trail. Still trades the NY hours as before; the window gate is off by default (CRYPTO_NBREAK_ALLROUND).',
    reads:
      'In the NY session, when price closes above both EMA{ema_len} and VWAP, arm on the first swing high; enter long when it re-breaks. Up to {max_trades_per_session} trades/session. Trail the stop {stop_pnl_pct}% on margin.',
    backtest: { window: 'paper since 2026-09', net: 'paper lane', trades: 0, note: 'live paper — no backtest replay (session-scoped)' },
    paperDefault: true,
    builder: true,
    params: [
      { key: 'ema_len', label: 'EMA length', group: 'market', type: 'int', default: 25, min: 8, max: 100 },
      { key: 'swing_left', label: 'Swing left bars', group: 'signal', type: 'int', default: 5, min: 2, max: 15 },
      { key: 'swing_right', label: 'Swing right bars', group: 'signal', type: 'int', default: 2, min: 1, max: 10 },
      { key: 'exit_swing_left', label: 'Exit swing left', group: 'signal', type: 'int', default: 5, min: 2, max: 15 },
      { key: 'exit_swing_right', label: 'Exit swing right', group: 'signal', type: 'int', default: 2, min: 1, max: 10 },
      { key: 'max_trades_per_session', label: 'Max trades / session', group: 'risk', type: 'int', default: 3, min: 1, max: 10 },
      ...TRAIL,
    ],
  },
  {
    id: 'ichimoku',
    name: 'Ichimoku Cloud',
    kind: 'crypto',
    statusKey: 'ichimoku',
    engine: 'Tenkan/Kijun cross · cloud filter',
    instrument: 'BTC / ETH perp',
    timeframe: '15m',
    side: 'buying',
    teaser: 'Trend-following entries on BTC/ETH perps with a trailing exit.',
    blurb:
      'Classic Ichimoku trend-following. Long when the conversion line crosses above the base line with price above the cloud; mirrored for shorts. The shared P&L trailing engine handles the exit.',
    reads:
      'On the 15m frame, go long when Tenkan({conversion}) crosses above Kijun({base}) and price is above the {span_b}-period cloud. Trail the stop {stop_pnl_pct}% on margin.',
    backtest: { window: '2026 candle history', net: 'dormant', trades: 0, note: 'kept as an indicator lane; not enabled live' },
    paperDefault: false,
    builder: true,
    params: [
      { key: 'conversion', label: 'Conversion (Tenkan)', group: 'signal', type: 'int', default: 9, min: 5, max: 30 },
      { key: 'base', label: 'Base (Kijun)', group: 'signal', type: 'int', default: 26, min: 10, max: 60 },
      { key: 'span_b', label: 'Span B', group: 'signal', type: 'int', default: 52, min: 20, max: 120 },
      { key: 'displacement', label: 'Displacement', group: 'market', type: 'int', default: 26, min: 10, max: 60 },
      ...TRAIL,
    ],
  },
  {
    id: 'ak_roxx_pro',
    name: 'AK Roxx Pro',
    kind: 'crypto',
    statusKey: 'ak_roxx_pro',
    engine: '5m · SMA channel + EMA + PEMA ribbon + 1H CPR',
    instrument: 'BTC / ETH perp',
    timeframe: '5m',
    side: 'buying',
    teaser: 'Confluence trend entries on BTC/ETH perps; exits on the channel break.',
    blurb:
      'A faithful port of the "AK Roxx" TradingView indicator (Alpha 1), verified line-for-line against the portal\'s own signal engine. Enters on the first bar eight reads line up: both SMA(8) channel bands rising, close above the upper band and the prior close, EMA7 > EMA14 with both rising, close beyond the previous hour\'s CPR, and the 13/21/34 PEMA ribbon stacked and sloping. Exits — the whole exit — on the first bar that closes back below SMA(8) of the lows (a short exits above SMA(8) of the highs). No target, no fixed stop. An optional gate requires the portal\'s "Alpha 2" (15-bar break + Choppiness + Supertrend) to agree.',
    reads:
      'Long when SMA({upper_len}) highs and SMA({lower_len}) lows are both rising, close is above the upper band and the prior close, EMA{ema_short} > EMA{ema_long} (both rising), the {pema_fast}/{pema_mid}/{pema_slow} PEMA ribbon is stacked & sloping up, and close is above the 1H CPR. Exit the first bar close falls back below SMA({lower_len}) of the lows.',
    backtest: { window: 'pending re-backtest', net: 'paper lane', trades: 0, note: 'faithful port verified 2026-09-11; earlier backtests were on wrong exit logic — void' },
    paperDefault: true,
    builder: true,
    params: [
      { key: 'upper_len', label: 'Channel — SMA of highs', group: 'market', type: 'int', default: 8, min: 4, max: 30 },
      { key: 'lower_len', label: 'Channel — SMA of lows', group: 'market', type: 'int', default: 8, min: 4, max: 30 },
      { key: 'ema_short', label: 'Fast EMA', group: 'signal', type: 'int', default: 7, min: 3, max: 20 },
      { key: 'ema_long', label: 'Slow EMA', group: 'signal', type: 'int', default: 14, min: 8, max: 40 },
      { key: 'pema_fast', label: 'PEMA fast', group: 'signal', type: 'int', default: 13, min: 5, max: 30 },
      { key: 'pema_mid', label: 'PEMA mid', group: 'signal', type: 'int', default: 21, min: 10, max: 50 },
      { key: 'pema_slow', label: 'PEMA slow', group: 'signal', type: 'int', default: 34, min: 20, max: 90 },
      { key: 'slope_lookback', label: 'Slope lookback (bars)', group: 'signal', type: 'int', default: 1, min: 1, max: 5 },
      { key: 'require_beyond_cpr', label: 'Require beyond 1H CPR', group: 'signal', type: 'bool', default: true },
      { key: 'require_alpha2_agree', label: 'Require Alpha 2 to agree', group: 'signal', type: 'bool', default: false },
      ...TRAIL,
    ],
  },
  {
    id: 'cpr_trend',
    name: 'CPR Trend',
    kind: 'crypto',
    statusKey: 'cpr_trend',
    engine: '5m · CPR + EMA + Supertrend (Indian-index signal)',
    instrument: 'BTC / ETH / SOL / PAXG / XRP / BNB perp',
    timeframe: '5m setup · 15m trend',
    side: 'buying',
    teaser: 'The same directional trend signal already live on NIFTY/BANKNIFTY/SENSEX, MCX and 20 NSE stock futures — reused as-is on crypto to see if it holds up here too.',
    blurb:
      'Richard, 2026-09-14: "can we use the same strategies that\'s working in the Indian market for the crypto." Runs the exact same CPR + EMA + Supertrend engine as the Indian indices, MCX commodities and stock futures — no crypto-specific tuning. Trend read on the 15m frame (CPR bias, EMA, Supertrend must all agree); entry on the 5m frame is a reclaim of the 5m EMA in the trend direction. Exit uses crypto\'s own P&L-based trailing stop, not the Indian point-based stop, so it is judged on the same percent-of-margin basis as every other crypto strategy. Runs alongside the existing crypto strategies, not instead of them — tracked separately per (strategy, instrument) so it earns its place on the evidence, not on a handful of early trades.',
    reads:
      'On the 15m frame, only trade when CPR bias, EMA and Supertrend all agree on direction. On the 5m frame, enter on a fresh reclaim of the EMA in that direction (skipped if price is already too extended past it). Trail the stop {stop_pnl_pct}% on margin.',
    backtest: { window: 'paper since 2026-09-14', net: 'paper lane', trades: 0, note: 'brand new — being watched, not yet judged' },
    paperDefault: true,
    builder: true,
    params: [...TRAIL],
  },
  {
    id: 'rsi_adx_trend',
    name: 'RSI + ADX Trend',
    kind: 'crypto',
    statusKey: 'rsi_adx_trend',
    engine: '1h · RSI momentum + EMA cross + ADX trend filter',
    instrument: 'BTC / ETH / SOL perp only',
    timeframe: '1h',
    side: 'buying',
    teaser: 'A decades-old simple forex system (RSI crossing its own midpoint, confirmed by an EMA cross, gated so it only fires in a real trend) — pulled from a public strategy repo and re-tested here. Backtested net-positive on BTC/ETH/SOL, net-negative on the other three coins, so it only trades those three.',
    blurb:
      'Richard, 2026-09-15: asked to look through a list of trading GitHub repos and pull out concrete ideas. Adapted from freqtrade-strategies\' "hlhb" ("Huck Loves Her Bucks", a long-standing simple forex trend system) — most of that repo is either indicators already used here or numbers hyperopted to one backtest window, but this entry logic is genuinely different from anything else on this platform: RSI crossing back above/below its own 50 midpoint, confirmed by a fast/slow EMA cross on the same bar, gated by ADX so it only fires when a real trend exists rather than in chop. The original\'s overfit ROI table and stoploss were dropped entirely — this exits through the same P&L trailing stop as every other crypto strategy, for a fair comparison, and trades both directions (the original was long-only). Backtested net-positive on BTC/ETH/SOL and net-negative on PAXG/XRP/BNB — the same per-instrument split already seen with NY N-Break — so the lane hardcodes it to just the three coins where it actually tested positive, not the full crypto symbol list.',
    reads:
      'Enter when RSI({rsi_period}) crosses its 50 midpoint, EMA{ema_fast}/EMA{ema_slow} cross the same direction on the same bar, and ADX({adx_period}) is above {adx_min} (a real trend, not chop). Exit on the trailing stop or the mirror-image signal. BTC/ETH/SOL only.',
    backtest: { window: '150d, real Delta prices', net: '+$141 on BTC/ETH/SOL, -$178 on PAXG/XRP/BNB', trades: 254, note: 'net-negative on the full 6-symbol universe — restricted to the three symbols where it actually works' },
    paperDefault: true,
    builder: true,
    params: [
      { key: 'rsi_period', label: 'RSI period', group: 'signal', type: 'int', default: 10, min: 5, max: 30 },
      { key: 'ema_fast', label: 'Fast EMA', group: 'signal', type: 'int', default: 5, min: 3, max: 20 },
      { key: 'ema_slow', label: 'Slow EMA', group: 'signal', type: 'int', default: 10, min: 5, max: 40 },
      { key: 'adx_period', label: 'ADX period', group: 'signal', type: 'int', default: 14, min: 5, max: 30 },
      { key: 'adx_min', label: 'Min ADX (trend filter)', group: 'signal', type: 'int', default: 25, min: 10, max: 50 },
      ...TRAIL,
    ],
  },
  {
    id: 'smc_retest_4h',
    name: 'SMC Break + Retest (4h)',
    kind: 'crypto',
    statusKey: 'smc_retest_4h',
    engine: '4h · swing break of structure, limit order at the broken level',
    instrument: 'BTC / ETH / SOL / XRP / BNB / DOGE perp',
    timeframe: '4h',
    side: 'buying',
    teaser: 'A slow structure strategy on 4-hour candles that waits for a pullback to a broken level with a resting limit order. Paper only while it proves itself.',
    blurb:
      'Richard, 2026-10-14: re-tested the Smart Money Concepts ideas with realistic execution (limit orders, maker fees, 1h and 4h candles). Of everything tested only this survived: when the 4h chart breaks a swing high or low, a limit order rests at the broken level; stop at the opposite swing extreme, target twice the risk. Entries and target fills pay the cheaper maker fee; stops pay the taker fee plus slippage. Backtest +$13.95 per $1,000 trade over 91 trades with both halves of the history positive, but it is a handful of trades a week and the result is marginal (t-stat 0.7 to 2.8 across swing sizes). PAPER ONLY: the live executor cannot send limit orders yet, so it never trades real money even if it clears the readiness bar.',
    reads: 'On a closed 4h candle, when price breaks a swing high or low, rest a limit at the broken level for up to 20 bars. Stop at the opposite swing extreme, target 2R, out after 100 bars.',
    backtest: { window: '18 months, 7 coins, 4h, limit entries', net: '+$13.95/trade', trades: 91, note: 'marginal; judged forward on paper' },
    paperDefault: true,
    builder: false,
    params: [],
  },
  {
    id: 'alphatrend_4h',
    name: 'AlphaTrend Flips (4h)',
    kind: 'crypto',
    statusKey: 'alphatrend_4h',
    engine: '4h · AlphaTrend (multiplier 4) flip, limit order at the signal close',
    instrument: 'BTC / ETH / SOL / XRP / BNB / DOGE perp',
    timeframe: '4h',
    side: 'buying',
    teaser: 'A trend-flip indicator on 4-hour candles with a safety stop. Fragile in testing, so it is paper only and judged on forward results.',
    blurb:
      'Richard, 2026-10-06 (Pine script) re-tested 2026-10-14 with limit entries on 4h candles. Positive only when the indicator multiplier is 3 or higher (1.5 to 2.5 lose), which is why it is called fragile. Mult 4 with a 4% safety stop: +$39 per $1,000 trade over 65 trades, 6 of 7 coins positive, but the settings were picked from a small grid so expect it to come in lower. A flip rests a limit at the signal close; an opposite flip exits at the next open. PAPER ONLY.',
    reads: 'On a closed 4h candle with a BUY or SELL flip, rest a limit at that close for up to 2 bars. Exit on the opposite flip at the next open or a 4% safety stop.',
    backtest: { window: '18 months, 7 coins, 4h, limit entries', net: '+$39/trade (mult 4, 4% stop)', trades: 65, note: 'fragile: best of a small grid' },
    paperDefault: true,
    builder: false,
    params: [],
  },
  {
    id: 'index_options',
    name: 'Index Options',
    kind: 'index',
    statusKey: 'index_options',
    engine: 'CPR + EMA + Supertrend + OI · 1:1 index-point trail exits',
    instrument: 'NIFTY · BANKNIFTY · SENSEX',
    timeframe: 'buy fast · sell 5m setup + 15m trend',
    side: 'mixed',
    teaser: 'Directional index-options entries on NIFTY / BANKNIFTY / SENSEX — both buying and selling — routed through the live executor. P&L in Trade History.',
    blurb:
      'The live index-options engine. Buying: single-leg entries, needs 60% confidence plus real open-interest and liquidity support. Selling: 2-leg hedged credit spreads timed off the 5-minute setup and 15-minute trend, with the stop following the index point for point. A choppy-market brake and a per-index cost check both hold back the sell side when the odds are bad; BANKNIFTY spreads stay switched off. Every trade runs through the same order executor and lands in Trade History.',
    reads: 'Tuned through Settings → Strategy tuning (.env), not the Builder. P&L is in Trade History / Reports (source: index).',
    backtest: { window: 'full history', net: 'net-negative after costs', trades: 0, note: 'broker charges eat the edge — see strategy-findings' },
    paperDefault: true,
    builder: false,
    params: [],
  },
  {
    id: 'futures',
    name: 'Index Futures',
    kind: 'index',
    statusKey: 'futures',
    engine: 'CPR + EMA + Supertrend',
    instrument: 'NIFTY · BANKNIFTY · SENSEX',
    timeframe: '5m',
    side: 'buying',
    teaser: 'Directional index-futures entries on NIFTY / BANKNIFTY / SENSEX. Paper only.',
    blurb:
      'The index futures paper lane — the same directional signal as the options lane, expressed as an outright futures position. Paper only.',
    reads: 'Tuned through Settings → Strategy tuning (.env), not the Builder.',
    paperDefault: true,
    builder: false,
    params: [],
  },
]

export const byId = (id: string) => STRATEGIES.find((s) => s.id === id)

/** The one mechanic left visible when internals are redacted. */
export function sideLabel(def: StrategyDef): string {
  // 'futures' is also kind:'index' (same instruments, same signal) but it's
  // an outright long/short position, never an option leg — it was falling
  // through to the options branch below and showing "Option buying", which
  // is simply wrong for a futures strategy.
  if (def.kind === 'index' && def.id !== 'futures') {
    return def.side === 'selling'
      ? 'Option selling'
      : def.side === 'mixed'
        ? 'Option buying & selling'
        : 'Option buying'
  }
  return 'Directional (long / short)'
}

/** Fill {tokens} in a `reads` template from a param-value map. */
export function renderReads(tpl: string, values: Record<string, number | boolean | string>): string {
  return tpl.replace(/\{(\w+)\}/g, (_, k) => String(values[k] ?? `{${k}}`))
}
