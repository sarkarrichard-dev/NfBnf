# QuantHawk / Algo BNF: deep review and the road from MVP to a real product

Reviewed 2026-10-24 against the code on `main` (commit `f5794b4` plus this document). Everything below was
checked in the code or the data on disk; where something is an estimate or needs a lawyer, it says so.
Plain language first, file locations in brackets for the developer.

---

## 1. The short version

1. **The engineering is much better than a typical MVP.** Real safety locks around real money, honest cost
   modelling, 1,100 passing tests, clean linting, and a habit of killing ideas that don't work.
2. **The biggest risk is not a bug, it's that the money-making part is unproven.** The trade journal holds
   **183 paper trades, all paper, net about -Rs 17,600**. There is no live-money trade in the journal. Only a
   few narrow slices (NIFTY credit selling, NIFTY buys) look slightly positive, on small samples.
3. **There are real bugs to fix first** (section 4): a closing endpoint that can mark a live trade closed at
   Rs 0 when the broker call fails, eight-plus endpoints that freeze the whole app while waiting on the broker,
   and an API that has no protection of its own when the optional dashboard password isn't set.
4. **Your worry about complexity is justified**, but it sits around the edges (about 40 research candidates,
   a dozen mode flags, four product areas), not in the core. The fix is to ship a much smaller v1.
5. **Selling this to other traders is a legal question before it is an engineering one** (SEBI). That, plus
   "does it make money live", decides the timeline more than any code does.

---

## Status of the findings (as of 2026-10-24, end of day)

| ID | Finding | Status |
|---|---|---|
| H1 | `/api/outcome` recorded a failed broker close as Rs 0 | **Fixed** (`01e09cf`) |
| H2 | Slow calls blocked the event loop | **Fixed** (`01e09cf`); a test now guards it |
| H3 | API protection depends on one optional password | **Partly fixed** (`01e09cf`): read-only guard without a password, timing-safe admin secret; `ADMIN_API_SECRET` still optional |
| N1 | *New:* a tripped kill switch skipped the 15:10 square-off | **Fixed** (2026-10-24, see `CHANGELOG_2026-10-22_to_24.md` 2.5) |
| M1 | Silent failures on the money path (alert/learning hooks swallow errors) | Open |
| M2 | CI never runs the tests | Open |
| M3 | Unused heavy libraries in the core install; Docker ignores `constraints.txt` | Open |
| M4 | `memory/` data safety (backup off by default, 7.7 GB and growing) | Open |
| M5 | Logs never rotate | Open |
| M6 | Credentials in a plain `.env` | Open (Phase 6 of the roadmap) |
| L1 / L2 | Large files and flags; Windows-first dev vs Linux production | Open |

## 2. Scorecard

| Area | Grade | One-line reason |
|---|---|---|
| Money-path safety | **A-** | Two locks to go live, order tracking that refuses to double-send, reconciliation. A few silent failures remain. |
| Cost honesty / research method | **A** | Real charges, measured bid-ask, strategies judged on recorded real option chains, forward-only verdicts. |
| Code quality and tests | **B+** | 1,100 tests pass, ruff clean. But CI never runs them, no coverage number, no frontend tests. |
| Security | **B-** | Good basics (constant-time passwords, lockout, host checks, no open CORS). Weak spots: protection hinges on one optional password, secrets in a plain file. |
| Reliability / operations | **C+** | Blocking calls freeze the loop, no log rotation, backups off by default, one laptop disk holds 7.7 GB of irreplaceable data. |
| Scalability | **C** | One app instance per subscriber is simple and safe, but unproven, costly, and the broker's static-IP rule may break it. |
| Product / UX | **B** | Modern dashboard, instant-feel controls, data-health view. Setup still leans on editing `.env`. |
| Strategy edge (does it make money) | **D (unproven)** | Net negative on paper overall; a couple of thin positive slices. |
| Compliance readiness | **Not started** | Phase 10 in the roadmap, nothing built yet. |

---

## 3. What is genuinely strong (keep all of this)

- **Going live needs two separate locks plus a typed phrase** (`TRADING_MODE=LIVE`, `ALLOW_LIVE_TRADING=true`,
  `ARM LIVE ORDERS`), and switching to Paper always disarms. Paper is the default everywhere.
- **The order code is written for the failure cases.** If Dhan doesn't answer, the trade is held as
  "unconfirmed" and nothing is re-sent, so a second order can't go out. Partly filled entries raise an alert.
  Orphan orders are found by reconciliation. [`dhan_orders.py`, `reconcile.py`]
- **Risk is shared across lanes.** One live-loss budget covers India and crypto, tightens the order size
  first, and only then stops. [`risk_manager.py`]
- **Costs are real.** Flat Rs 20 brokerage, actual charges, and bid-ask measured per index (the BANKNIFTY
  spread is about 20 times NIFTY's). The 2026-09-24 fix to this model changed the conclusions, which is
  exactly the kind of discipline you want.
- **Every scan decision is recorded** (11,500+ rows with the reason), which is why this review could say what
  blocked trades. Few trading apps keep this.
- **Ideas must earn their place.** The strategy lab replays candidates on the recorded real chain, labelled
  COLLECTING / PASSING / DROPPED; the pin-rule, OI-agrees and the stop-width changes all followed this path.
- **Security basics are done properly:** password check is constant-time with a lockout (10 wrong tries =
  15 minutes), host-header checks block DNS-rebinding, there is no wildcard CORS, the container runs as a
  normal user with a health check, and cloud mode refuses to start without a 12+ character password.
- **Tenant isolation was thought about early** (`TENANT_HOME`, a test that fails if a new file path isn't
  classified, `tests/test_tenant_isolation.py`).
- **Good project memory:** `CLAUDE.md`, `.planning/` (10-phase roadmap, 4 phases done), the developer handoff
  and the repo reference doc.
- **Modern, light front end:** React 19, Vite, TanStack Query, a small bundle (largest file about 180 KB).

---

## 4. Confirmed bugs and risks (fix these first)

Severity: **High** = could lose money or corrupt records; **Medium** = reliability or safety gap; **Low** = hygiene.

### H1. A failed broker close can be recorded as "closed at Rs 0"  (High) — FIXED 2026-10-24
`POST /api/outcome` [`server.py:2161-2198`] tries to close the trade at Dhan. If that call fails for any
reason, the error is thrown away (`except Exception: pass`) and the code carries on to
`record_trade_outcome(pnl = 0)`, which marks the trade **closed with zero P&L while the live position may
still be open at the broker.** Nothing in the dashboard or tests calls this endpoint, so it looks like a
leftover, but anyone who can reach the server can call it.
**Fixed:** a failed broker close now returns an error (502) and leaves the trade open; a live trade with no broker
connection is refused (409) unless the caller supplies the real P&L after closing it on Dhan; the work runs on a worker
thread. Tests: `tests/test_api_hardening.py`.

### H2. Slow broker calls freeze the whole app  (High) — FIXED 2026-10-24
Your own rule says "never put blocking I/O in an `async def` handler" (it has bitten twice before). These
handlers still do it, calling the broker or doing heavy work directly on the event loop [`server.py`]:
`/api/trades/check-trails` (a loop of broker calls plus closes),
`/api/analyze` (1960-1963), `/api/outcome`, `/api/trades/cleanup` (862-863), `/api/learning/hf-sync`
(a network upload, 1825), `/api/learning/retrain-ml` (CPU training, 1852), `/api/research/backtest-dhan`
(1315), `/api/auth/setup` (a public-IP lookup, 1131), all the Dhan login handlers, `/api/auto/start`, the
background token-renewal and candle-cache loops, and a few learning endpoints. **Correction:** an earlier draft of this
review also listed `/api/execute`; that one was already correct (it runs on a worker thread with per-instrument locks). While one of these waits, **nothing else runs:
dashboard polls, the scanner, and the tick-driven stop logic.** The Dhan client's own comment records
25-second waits with 4 retries.
**Fixed:** every one now runs on a worker thread. Two details matter: the manual trail check takes the scanner's own
`_trail_lock` so there is still only one closer per position, and the login handlers keep `queue_bootstrap_scanner()`
on the main loop (it silently does nothing off-loop). Tests: a loop-heartbeat test that fails if a handler stalls the
loop, and a code scan that fails if anyone adds a blocking call to an async handler.

### H3. Protection depends entirely on one optional password  (Medium locally, High if exposed) — PARTLY FIXED 2026-10-24
When `DASHBOARD_PASSWORD` is set, a single gate covers every route except the health check (cloud mode and
subscriber instances refuse to start without it), and that gate is done well. **When it is not set, which is
the normal state on your PC, nothing protects the API itself.** Of 34 POST endpoints only 4 also sit behind the
optional `ADMIN_API_SECRET` (which is off unless set, and compared with a plain `!=`, not a constant-time check
[`admin_auth.py:31`]). Unguarded examples: `/api/execute`, `/api/trades/positions/close-all`, `/api/auto/start`,
`/api/auto/stop`, `/api/settings/features`, `/api/auth/renew-token`, `/api/learning/cleanup`. Arming live orders
is separately protected, which is good, but with "Share on Tailnet" enabled and no password, anyone on that
network can close all positions or start the scanner.
**Fixed:** with no password set, anything that changes state is now refused unless it comes from this machine (a
`*.ts.net` Host or a Tailscale header counts as remote), so a shared dashboard is read-only until a password is set;
the admin-secret check now uses `secrets.compare_digest`; `Share on Tailnet.cmd` says so. **Not done, on purpose:**
making `ADMIN_API_SECRET` mandatory would break the dashboard's own arm/disarm buttons until the front end sends the
header. Minor and still open: the failed-login table (`_auth_fails`) is never pruned for addresses that stop trying.

### M1. Silent failures on the money path  (Medium)
20 places in the order, exit, reconcile and executor code swallow errors with a bare `pass`/`continue`.
Most are alert sends, where "don't let a failed alert break an order" is a sensible choice, but the result is
that **a failed alert leaves no trace.** Two matter more: `reconcile.py:226` silently skips a trade it could not
reconcile, and `exit.py:416` swallows a post-close step. [`dhan_orders.py` 636-1533, `executor.py` 296/343]
**Fix:** keep the behaviour, add `logger.exception(...)` in each so there is always a trace.

### M2. The 1,100 tests are never run automatically  (Medium)
The only CI job builds the container and checks it boots. **Nothing runs `pytest`, `ruff` or the dashboard
build on a push.** Today's suite passes only because someone ran it. There is also no coverage number
(`pytest-cov` isn't installed) and zero dashboard tests.
**Fix:** a second workflow: `ruff`, `pytest -q`, `npm run build`. Add coverage reporting. Block merges on red.

### M3. Heavy, unused libraries in the core install  (Medium)
`QuantLib`, `mibian`, `backtrader`, `TA-Lib` and `matplotlib` are declared as core dependencies
[`pyproject.toml`], but **no runtime code imports them** (only three research scripts do). TA-Lib can need a
native library on some systems and is a common cause of "won't install". The Dockerfile also ignores `constraints.txt`, so image builds
are not reproducible.
**Fix:** move them to an optional `research` extra; install with the constraints file in Docker.

### M4. Data safety  (Medium)
`market_log.sqlite` is **7.7 GB after 20 trading days** (44 million tick rows, 1 million chain rows). If that rate
holds it grows by roughly 100 GB a year (my estimate). It cannot be re-downloaded (Dhan doesn't serve past
chains). S3 backup is off unless switched on, and `STATUS.md` still lists "copy the backup bundle off this
disk" as an open to-do.
**Fix:** turn on backup, define a retention rule (keep full chains, thin the ticks), and test a restore.

### M5. Logs never rotate  (Medium)
The server log uses a plain file handler [`server.py:2251`] (24 MB now). On a cloud box it grows until the disk
fills. **Fix:** a rotating handler, 10 files of 10 MB.

### M6. Credentials stored as plain text in `.env`  (Medium now, High for a product)
Dhan keys, PIN and TOTP secret, Telegram token and others sit in one plain file. Fine for one owner's PC;
unacceptable for subscribers. Already planned (Phase 6, AWS Secrets Manager); don't skip it. Storing a broker
**PIN and TOTP secret** for auto-login is the most sensitive part and needs particular care and legal review.

### L1. Big files and flags  (Low)
`server.py` (2,292 lines, 87 routes), `learning.py` (1,620), `dhan_orders.py` (1,617), `crypto/lanes.py`
(1,577). The mode flags (`SELL_OI_FLOW`, `BUY_OI_AGREES`, brain gate...) mean paper and live deliberately
behave differently. Split the files by area; give every flag one documented table.

### L2. Windows-first development, Linux production  (Low)
Launchers are `.cmd` files; production is Linux in Docker. CI already builds the Linux image, which helps, but
path and line-ending differences (the recurring CRLF warnings) are a standing source of surprises.

### Checked and fine
No SQL string-building, no `eval`/`exec`, only one `subprocess` use (a single-instance lock), time zones handled
(1 naive-datetime use in 177 files), HTTP timeouts and retry/backoff exist for the broker (including HTTP 429).

---

## 5. Structural cons (not bugs, but they limit growth)

1. **Edge is unproven.** See section 6. This is the real MVP gap.
2. **Too many product areas for one team.** India options, futures, stock futures, commodities, crypto,
   an investing section idea, an outlook/link-map. Each one needs data, testing and support. A subscriber
   product should launch with one.
3. **Strategy sprawl.** About 40 lab candidates, 10+ entry checks, and paper/live-different flags make it hard to
   reason about "why did / didn't it trade". Of about 4,900 entry decisions in 6-19 Oct, only about 80 became trades.
4. **One instance per subscriber** (the chosen multi-tenant design) is safe because nothing is shared, but every
   subscriber runs a full scanner, data fetch and database. Cost, upgrades and support scale linearly with
   subscribers. It may be exactly right for the first 20 customers and wrong for 500.
5. **The broker's static-IP rule may break it.** Indian retail-algo rules require order APIs to come from a
   registered fixed IP, and the cloud notes already whitelist one Elastic IP for you. Whether several subscribers
   can share one IP, or each needs their own, **decides the hosting design and cost. Ask Dhan and counsel before
   building the control plane.**
6. **SQLite and flat files** are fine for one owner. They are the reason one machine holds everything, and
   they will not serve many users or any high-availability setup.
7. **Data you can't recreate** (option-chain history, the trade journal) sits on one disk with manual backup.
8. **Team risk:** one person plus an AI assistant is a bus-factor of one. A second engineer needs the handoff
   doc kept current (it exists now).

---

## 6. The honest business reality

- **Journal:** 183 trades, all in PAPER mode, recorded net about **-Rs 17,632**. By slice since 24 Sep: NIFTY
  buy +Rs 2.6k (14 trades), NIFTY sell and SENSEX sell about break-even, BANKNIFTY sell -Rs 2.3k, BANKNIFTY buy
  -Rs 7.1k, SENSEX buy -Rs 5.2k.
- **Replays on the recorded chain** (20 sessions) show some positive candidates (OI-agrees buys, pin-skipped
  sells), but on 20-25 trades each, which is not enough to bet money on.
- The fair reading: **a promising research platform, not yet a product with a track record.** Selling or
  licensing an algo with no live record is the single largest commercial and regulatory risk in this project.
- The stated bar in the code (30+ trades and 14+ days per candidate) is right. The product bar should be higher.

---

## 7. Roadmap: MVP to a scalable product

Time estimates are rough planning guesses, not commitments, and assume one developer working with an AI
assistant. Each stage has an exit test; don't start the next stage until the current one passes.

### Stage 0: Stabilise (about 2 weeks)
Fix H1-H3 and M1-M5 above. Add the CI workflow (ruff + pytest + dashboard build). Trim dependencies, rotate logs,
switch on S3 backup and test a restore, add a retention rule for ticks and chains. Turn the handler-blocking scan
into a test.
**Exit test:** CI is green on every push; a restore drill works; no handler can block the loop.

### Stage 1: Shrink the product, then prove it (about 3 months of forward data)
- **Cut v1 to India index options only** (NIFTY first, BANKNIFTY and SENSEX when each clears the bar). Park
  crypto, commodities, stock futures, investing and outlook behind a "labs" switch.
- Keep one sell rule and one buy rule that your own data supports, with only the entry checks that earned their
  place (the replay table in the repo shows which). Delete or archive the rest.
- Make paper and live run the same rules (retire the paper-only flags once they have enough data).
- Run **small live money** (1 lot, hard daily loss cap) on your own account.
- **Exit test (suggested, adjust to your risk appetite):** 100+ live trades over 3+ months, net positive after
  real costs and slippage, a maximum drawdown you accept, zero unreconciled orders, zero silent failures.
- **If this fails, do not build the subscriber machinery.** Pivot to selling the analytics and research tools
  (data health, strategy lab, reporting) instead of trading signals, which carries far less regulatory weight.

### Stage 2: Hardened single-tenant cloud (about 3-4 weeks, can overlap Stage 1)
Your own EC2 with an Elastic IP, HTTPS (Caddy config exists), staging and production environments, deploys from
CI, uptime and error alerts, a written runbook, secrets in AWS Secrets Manager instead of a file, nightly backups
with a tested restore.
**Exit test:** you can rebuild the whole system from the repo and a backup in under an hour.

### Stage 3: Closed multi-tenant beta (about 2-3 months)
The roadmap's Phases 6-8: broker connection and credential vault, per-subscriber live arming and paper-by-default,
subscriber reporting and notifications, an onboarding flow with **no `.env` editing**. Plus the missing control
plane: a tenant registry, automatic provisioning, upgrade orchestration, an admin console, and support tooling.
Decide the static-IP design first (section 5, point 5). Invite 5-10 people; paper first, live only with their
written risk acknowledgement.
**Exit test:** a new subscriber goes from sign-up to a verified paper session without your help; one subscriber's
failure cannot affect another (the isolation tests prove it).

### Stage 4: Commercial launch gate (runs in parallel with Stage 3, starts now)
**Get SEBI-experienced counsel before taking money.** The questions: does this count as investment advice, an
algo provider or a research service; what registration or broker/exchange empanelment is needed; algo
registration and the "white-box" strategy disclosure rules; required risk disclosures; no performance promises;
terms, refunds and dispute handling; data protection (India's DPDP Act); and how subscriber credentials may be
held. Then billing (roadmap Phase 9) and the Phase 10 go-live gate. *This is not legal advice; rules change, so
have counsel confirm the current position.*
**Exit test:** a written legal opinion and a signed-off disclosure pack.

### Stage 5: Scale (only when demand is real, 50+ subscribers)
A shared market-data service so subscribers don't each poll the broker for the same data, Postgres for the journals
and market log, a job queue for scans, autoscaling, central logging and metrics, an on-call rota, multi-broker
support (the `openbull` repo is the reference), and a second and third engineer.
**Exit test:** cost per subscriber and incident rate are tracked and stay flat as you add people.

### Decisions only you can make
1. Is v1 "software people run on their own broker account" or "we trade for them"? (The second is far more
   regulated; the first is the sensible start.)
2. Which single market ships first? (Recommended: NIFTY options.)
3. How much real capital, and what daily loss cap, will you risk in Stage 1?
4. Budget and team: will a second engineer join before Stage 3?

---

## 8. How this review was done (so you can check it)

- Read the live code and the existing audit (`.planning/codebase/CONCERNS.md`, 2026-09-30), and re-verified each
  claim rather than copying it; several old concerns are now resolved and are not repeated.
- Automated scans over 177 backend files: async handlers that call blocking code, swallowed exceptions, mutating
  endpoints without the admin-secret check, dependency usage, naive datetimes.
- Queried `memory/trade_memory.sqlite` and `memory/market_log.sqlite` read-only for trade totals, table sizes and
  scan outcomes.
- Today's runs: `ruff check index_ai/` clean; `pytest -q` 1,100 passed.
- Not done: no load test, no penetration test, no live-broker test, no review of the 12k lines of dashboard code
  beyond structure and size. A proper security test and a load test belong in Stage 2.
