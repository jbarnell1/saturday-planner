# Changelog

## 0.1.1

Fixes from the first runs against the real API.

- **Much cheaper tool loops.** Each request in a loop now caches the rounds before it. A chat
  turn went from about $0.21 to about $0.01 and a weekly plan from about $0.10 to about $0.02.
- **Claude is told to be economical and to write plain text.** Fewer tool calls, short replies,
  no markdown in the planning note or the chat (and any that slips in is taken out).
- **"Remember" saves at once and says so.** Claude writes the pinned note itself, and when it
  does not, the app does and the reply says it was saved.
- **Discovery files what it finds.** A run could spend its whole output limit on searching and
  file nothing. The limit is higher and Claude files each find before the next search.
- **Claude's notes keep their evidence count** when it writes the note file without the
  separator line.
- **Unchecked hours are a setting.** Indoor places nobody has checked are assumed open from
  9:00 (it was a fixed 10:00, which ruled out every indoor morning near home). Plans still show
  "hours not checked" and still cannot be marked discussed until the hours are confirmed.
- The Wednesday job leaves options that were built by hand alone, and the nudge bell opens the
  nudge list.
- `deploy/stack/set-key.sh` stores the API key without showing it.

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
