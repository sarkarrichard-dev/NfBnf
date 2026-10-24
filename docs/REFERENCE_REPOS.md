# Reference repositories

Every GitHub repository Richard has shared while building Algo BNF / QuantHawk, with the date it was
first shared and what role it has. Compiled 2026-10-24 from Richard's own messages across the project's
Claude sessions plus the project notes. Rule of thumb: study a repo before designing a feature from scratch;
never copy wholesale and never vendor a new one without asking.

"Outcome" is only filled in where one was actually recorded. Where it says *not recorded*, the repo was shared
but no decision was written down; ask before assuming it was adopted or rejected.

## In use

| Repo | First shared | Role |
|---|---|---|
| [marketcalls/openalgo](https://github.com/marketcalls/openalgo) | 2026-08-28 | Vendored read-only submodule at `reference/openalgo/`. First stop for any Dhan protocol detail (websocket packet layout, quotes, order payloads). It does not use Dhan's `/optionchain`, so option-chain fields come from Dhan's own docs and live responses. Also holds the Delta Exchange connector the crypto section was ported from. |
| [sarkarrichard-dev/NfBnf](https://github.com/sarkarrichard-dev/NfBnf) | 2026-09-09 | This project's own (private) repository. |
| [amazon-science/chronos-forecasting](https://github.com/amazon-science/chronos-forecasting) | 2026-10-13 | Time-series forecasting model. Tested 2026-10-14: direction was a coin flip. Integrated as `index_ai/forecast_chronos.py` (context for the trade brain, `ENABLE_CHRONOS_CONTEXT`); advisory, not a trigger. |

## Reference for later phases

| Repo | First shared | Role |
|---|---|---|
| [marketcalls/openbull](https://github.com/marketcalls/openbull) | 2026-09-23 | Multi-user, multi-broker Indian options platform (Postgres, one adapter per broker). Reference for the broker-interface and subscriber / multi-tenant phases. Not vendored. |
| [plausible/analytics](https://github.com/plausible/analytics) | 2026-09-15 | Website-visitor analytics, not trading analytics. Parked for the subscription phase ("are people using the dashboard?"). |
| [OpenBB-finance/OpenBB](https://github.com/OpenBB-finance/OpenBB) | 2026-09-15 (named in chat) | Research / fundamentals / screener terminal. Wanted for the planned "investing section" (broad NSE stock scan, short- and long-term levels). Adds nothing for the existing technical lanes. |
| [dhan-oss/DhanHQ-py](https://github.com/dhan-oss/DhanHQ-py) | 2026-08-28 | Dhan's official Python client; protocol reference. |
| [delta-exchange/python-rest-client](https://github.com/delta-exchange/python-rest-client) | 2026-09-02 | Delta Exchange's official REST client; reference for the crypto section's API calls. |
| [sarkarrichard-dev/ROVER-algo-trader](https://github.com/sarkarrichard-dev/ROVER-algo-trader) | 2026-08-28 | Richard's earlier algo-trading repository. |

## Considered and rejected

| Repo | First shared | Why |
|---|---|---|
| [bitwarden/server](https://github.com/bitwarden/server) | 2026-09-15 | Asked whether it could hold each subscriber's broker credentials. It is a full password-manager product; far too heavy for the job. Use AWS Secrets Manager (or field-level encryption in the app's Postgres) instead. |

## Shared, no decision recorded

Shared 2026-09-15 as a batch of trading repositories to assess (OpenBB above came out of this list):
[freqtrade/freqtrade](https://github.com/freqtrade/freqtrade),
[freqtrade/freqtrade-strategies](https://github.com/freqtrade/freqtrade-strategies),
[polakowo/vectorbt](https://github.com/polakowo/vectorbt),
[mementum/backtrader](https://github.com/mementum/backtrader),
[hummingbot/hummingbot](https://github.com/hummingbot/hummingbot),
[ccxt/ccxt](https://github.com/ccxt/ccxt),
[AI4Finance-Foundation/FinRL](https://github.com/AI4Finance-Foundation/FinRL),
[TauricResearch/TradingAgents](https://github.com/TauricResearch/TradingAgents).
Useful idea noted from freqtrade: backtest / live code parity.

Shared later, outcome not recorded:

| Repo | First shared |
|---|---|
| [paperswithbacktest/awesome-systematic-trading](https://github.com/paperswithbacktest/awesome-systematic-trading) | 2026-09-17 |
| [nautechsystems/nautilus_trader](https://github.com/nautechsystems/nautilus_trader) | 2026-09-18 |
| [ErTasselli/OpenTerminal](https://github.com/ErTasselli/OpenTerminal) | 2026-09-19 |
| [nextlevelbuilder/ui-ux-pro-max-skill](https://github.com/nextlevelbuilder/ui-ux-pro-max-skill) | 2026-09-21 |
| [goldspanlabs/optopsy](https://github.com/goldspanlabs/optopsy) | 2026-09-23 |
| [buzzsubash/algo_trading_strategies_india](https://github.com/buzzsubash/algo_trading_strategies_india) | 2026-09-23 |
| [goldspanlabs/optopsy-mcp](https://github.com/goldspanlabs/optopsy-mcp) | 2026-09-30 |
| [0xethanq/astra-quant-agent](https://github.com/0xethanq/astra-quant-agent) | 2026-10-03 |

Only *suggested* in a pasted chat from another Claude window, so background reading, not repos Richard added:
QuantConnect/Lean, microsoft/qlib, stefan-jansen/machine-learning-for-trading, ranaroussi/quantstats
(quantstats' per-strategy performance tearsheet is the idea worth borrowing).

---

## Reviews added 2026-10-24

### shiyu-coder/Kronos — a candidate worth testing

- **What it is:** an open foundation model for candlestick (K-line) data, trained on 45+ exchanges, accepted at
  AAAI 2026. It turns OHLCV bars into tokens and forecasts the next bars, with probabilistic sampling
  (`T`, `top_p`, `sample_count`). MIT licence, about 43k stars, Python. Last pushed 2026-04-13.
- **Models (Hugging Face, `NeoQuasar/...`):** Kronos-mini (4.1M params, 2048-bar context), Kronos-small (24.7M, 512),
  Kronos-base (102M, 512). Kronos-large (499M) is not released. The small ones run on a CPU. Needs `torch>=2.0`.
- **Fit with Algo BNF:** it takes candles directly, which is closer to what the scanner already has than
  Chronos (which sees only a close-price series). It would slot in where `forecast_chronos.py` sits today.
  `volume` / `amount` are optional; index candles from Dhan carry no volume, so it would run on OHLC only.
- **Caveats:** the repo's published results are benchmark claims, not evidence about NIFTY / BANKNIFTY / SENSEX
  after Indian option costs. Chronos on the same data was a coin flip, so expect little until measured. The
  models were trained on bars from a different era and instrument mix.
- **Suggested next step (not done):** replay it on the recorded 5m index candles (`memory/candles/`) and measure
  direction hit-rate against a naive baseline, per index. If it holds up, wire it in paper-only as extra
  context and stamp it on each trade so forward evidence builds, with the honest backtest result shown beside it.

### youpi-pg/YouPI-PG — not suitable for taking subscriber payments

- **What it is:** a self-hosted UPI payment gateway in JavaScript / Node (v24+): dynamic QR checkout, WhatsApp OTP,
  and "payment detection" by reading bank SMS and Gmail alerts. Maintained by Zenuxs, originally by Gaurav
  (`gxurav1710`). Active (last push 2026-10-22), about 2.4k stars.
- **Its own warnings:** the README calls it an experimental research project, not NPCI-approved, audited or
  production-ready; says not to use it for critical or high-value payments; suggests no more than 20 payment
  attempts per day per receiving account; and says payment status must be reconciled against the bank's records.
- **Other problems for us:** GitHub detects no licence file, so there is no stated right to reuse the code.
  It works by parsing bank SMS / email, which means handling sensitive data and trusting a text match as proof of
  payment. Collecting money from subscribers through personal receiving accounts would also sit badly with the
  regulatory side of distributing an algo in India (SEBI), which the project already needs counsel for.
- **Recommendation:** do not use it for the subscription phase. When billing comes up, use a licensed payment
  provider with proper subscription and refund handling. At most, the checkout design is something to look at.

*Update this file whenever a new repo is shared.*
