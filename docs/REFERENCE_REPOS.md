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

## Deep reviews (2026-10-24)

### shiyu-coder/Kronos: a candlestick forecasting model

**What it is.** An open foundation model for candlesticks, trained on data from 45+ exchanges (AAAI 2026 paper).
A tokenizer turns each OHLCV bar into two coarse-to-fine discrete tokens; a decoder-only Transformer predicts the
next tokens; the output is turned back into forecast bars. Sampling is probabilistic (`T`, `top_p`,
`sample_count`; the outputs are averaged). MIT licence, about 43k stars, 7k forks. Models on Hugging Face under
`NeoQuasar/`: mini (4.1M parameters, 2048-bar context), small (24.7M, 512), base (102M, 512). The large model
(499M) is not released; the issue tracker is full of requests for it. Needs `torch>=2.0`; the small models run on a CPU.

**Code review.** The model code (`model/kronos.py` 662 lines, `module.py` 570) is readable and has no network, `eval`,
`pickle` or subprocess calls. Weights load as safetensors. Things to know:
- **Must call `.eval()` yourself.** With `huggingface_hub` below 2.0 (the repo even pins 0.33.1), loading leaves the
  model in *training mode*: dropout stays on, and the second-stage head stops depending on the first-stage token
  (upstream issue #415). Forecasts then change run to run and are worse. I hit this in my own first test run,
  caught it, and re-ran with `.eval()`. Any integration here must do the same (or require `huggingface_hub>=2`).
- **Windows hang report** (#403): `predict()` hanging after 20-40 calls in a loop on Windows with torch 2.11 and
  Python 3.14, the same stack as this machine. Plan for a timeout and a separate worker process if it is ever used live.
- **Data leakage in the normalisation window** was fixed upstream on 2026-04-11 (#227). The copy tested here is
  `67b630e`, which includes the fix.
- **Not safe to expose:** the demo web UI (`webui/app.py`) runs Flask with `debug=True` on `0.0.0.0:7070`, allows
  all origins, and has no login (#378). The fine-tuning scripts call `pickle.load` on data files (#377), which is
  only a risk if you load files from someone else. Don't run the web UI on any shared network.
- **Maintenance:** last code change 2026-04-13 (six months ago), 286 open issues, almost none answered.

**Evidence from other people (not mine; unverified, read with care).**
- AAPL daily, Kronos-mini, 1,800 rolling forecasts: worse than "tomorrow equals today" on price error;
  direction right 48.5-54.3% of the time (#354).
- Eight US stocks at 30 minutes: fine-tuning improved the training loss but not trading results; direction
  45-60%; mostly worse than the naive baseline in three of four periods (#355).
- 182 US stocks ranked cross-sectionally: information coefficient +0.022, t = 1.39 (not significant), does not
  survive costs (#375).
- Some comments claim "a small real edge" on 15-minute crypto. They give no data and read like promotion; not relied on.

**My own test on your data.** Kronos-small, inference mode, last 50 sessions of recorded 5-minute NIFTY, BANKNIFTY
and SENSEX candles, forecasting one hour ahead at 10:00, 11:30 and 13:00 IST, scored against "continue the last
hour's move" and "always up". See the result below.

**Result (finished 2026-10-24): no usable edge.** 450 forecasts (150 per index; last 50 sessions; Kronos-small in
inference mode, 3 sampled paths averaged; looking one hour ahead from 10:00, 11:30 and 13:00 IST).

| | Kronos right | "Continue the last hour" | "Always up" |
|---|---|---|---|
| NIFTY | 49.3% | 49.3% | 46.7% |
| BANKNIFTY | 51.3% | 46.7% | 46.7% |
| SENSEX | 51.3% | 50.7% | 46.7% |
| **All three** | **50.7% (+-4.6)** | 48.9% | 46.7% |

- 50.7% with a margin of +-4.6 points is a coin flip. The forecast also tracks the real move very weakly (correlation +0.05).
- Keeping only its most confident third did not help (48.7%); on SENSEX it was worse (40%).
- It beats "always up" only because the market fell over these weeks (up just 46.7% of the time); that is not skill.
- The by-time-of-day slices (48% at 10:00, 52% at 11:30 and 13:00) are within noise at 150 each.
- The average of about +7 index points per hour-long "trade" is before any cost, and the same test shows no reliable pattern
  behind it, so it should not be read as an edge.
- This matches the independent reports above (no reliable edge on stocks) and the earlier Chronos result.
- Limits of this test: one model size (small), one horizon (1 hour), 5-minute bars, 50 recent sessions. It rules out a
  strong edge, not a tiny one; any tiny edge would be smaller than the option costs.

**Verdict.** Do not wire Kronos in as a trading signal. If you ever want it for context only (as Chronos is), it must run
in inference mode and in a separate worker, per the notes above. Re-test only if a larger model (base, 102M) is worth a
day of CPU time; I would not expect a different answer.

### youpi-pg/YouPI-PG: a self-hosted UPI payment gateway (static review only; nothing was installed or run)

**What it is.** About 43,000 lines of JavaScript / Node 24 (plus an Android observer app). A merchant embeds a
checkout script; the customer verifies their phone with a WhatsApp OTP and pays to a UPI QR. The gateway decides the
payment arrived by reading the receiving account's bank SMS (via an Android app) and Gmail alerts, matching amount
and timing in a one-payment-at-a-time queue. Zero fees, direct to your own bank account. Active (pushed 2026-10-22).

**What is done well.**
- Secrets: every token comparison is constant-time; first-run secrets are random and stored mode 0600; tokens are
  accepted only in the `Authorization` header, never in URLs; separate keys for device credentials, blind indexes
  and internal calls; "is this call from inside the machine" fails closed.
- Developer simulators that can inject fake bank messages are blocked in production unless explicitly enabled.
- OTPs: 6 digits from a cryptographic generator, 5-minute expiry, 5 wrong tries per code, throttled per phone number
  and against number scanning; stored encrypted (AES-256-GCM) for existing customers.
- The SMS parser was hardened against slow-regex attacks (whitespace collapsed, 4,096-character cap); duplicate
  bank references are rejected by a database unique constraint; database access is parameterised (no string-built SQL);
  no `eval`; very few dependencies (`berryprotocol`, `qrcode`).
- Real engineering process: CodeQL, `npm audit`, gitleaks, 40 test files, Docker, written architecture docs.

**What worries me, most serious first.**
1. **The proof of payment is a text message.** The SMS filter accepts any sender code made of letters and numbers
   (`verification-pipeline.js`, stage 2: "any pure alphabetic or alphanumeric string of any length"). Alphanumeric
   sender names such as "HDFCBK" can be set by anyone using a bulk-SMS service, so a forged "Rs 500 credited, UPI Ref
   123456789012" message can pass that filter. Later checks (amount, timing, queue slot, the phone app's
   own signature) narrow it, but a gateway whose "paid" status can be triggered by a text is a different thing from one
   told by the bank. I have not tried to exploit it; this is from reading the code.
2. **Email path trusts the From header.** No SPF, DKIM or DMARC result is checked anywhere in the code. The domain
   allow-list (hdfcbank.net etc.) is only as good as the mail provider's own spoof filtering.
3. **WhatsApp OTP uses an unofficial library.** `berryprotocol` is not Meta's WhatsApp Business API. On npm it is a
   "facade package" created 2026-05-13 with no repository link in its metadata. Expect number bans and a supply-chain
   risk. The service also tries to load it from hard-coded paths on the author's own `D:\` drives
   (`whatsapp-berry.service.js`), a leftover that should not be in a release.
4. **Licence is unclear.** `package.json` says `"license": "Commercial"`, the README says "see LICENSE", and no
   `LICENSE` file exists in the repo. Treat it as not reusable without the owner's written permission.
5. **By its own README it is experimental,** not approved by NPCI or any bank, with a "20 payments a day per account"
   guideline and a warning never to treat its status as proof of settlement.
6. **Smaller points:** API allows all origins (`Access-Control-Allow-Origin: *`; tokens are headers, so this is
   less dangerous than it sounds); several 2,000-line route files; SQLite and a single process, so no high availability.

**Verdict.** Better written than most hobby payment code, but not a basis for taking subscriber money: payment
confirmation by text message, an unofficial WhatsApp channel, an unclear licence and an experimental label. Use a
licensed payment provider for the subscription phase. The checkout flow and the queue idea are fine to study.

*Update this file whenever a new repo is shared.*
