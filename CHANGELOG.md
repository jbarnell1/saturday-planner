# Changelog

## 0.6.0

- Today can show one signed-in planner a private week of calendar entries, planned meals,
  shopping items and daily suggestions from an optional read-only snapshot. Stale data
  stays hidden. See the [setup guide](docs/FAMILY.md#daily-context).

## 0.5.1

- Routines can repeat every 2 to 365 days from their first date or on a fixed day of
  each month. Monthly by weekday remains available.
- Leave the time blank to show a routine all day. Timed alerts still require an explicit time.

## 0.5.0

- **Today** brings daily gestures, personal tasks and Saturday departure planning together.
  The new phone and desktop layouts keep the discussed outing at its original address.
- **Notebook and family time** connect personal reminders to dates, childcare, creative
  time, free mornings and one-on-one plans.
- **Routines and weekly review** track household work, estimated time and unclaimed jobs.
- **Reflection** pairs Protestant World English Bible readings with everyday actions.
  Daily notifications and generic reminder alerts are opt-in.
- **Optional integrations** let Claude choose from curated gestures and read separate
  gift and outing totals from a local budget export. See [the setup guide](docs/FAMILY.md).
- Back up SQLite before upgrading. The app adds tables and indexes on startup.

## 0.4.1

- **Open route in Google Maps.** A decided plan, and the plan on the household page, has one
  link that opens Google Maps with every stop in order. It starts from wherever your phone is,
  so no home address is needed, and ends at the last stop. A stop that is not a place ("Lunch
  out") is left out. Where an idea is matched to a Google place, the link carries its place ID
  so Maps opens that exact place. It is only a link: nothing goes to Google until you tap it.

## 0.4.0

- **Drive times from Google Maps.** With a Google Maps key that has the Routes API enabled and
  a home town set, the drive to each matched place out of town is asked from Google when plans
  are worked on, so the time is for the place and not for its town. Google's terms do not allow
  the answer to be stored, so it is not: it is held in memory for a few hours and never
  written to the database. Places in your own town, unmatched places and ideas with a drive
  time typed on them are left alone, and planning falls back on the town's time whenever Google
  is not available. Settings, Google Maps lookups shows whether it is working; one setting
  turns it off and another caps it (6,000 a month, under Google's 10,000 free).
- **This sends something new to Google** if you already use a Maps key: the home town's
  coordinates and place IDs. It only starts once the Routes API is enabled on the key.
- **Typed drive times are kept.** Setting the home town no longer replaces drive times that
  came from a seed file or were typed in. Tick the box on the setup page to replace them.
- A margin on drive times is now worked out in whole numbers (10 percent of 50 minutes is 55,
  not 56).

## 0.3.1

- **Worked-out drive times were far too long.** 0.3.0 asked OSRM, which drives at about four
  fifths of the speed limit, and then added 15 percent: a two hour drive came out at nearly
  three. Drive times now come from Valhalla, which was within 4 percent on four long trips
  with well-known times where OSRM ran 23 to 26 percent long.
- **No margin unless you set one.** The worked-out time is the plain drive, as a maps app would
  show it. "Add this percent to worked-out drive times" under Settings now starts at 0.
- `SAT_OSRM_URL` is replaced by `SAT_VALHALLA_URL`. If you worked out drive times on 0.3.0,
  press "Work out drive times" again.

## 0.3.0

A household can now set the planner up without writing a seed file.

- **A setup page** (`/start`, linked from Home until it is done): who is in the family, where
  home is, budget and outing window, the towns you drive to, memberships, equipment, who signs
  in. A checklist shows what is needed and what is optional. Everything stays editable under
  Settings.
- **Home is a town, not an address.** A town name or ZIP is found on OpenStreetMap (Nominatim).
  No street address is asked for, and nothing about home is sent to Claude.
- **Drive times are worked out.** From the middle of your home town to each town, by
  OpenStreetMap's routing (OSRM), with a 15 percent margin and a 10 minute floor (both
  settings). A drive time you type is never overwritten. These services are only called when
  you press a button, and both addresses can be changed or switched off.
- **A starting idea bank.** "Find places near home" has Claude search the web by kind
  (children's museums, zoos, libraries, parks, coffee shops, thrift stores) and file what it
  finds in the review inbox. Nothing enters the bank until you approve it.
- **Equipment presets** for bikes, kayaks, sleds and a wagon, with their season and weather
  limits filled in.
- The family is entered as names, roles and birth months, not as JSON.

## 0.2.4

- **Matching, once more.** A place is no longer linked to its own town ("a train ride from
  Hollis" is not Hollis), and a result that only shares the town's name plus one word is
  rejected. Checked against every match and miss from the first live run.
- The weekly lookup stops at once when Google says a daily quota is used up, and carries on
  the next day.

## 0.2.3

Fixes from the first live run of the Google Maps lookups.

- **Stricter matching.** The first run linked about ten ideas to the wrong place: a thrift loop
  to one thrift store, a street stroll to a candy shop, an evening lights event to the zoo's
  daytime hours, a train ride to the town it leaves from. Activities are no longer linked at
  all, towns and districts are never accepted, and one name must contain the other.
- **Search by the venue's own name.** On an idea's page, "Search as" links whatever Google
  finds for words you type, for an idea whose name does not match its venue.
- **Unlinking sticks.** An idea you unlink is not linked again by the weekly job.

## 0.2.2

- A price found online is looked up again after a child's birthday (admission is priced by
  age) and when it is older than the re-verify span.
- A new icon: the sun and map on forest green, as a rounded app icon. The home-screen icon,
  the repo logo and the social preview now match.

## 0.2.1

- **The price search asks about one place at a time.** Asked about eight at once, it priced two
  and gave up; one per request found all eight in the first live run, for about two cents each.

## 0.2.0

The planner looks things up, so opening hours and prices do not have to be typed in.

- **Opening hours and addresses from Google Maps.** With a `GOOGLE_MAPS_API_KEY` (Places API,
  New), every idea the planner can match is looked up once a week, before Wednesday's options
  are built, including holiday hours for the coming week. A place Google lists as permanently
  closed is paused and you are told.
- **Google's hours for the date count as the confirmation.** When a plan is decided, each stop
  is checked for that exact date. Stops that are open for their planned time are confirmed
  without a tap; a stop that is closed, or open for different hours, stays unconfirmed and says
  why. A person can always confirm or override, and one setting turns the automatic part off.
  The Thursday and Friday re-check asks again and nudges if something changed.
- **Missing prices from the web.** Claude searches for the admission price of ideas that have
  none and records the posted adult and child prices; the app adds up the family cost. Found
  prices are marked as found online with their source, and a price a person typed is never
  overwritten.
- **Claude can ask about a place.** A `lookup_place` tool in the weekly plan and the chat.
- **Limits you can see.** Lookups are capped per month (800 by default, under Google's free
  1,000) and counted under Settings. The place ID is kept; hours and addresses are a
  short-lived cache, credited to Google Maps.
- "To check" in the idea bank now also lists ideas with no known price.
- `deploy/stack/set-key.sh maps` stores the Google Maps key without showing it.
- Existing databases gain the new columns on start. Nothing to migrate by hand.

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
