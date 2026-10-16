# Phase 5: Tenant Isolation Foundation - Context

**Gathered:** 2026-10-17
**Status:** Ready for planning

<domain>
## Phase Boundary

Make each subscriber's trading state separate from every other subscriber's
(ISOL-01..04): their own risk state and kill switch, their own position size
(lots for India, $ margin for crypto) set as an absolute value under a lock,
their own "pause my trading" switch, and a plain on-screen notice when a risk
gate tightens their exposure. This phase builds the FOUNDATION and proves it
with tests; it does not add sign-up/login (later phases), broker-key vaulting
(Phase 6), per-subscriber live arming (Phase 7), reporting (Phase 8), billing
(Phase 9) or the cloud deployment. Richard's own current setup must keep
working unchanged as the default subscriber.

</domain>

<decisions>
## Implementation Decisions

Richard answered "my developer will proceed" (2026-10-17) instead of picking
options, so Claude took the recommended answer on each and records it here;
any of these can be reversed before planning is executed.

- **D-01 (shape of "isolated"):** One subscriber = one *isolated instance of the
  same app* with its own **tenant home folder** (its own risk state, kill
  switch, size settings, pause flag, trade journal DB, settings file). This
  matches the architecture already agreed (isolated worker per paying customer,
  shared control plane, one Elastic IP) and avoids retrofitting in-process
  multi-tenancy into a codebase full of module-level globals. A single setting
  (working name `TENANT_HOME`, default = today's `memory/` so nothing changes
  for Richard) decides where every per-subscriber file lives. Market data that is
  the same for everyone stays shared: the big single-writer logs (market_log
  ticks/chain, spread samples, candle cache, crypto samples) are READ-ONLY inside a
  subscriber instance (code-enforced, one writer = Richard's own instance); small
  idempotent caches (market-context snapshots, contract lists, ATR cache, investing
  caches) may still be refreshed by any instance until the shared-data service
  exists in the AWS phase (recorded 2026-10-17 after plan check; per-subscriber
  data must never be written into a shared file). Running each
  instance in its own container comes later (needs the AWS setup).
- **D-02 (identity for now):** A simple subscriber/tenant id; Richard is the
  default tenant. Tests use pretend tenants 2 and 3. Real login plugs in later.
- **D-03 (pause):** "Pause my trading" stops NEW automated entries for that
  subscriber only. Trades already open keep their stops/trails/exits running
  (pausing never leaves a position unprotected); a separate manual Close
  remains. Pause state is persisted in the tenant home so it survives a restart.
- **D-04 (size ceiling):** The operator (Richard) sets a maximum position size
  per subscriber (lots for India, $ margin for crypto); the subscriber picks any
  absolute size up to it. Updates are absolute values under the existing
  read-modify-write lock discipline (never a delta).
- **D-05 (risk gate visibility, ISOL-04):** When the risk manager TIGHTENS a
  subscriber's exposure (e.g. India drops to 1 lot) the subscriber sees a plain
  notice on their own dashboard saying what changed and why; a full STOP is
  shown as stopped. Nothing is tightened silently.
- **D-06 (proof):** Success is shown by a test: two tenants with different homes
  are run side by side; one tenant's kill-switch trip, size change or pause never
  appears in the other's state; concurrent size updates from both stay correct.

### Claude's Discretion
- Exact name/mechanism of the tenant-home setting and how modules resolve their
  file paths (one small paths helper vs. per-module constants) — research should
  inventory every per-subscriber file first and split them from shared market
  data.
- Where the pause / size / tightened-notice controls sit on the dashboard
  (follow the existing Execution / risk panels and house style).

</decisions>

<canonical_refs>
## Canonical References

- `.planning/ROADMAP.md` Phase 5; `.planning/REQUIREMENTS.md` ISOL-01..04
- `.planning/codebase/CONCERNS.md` "Multi-tenancy architecture blocker" (module globals: `scanner._state/_health/_task`, `config.ENV_PATH`, `learning.DB_PATH`, `charges` cached reads)
- Memory: project vision (isolated worker container per customer, shared control plane, one Elastic IP, tight budget), tailnet team access, risk gates tighten-not-stop, manual override controls
- `index_ai/risk_manager.py` (TIGHTENED / STOPPED states, one live-loss budget across India + crypto), `index_ai/trade_lots.py` (lots setting + lock pattern), `crypto/sizing.py` + `crypto/config.py` (margin sizing), `index_ai/config.py` (settings, `.env`), `index_ai/learning.py` (journal DB), `index_ai/scanner.py` (module-global state)
- CLAUDE.md money-path rules (two live locks, no blocking I/O in async handlers, absolute values under a lock)

</canonical_refs>

<deferred>
## Deferred Ideas

- Real sign-up/login and per-subscriber dashboards (admin vs subscriber view) — later phases.
- Per-subscriber broker credentials and the vault (Phase 6); per-subscriber live arming (Phase 7).
- Packaging each instance as a container and the shared control plane (AWS work).
- SEBI registration/disclosure questions (Phase 10) — flag again when distribution work starts.

</deferred>

---
*Phase: 05-tenant-isolation-foundation*
*Context gathered: 2026-10-17*
