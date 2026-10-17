---
status: testing
phase: 05-tenant-isolation-foundation
source: [05-VERIFICATION.md]
started: 2026-10-17
updated: 2026-10-17
---

## Current Test

number: 1
name: Pause switch, tightened/stopped notice and lot limit line (after a server restart; do NOT arm anything)
expected: |
  Execution panel: an "Automated trading" On/Paused switch next to Paper/Live. Press Paused: a calm notice
  "Your automated trading is paused ... open trades keep their stops" appears on every tab with a Resume
  button; press Resume and it clears. The lots area shows "Your account allows up to N lots" only if a limit
  exists (Richard's own setup has none, so nothing extra there). If the day's losses reach half the daily
  limit a "reduced today" notice appears (cannot be forced safely; covered by tests).
  Nothing is armed, no orders are sent; open trades are unaffected by pausing.
awaiting: user response (needs a server restart first)

## Tests

### 1. Pause switch and notices
expected: see above
result: [pending]

### 2. First outside subscriber's starting size limit
expected: Richard states lots (India) and $ margin (crypto) for the first outside subscriber when one is provisioned; scripts/tenant_admin.py init will not run without both numbers (no default is baked in).
result: [pending - asked at set-up time, not now]

## Summary

total: 2
passed: 0
issues: 0
pending: 2
skipped: 0
blocked: 0

## Gaps
