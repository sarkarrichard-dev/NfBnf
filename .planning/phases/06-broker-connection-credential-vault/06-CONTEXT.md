# Phase 6: Broker Connection & Credential Vault - Context

**Gathered:** 2026-10-17
**Status:** Ready for planning

<domain>
## Phase Boundary

A subscriber can securely connect their OWN broker account — Dhan (India) or Delta
Exchange India (crypto) — through a connect-broker form (BROK-01); the system checks
the entered credentials against the broker's own account-info endpoint before
accepting them, catching a wrong-account mistake at connect time (BROK-02, built
once and reusable by the later referral-discount design); and credentials are stored
encrypted, scoped to that one subscriber, never in a shared `.env` (BROK-03). Builds
on Phase 5's per-subscriber tenant home. Out of scope: per-subscriber live arming
(Phase 7), reporting (8), billing (9), the AWS deployment and Secrets Manager (later),
moving Richard's own keys, real sign-up/login.

</domain>

<decisions>
## Implementation Decisions

- **D-01 (storage):** Each subscriber's credentials live in an ENCRYPTED vault file
  inside their own tenant home (Phase 5 `TENANT_DIR`), unlocked by a master key that
  only the operator holds (supplied through the process environment, never written
  into any `.env` or file in the repo, never logged). Storage sits behind one small
  interface so AWS Secrets Manager can replace the file later without touching callers.
  Richard chose this over waiting for AWS.
- **D-02 (Dhan login = self-renewing):** Richard chose to store each subscriber's Dhan
  client id, PIN and authenticator (TOTP) secret so the daily access token renews by
  itself (the existing auto-renew code path uses these). Claude recommended Dhan's
  login link instead (nothing powerful stored); this is Richard's decision. It makes
  the vault the most sensitive part of the product, so the plan must add: secrets are
  decrypted only in memory at the moment of use, never logged or echoed by any API,
  never returned to the browser after entry (write-only form; show only "connected
  as <client id>"), never written to a shared file, a clear "disconnect and wipe"
  action, and the vault refuses to run without the operator master key. Keep the
  token-paste / login-link path as a fallback if cheap. Delta Exchange India uses
  API key + secret.
- **D-03 (Richard's own keys):** Left exactly as they are in his `.env`; his default
  setup keeps working unchanged. The connect-broker form and vault are for
  subscribers (tenant instances); migrating Richard's keys is an optional later step.
- **D-04 (verification, BROK-02):** Before a connection is accepted, call the broker's
  own account-info endpoint with the entered credentials (Dhan profile / client id,
  Delta wallet/account), confirm the account id matches what was entered, and show the
  subscriber the verified account name/id in plain words so a wrong-account mistake is
  caught at connect time. A reusable verifier (one function per broker returning a
  verified-identity object) so the referral-discount design can reuse it. A failed
  check stores nothing.
- **D-05 (form):** A connect-broker form in the subscriber's dashboard (Setup area),
  plain wording, write-only secrets, clear states (not connected / verifying /
  connected as X / failed with a plain reason), inside the dashboard password gate.

### Claude's Discretion
- Encryption primitive and key handling details (research should check what is
  already installed, e.g. `cryptography` Fernet, and Windows constraints), how the
  existing Dhan/Delta credential loading (`.env` via config / dhan_auth / crypto
  config) is made to read from the vault in a tenant instance while the default
  instance keeps reading `.env`.
- Wording and layout, within the house style (ui-consistency checklist).

</decisions>

<canonical_refs>
## Canonical References

- `.planning/ROADMAP.md` Phase 6; `.planning/REQUIREMENTS.md` BROK-01..03
- Phase 5 artifacts: `.planning/phases/05-tenant-isolation-foundation/05-CONTEXT.md`, `05-RESEARCH.md`, `index_ai/config.py` (TENANT_DIR/SHARED_READ_ONLY), `index_ai/tenant.py`, `scripts/tenant_admin.py` (init writes the subscriber `.env` with a generated dashboard password)
- Existing credential handling: `index_ai/dhan_auth.py` (token renew, `check_dhan_health`, TOTP auto-login, `DHAN_PIN`/`DHAN_TOTP_SECRET`), `index_ai/admin_auth.py` (`ADMIN_API_SECRET` gate on endpoints that write broker credentials), `crypto/config.py`, `crypto/delta/client.py`, `index_ai/server.py` auth/Dhan endpoints, dashboard `DhanAuthPanel.tsx`, `CryptoSetupPanel.tsx`
- Memory: project vision (credential vault direction, AWS Secrets Manager later), talk-in-plain-language, windows-env-and-config
- CLAUDE.md (`.env` permission-blocked; never put secrets in committed files; two live locks untouched)

</canonical_refs>

<deferred>
## Deferred Ideas

- AWS Secrets Manager backend (storage interface is built for it).
- Moving Richard's own keys into the vault.
- Referral-discount design (reuses the BROK-02 verifier).
- Per-subscriber live arming, IP whitelisting UX (Phase 7 / 10); real login.

</deferred>

---
*Phase: 06-broker-connection-credential-vault*
*Context gathered: 2026-10-17*
