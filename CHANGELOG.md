# Changelog

## 0.1.0

The first release: everything in the build spec's ten steps.

- **Rules engine.** Filters the idea bank for a date, decides the shape of the month
  (out-of-town and nap-stretch allowances, budget pace), times each option against the outing
  window, ranks by weights that are settings, and validates every plan against every house
  rule. One nap-safe and one nap-stretch option each week, an indoor backup for outdoor plans,
  re-roll and swap that stay inside the rules. Works with no API call.
- **Plan states.** Proposed, decided, discussed, done or skipped. A plan reaches the household
  page only after it is marked discussed, and it cannot be marked discussed until each stop's
  hours are confirmed for that date.
- **Claude as the planner.** Ten tools, five jobs (weekly plan, conversation, Surprise me,
  reflection, discovery), prompt caching on the stable prefix, token and cost logging, and a
  monthly cap. A plan that breaks a house rule is refused before it is saved. With no key or at
  the cap, the rules engine plans alone and the page says so.
- **Learning.** A proposal event log, stats computed in code, and learned notes with evidence
  counts, a changelog and undo. A note counts after three supporting events, a deleted note is
  not re-learned from the same evidence, and one option in four is a wildcard.
- **Automation.** Wednesday options, a Thursday noon nudge, Thursday and Friday forecast
  re-checks, a Sunday wrap-up reminder, a monthly summary, pass expiry warnings, a verification
  queue and an ICS feed of discussed plans. Nudges go through ntfy when it is configured.
- **Pages.** Household, planning, idea bank, quick add, wrap-up, Surprise me, What I've learned
  and Settings. Phone first, installable, light and dark.
- **Sign-in** by Tailscale identity, local accounts, or none for a quick look.
