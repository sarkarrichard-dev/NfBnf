# PEMA + pivots on the OI-flow trades: test result (2026-10-24)

**Question (Richard):** would combining the PEMA ribbon with pivots make a better strategy?
**Answer, in one line:** not proven. Used as a *veto* it does nothing useful; used as a "trend is present" *agree* check on the OI-flow
sells it hints at a small gain that is not statistically distinguishable from luck; as a strategy of its own it is worse than OI flow and
earns only on the short side. Nothing was changed live.

## How it was tested

- `python -m scripts.lab_pema_pivot` (tests in `tests/test_lab_pema_pivot.py`): the existing strategy lab replays recorded option chains,
  buying at the ask and selling at the bid, with real Dhan charges, 1 lot, the live 1:1 index trails, 20 recorded sessions
  (23 Sep to 19 Oct), NIFTY + BANKNIFTY + SENSEX.
- **Features (no look-ahead):** PEMA = three EMAs of typical price on 5-minute bars, stacked and sloping (`pemaA` = 13/21/34 as in AK Roxx
  Pro; `pemaB` = 21/34/55 with an 8-bar slope as in the earlier PivotBoss test). Pivots = previous day's classic pivot and CPR:
  +1 above both, -1 below both, 0 inside the CPR. Only bars fully closed at the snapshot are used (a test proves it).
- **Baselines:** the OI-flow credit-spread sell (`oi_bias_spread`) and the OI-agrees buy (`live_buy_oi_agrees`).
- **19 candidates** (5 feature sets x agree-sell / veto-sell / agree-buy, plus 4 stand-alone). All are reported, not only the good ones.

## Results (net after charges, 20 sessions)

| Candidate | Trades | Win | Net | vs baseline | Reads as |
|---|---|---|---|---|---|
| **Baseline: OI-flow sell** | 42 | 50% | **+Rs 10,605** | | long +5.3k, short +5.3k |
| Sell, only when **pivots agree** | 30 | 60% | +13,321 | **+2.7k** (95% range -3.7k to +10.5k) | best hint, not significant |
| Sell, only when pemaA + pivots agree | 30 | 60% | +13,127 | +2.5k (-4.0k to +10.3k) | same idea |
| Sell, only when pemaB agrees | 32 | 56% | +11,556 | +1.0k (-11k to +14k) | noise |
| Sell, **skip when pivots oppose** (veto) | 41 | 49% | +8,689 | -1.9k | worse |
| Sell, skip when pemaB opposes (veto) | 42 | 55% | +11,298 | +0.7k (-1.6k to +3.3k) | noise |
| Sell, pemaA veto | 42 | 50% | +10,605 | 0 | pemaA never opposed an entry |
| **Stand-alone** PEMA-A + pivots sell | 70 | 37% | +7,115 | -3.5k | long -5.3k, short +12.4k |
| **Stand-alone** PEMA-B + pivots sell | 68 | 34% | +2,597 | -8.0k | long -8.7k, short +11.3k |
| **Baseline: OI-agrees buy** | 20 | 45% | **+Rs 6,032** | | |
| Buy + any PEMA / pivot agree | 20 | 45% | +5.9k to +6.8k | -0.1k to +0.7k | no change: these buys already agree |
| **Stand-alone** PEMA-A + pivots buy | 80 | 48% | +11,339 | | long +1.6k, short +9.7k |
| **Stand-alone** PEMA-B + pivots buy | 80 | 45% | +14,903 | | long -3.1k, short +18.0k |

The baseline's own 42 sell trades, sorted by what the feature said at entry:

| Feature said | pivots | pemaB | pemaA |
|---|---|---|---|
| Agrees with the trade | 26 trades, +Rs 9,965 (+383 each) | 20 trades, +14,872 (+744 each) | 31 trades, +10,733 |
| Neutral (inside CPR / ribbon tangled) | 11 trades, **-2,347** | 18 trades, **-5,469** | 11 trades, -128 |
| Opposes the trade | 5 trades, +2,987 | 4 trades, +1,201 | 0 |

## What it means

1. **Do not use PEMA or pivots as a veto.** Trades that go *against* them did fine (a handful, but positive). The trades that lose are the
   ones with *no* trend signal (inside the CPR, tangled ribbon). So if anything, the useful form is "only trade when a trend is
   confirmed" (an agree check), which is the same lesson as the existing chop / range-day gates.
2. **That agree check is a hint, not a result.** +Rs 2.7k on 30 trades has a 95% range of -3.7k to +10.5k and was better on 3 days and worse
   on 3. 19 candidates were tried, so one or two looking good by luck is expected; none cleared even that loose bar.
3. **As a strategy by itself it is not robust.** It earns only on the short side (+12k to +18k) and loses on the long side. That is
   "short a falling market", not an edge. The OI-flow sell earns +5.3k on both sides at 50% win each. The stand-alone buys also miss
   Richard's 65% win-rate bar for option buying (48% and 45%).
4. **Buys:** OI-agrees buys already point the same way as the trend, so adding PEMA or pivots changes nothing.
5. **Limits:** 20 sessions, one regime (a mild downtrend: NIFTY -2.0%, BANKNIFTY -1.8%, SENSEX -0.9% over the window), 42 and 20 baseline
   trades. Mixed with the earlier 2026-09 PEMA-pullback backtest (net -Rs 19 lakh over 10,311 trades on the old price model), it adds no
   case for building a PEMA + pivot strategy.

## Next step (done 2026-10-24)

`x_sell_pivot_agree` is now a **default strategy-lab candidate** (`index_ai/strategy_lab.py`: the pivot read `_pivot_levels` /
`_pivot_dir`, the rule `_pivot_agree`), so it appears in the dashboard's Strategy Lab and collects a verdict on every new recorded day.
It is paper-only like every lab candidate: it places no order and changes no live setting. On the 20 sessions it reproduces the research
exactly (30 trades, +Rs 13,321 vs +Rs 10,605 for the plain OI-flow sell). Its verdict stays COLLECTING until 30 trades and 14 days.

Promote it to the live sell lane only if, with 30+ filtered trades, it is still ahead of `oi_bias_spread` and the gain shows up on both
long and short trades. Re-run `python -m scripts.lab_pema_pivot` every two weeks for the full comparison.
