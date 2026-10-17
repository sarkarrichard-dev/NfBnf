---
phase: 05-tenant-isolation-foundation
plan: 09
subsystem: ui
tags: [react, dashboard, multi-tenancy, pause, lots-limit]
status: complete

requires:
  - phase: 05-tenant-isolation-foundation
    provides: GET /api/tenant/status and POST /api/tenant/pause (05-01, 05-06), exposure notices and effective lots (05-08), policy.lots_max / lot cap (05-05)
provides:
  - useTenant() / useSetPaused() hooks and TenantStatus types
  - TenantNotice banner list on every tab, with Resume on the paused notice
  - Automated trading On/Paused switch in the Execution panel
  - Limit-aware lots stepper plus "Today" and "Your account allows" lines
affects: [05-10]

actuals:
  tokens: 2800
  tasks: 2
  commits: 2

tech-stack:
  added: []
  patterns:
    - "Server writes the sentences; the browser only maps level to a colour token"
    - "Mutation onSuccess writes the server's returned status straight into the query cache (no refetch)"

key-files:
  created:
    - dashboard/src/hooks/useTenant.ts
    - dashboard/src/components/TenantNotice.tsx
  modified:
    - dashboard/src/App.tsx
    - dashboard/src/components/ExecutionPanel.tsx

key-decisions:
  - "Switch and Resume button post an absolute {paused: true|false}; the displayed state decides the target, never a toggle call"
  - "Stopped notice hidden while the existing kill-switch banner is showing; paused and tightened notices always show"
  - "Missing endpoint (server not restarted) renders nothing: no notices, switch disabled until data arrives, no crash"

requirements-completed: [ISOL-02, ISOL-03, ISOL-04]

coverage:
  - id: D1
    description: "Notices (paused / size held or reduced / stopped for today) shown on every tab under the kill-switch banner, Resume clears a pause"
    requirement: ISOL-04
    verification:
      - kind: other
        ref: "npm --prefix dashboard run build && npx tsc --noEmit -p tsconfig.app.json && npx eslint (touched files)"
        status: pass
    human_judgment: true
    rationale: "Visual placement and wording on a live page cannot be asserted by the build; Richard should see it once with the server restarted"
  - id: D2
    description: "Execution panel Automated trading switch, today's real size line and account lot limit line; + button stops at the limit"
    requirement: ISOL-03
    verification:
      - kind: other
        ref: "same build, type-check and lint command; acceptance greps in 05-09-PLAN.md"
        status: pass
    human_judgment: true
    rationale: "Switch look and phone-width layout are visual"

duration: 12min
completed: 2026-10-17
---

# Phase 5 Plan 09: Subscriber notices and pause control Summary

**Every tab now shows the server's plain-language notices (paused, size held or reduced, stopped for today) under the kill-switch banner, and the Execution panel has an On/Paused switch plus the account's lot limit and today's real size.**

## Performance

- **Duration:** ~12 min
- **Tasks:** 2 (tracer + auto)
- **Files:** 2 created, 2 modified (frontend only, no Python touched)

## Accomplishments

- `useTenant()` polls `GET /api/tenant/status` every 20 s (query key `['tenant']`, keepPreviousData). `useSetPaused()` posts `{paused}` to `/api/tenant/pause`, writes the returned status into the cache at once and toasts "Automated trading paused/resumed"; errors show the server's sentence.
- `TenantNotice` renders each server notice with the headline and detail exactly as sent. Colour only: paused uses the accent, tightened the warning colour, stopped the loss colour. The paused notice has a Resume button (absolute `false`), which also clears an unreadable pause setting. It renders nothing while loading or on error, so a missing endpoint leaves the page untouched.
- App.tsx renders `<TenantNotice hideStopped={Boolean(ks?.active)} />` right after the kill-switch banner and before the analytics error banner, so the stop never appears twice.
- ExecutionPanel: "Automated trading" switch (same 164 px track and 76 px knob as Paper/Live; ON neutral, PAUSED in the accent colour, so a pause the owner chose is not red), the plain line about open trades keeping their stops, `lotsMax` prop wired from `/api/status` `policy.lots_max`, the + button and `bumpLots` capped at it, "Today: n lot(s) per trade — see the notice at the top." when today's size is below the chosen size, and "Your account allows up to n lot(s) per trade." when the operator set a limit. The server's 400 sentence still reaches the user through the existing lots `onError` toast.
- Paper/Live switch, arm modal, arm/disarm mutations, `patchStatus` and the journal summary are untouched; `dashboard/src/components/shell/` has no diff.

## Task Commits

1. **Task 1 (tracer): notices on every tab** - `16d49ca` (feat)
2. **Task 2: Execution panel switch, today's size, account limit** - `5d7b6ae` (feat)

Tracer gate: Task 1 `<verify>` (build, tsc, eslint) passed end to end before expansion.

## ui-consistency-reviewer checklist (applied by hand to `git diff` of the four files)

| # | Check | Finding | Resolution |
|---|-------|---------|------------|
| 1 | Raw colours instead of tokens | None. Only `var(--acc)`, `--warn`, `--down`, `--hair`, `--acc-ink`, plus slate/white remaps. Greps for hex, `rgb(` and non-remapped Tailwind colour utilities print nothing | No change needed |
| 2 | Corner-radius drift | Notices use `rounded-md`, the switch reuses the Paper/Live `rounded-full` pill. The Resume button is the shared `Button` primitive (its own `rounded-lg`, pre-existing, not new) | No change needed |
| 3 | Data not marked as data | Lot counts in the two new panel lines carry `font-mono tabular-nums`. Numbers inside the server's notice sentences are prose and cannot carry `font-mono`, which is why the panel's own numbers do | Documented; the panel numbers are marked |
| 4 | Hand-rolled panels instead of `fx.panel`/`fx.card` | None. Notices are banner strips matching the existing kill-switch banner pattern, not panels; the Execution panel keeps `fx.panel` | No change needed |
| 5 | Local Date/UTC logic | None. No `Date`, `toISOString`, `getDay` in the diff | No change needed |
| 6 | Layout math (header / ticker / sidebar) | Nothing under `components/shell/` touched; diff is empty | No change needed |
| 7 | Duplicated JSX instead of a shared component | Resume uses `Button`; the new switch copies the Paper/Live switch markup in the same file (the plan asked for exactly that; a shared Switch component would be a refactor of the arming control, which the plan forbids touching) | Left as two sibling blocks; noted as a possible later tidy |
| + | Plain words | New text says "Automated trading", "On", "Paused", "Resume", "your account", "Your account allows up to". No TIGHTENED, tenant, kill switch, ceiling in the new files (grep clean) | No change needed |

Phone width: notice strips use `flex-wrap` so the Resume button drops under the text on narrow screens; the panel sections already wrap via the existing `flex-wrap` row.

## Deviations from Plan

**1. [Minor] Notice layout uses `flex-wrap`** in addition to the planned `flex items-start justify-between gap-3`, so the Resume button wraps under the sentence at phone width (the plan asks for phone-width friendly). No other deviation; plan executed as written.

**Total deviations:** 1 cosmetic. **Impact:** none.

## Verification

- `npm --prefix dashboard run build`: ok (dist rebuilt; dist is gitignored)
- `npx tsc --noEmit -p tsconfig.app.json`: clean
- `npx eslint` on the four touched files: clean. Full `npx eslint .`: 15 problems (13 errors, 2 warnings), same as the baseline, all in other files
- Task 1 and Task 2 acceptance greps: all pass (3 matches for the switch labels, `lotsMax` wired, 0 forbidden-pattern lines, 2 `tabular-nums` additions, shell diff empty)
- Lock count: 14. Ruff over index_ai/crypto/investing/commodities/scripts: All checks passed. Money-path files: no diff against the plan-creation commit.
- Python suite not run (orchestrator does; no Python changed).

## Known Stubs

None.

## Threat Flags

None. No new endpoints or trust boundaries; notice text is rendered as React text (no `dangerouslySetInnerHTML`).

## Next Phase Readiness

Needs the API server restarted to serve `/api/tenant/*` before the banners appear (until then the page shows no notices and the switch stays disabled). Richard should eyeball it once live.

## Self-Check: PASSED

- FOUND: dashboard/src/hooks/useTenant.ts, dashboard/src/components/TenantNotice.tsx
- FOUND commits 16d49ca and 5d7b6ae
