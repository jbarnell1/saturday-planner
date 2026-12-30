# Decisions

Short records of the choices that shaped the planner, so they do not get re-argued by accident.

## D-001 Two layers: code keeps the rules, Claude adds the judgment

A language model is good at judgment ("it has been a heavy week, keep it gentle and close to
home") and unreliable at arithmetic and at never forgetting a rule. Code is the reverse. So the
rules engine (`engine.py`) filters, times, prices, ranks and validates, and Claude only names
places and explains. Claude never states a time or a cost that is then stored: `propose_plan`
takes idea ids and the engine builds the schedule. A plan that fails validation is not saved.

## D-002 The engine is pure and takes a snapshot

`engine.py` has no database and no network. `world.py` loads a `World` (rules, ideas, visits,
committed plans, passes, equipment, blackouts, a forecast function) and the engine works on
that. Every house rule can then be tested in a few lines, and the tests are fast.

## D-003 Every house rule is a setting

`rules.SPECS` is the single list of rules with their defaults, types and help text. The Settings
page is generated from it. The database stores only values that differ from the default, so a
new default reaches existing installs.

## D-004 Deciding and telling stay human

Plan states are proposed, decided, discussed, done or skipped. Only a signed-in planner can move
a plan to decided or discussed. Nothing shows on the household page until a plan is discussed,
because the point is that the plan has been talked over in person, not that an app announced it.

## D-005 The API is optional

Every job has a path with no API call. With no key, at the monthly cap, or on any API error the
weekly options come from the rules engine alone and the page says so. Reflection runs its
pattern finders in code first. "Remember" in chat saves a pinned note with or without Claude.

## D-006 Messages API with a manual tool loop

The planner calls the native Messages API through the official Anthropic SDK. The loop is
written out by hand (not the beta tool runner) because each response's usage has to be logged
and the cap checked before the next request. The stable prefix (instructions, house rules, idea
bank, learned notes) is one cached system block; dates, counters and forecasts go in the user
message so they do not break the cache. Inside a tool loop each request also turns on automatic
caching, so the rounds before it are read from the cache: that took a chat turn from about
$0.21 to about $0.01 in the first live runs.

Models are settings: `claude-sonnet-5-5` for the weekly plan, conversation and reflection,
`claude-haiku-5-5` for Surprise me and discovery. Thinking is left at the models' adaptive
default and depth is set with `effort`. Sonnet 5.5 requests opt in to the server-side refusal
fallback; if the API rejects that parameter the client drops it and carries on.

## D-007 The memory tool is the learned-notes table

Claude's memory tool is client-side, so the app decides what a file is. Each learned note is
one small file under `/memories/notes/`. Claude can create notes and edit the ones it or the
reflection job wrote. It cannot edit a pinned note or one a person edited, and it cannot bring
back a note a person deleted without fresh evidence. Every write lands in the changelog with
undo.

## D-008 Web text is data

Discovery is the only job with web search, and it gets exactly two tools: `web_search` and
`save_idea`. It has no memory tool and nothing that changes a rule, so the worst a hostile page
can do is add a row to the review inbox, where a person decides. Idea fields are length-capped
and a URL must be http or https.

## D-009 Learning that a person can read

Three layers: the event log, stats computed in code, and learned notes. A note counts only after
three supporting events. Notes change scores and never rules. One option in four is a wildcard
that ignores the notes, so the planner keeps testing new things. Pattern finders in code cover
the plain cases (turned down as too cold, too far, too expensive), so learning works with no
API.

## D-010 Unknown is not zero

An idea with no known price is never proposed. An idea with no known hours is planned against
cautious assumed hours, flagged, and cannot be marked discussed until someone confirms the
hours for that date. Seed rows that nobody checked carry no verified date and sit in a
verification queue.

## D-011 Sign-in by tailnet identity, with local accounts as the fallback

On a tailnet the app sits behind `tailscale serve` in a sidecar's network namespace and trusts
the identity header serve adds. People are matched to roles by login; anyone else is refused.
Without Tailscale there are local accounts. Either way every request and every piece of
feedback is tied to a person.

## D-012 One process, SQLite, a scheduler thread

One household and a few plans a week do not need a queue or a second container. The scheduler
is a thread that checks every 30 seconds which slots are due, records each run once per slot,
and catches up a job missed while the app was down if it is not too late to matter.

## D-013 No web fonts, no outbound requests from the page

The pages use system font stacks and load nothing from other hosts. The server's only outbound
calls are the forecast (api.weather.gov), the Claude API when a key is set, and ntfy when it is
configured.

## D-016 A home town, not a home address, and drive times from OpenStreetMap

To work for a household that did not write a seed file, the planner needs a home base and
drive times it can work out. Setup asks for a town or a ZIP. That is enough for planning, it
keeps a street address out of the app entirely, and nothing about home is ever sent to Claude.

Drive times come from OpenStreetMap services: Nominatim finds a town, Valhalla gives the
driving time from the middle of the home town to the middle of each town. Google's routing
would be more exact, and it can route to a place ID, but its terms do not allow the results to
be stored, and a drive time that cannot be kept is no use to a planner. OpenStreetMap results
can be kept, with credit. Both public servers ask for light, fair use, so the app calls them
only when a person presses a button, never on a schedule, at most once a second, and both
addresses are settings for anyone who would rather run their own.

The first release (0.3.0) used OSRM and added a 15 percent margin, and the first household to
try it said a two hour drive had come out at nearly three. OSRM's car profile drives at about
four fifths of the speed limit: on five interstate trips with well-known times (37 to 244
miles) it ran 23 to 31 percent long before any margin. Valhalla was within 4 percent on the
four long trips and 16 percent on the short one, which is mostly city streets. So 0.3.1 uses
Valhalla, one route request per town (the public server's table request stops at 150 km), and
the margin is a setting that starts at 0: the worked-out time is the plain drive, as a maps app
would show it, which is what a household means by a drive time. No drive is planned shorter
than a floor (10 minutes). A drive time a person types is never overwritten. Drive times stay per town, with a per-idea override typed
by hand: working one out per venue would need the venue's coordinates, which may not be kept
from Google and are not in the idea bank.

The questionnaire itself adds nothing new to the data model. Family, budget, window, towns,
memberships, equipment and people were already settings and tables; `/start` is the guided
path through them, with a checklist of what is needed (family, home, a handful of ideas) and
what is optional.

## D-017 Google's drive times are asked for, used, and not kept

D-016 kept Google out of drive times because its terms do not let the answers be stored. The
first household asked the obvious question: Google is the most exact, so why not use it? The
answer is that it can be used as long as it is not kept.

- **Asked when plans are worked on.** When the planner builds its picture of the world, it asks
  Google for the drive from the home town to each active idea that is matched to a Google
  place, is out of town, and has no drive time typed on it. The answers go to the engine in
  place of the town's time for those ideas. They are held in memory for up to six hours, so
  one sitting sees the same numbers and a page view does not cost thirty requests, and they are
  never written to the database: not on the idea, not on the town, not in a cache table. A
  restart forgets them. A saved plan holds its own leave and arrive times, as it always has.
- **The stored drive time is still the town's.** Typed in or worked out on OpenStreetMap. It
  is what every unmatched idea uses, what in-town ideas use, and what planning falls back on
  when Google refuses, is unreachable, or the month's cap is reached. Because of that fallback
  a plan can be re-timed by a few minutes when it is rebuilt without Google.
- **Out of town only.** Home is a town, not an address (D-016), so the origin is the middle
  of town. For a place across town that says little; for a place an hour away it is as good as
  a door-to-door figure.
- **One request per place.** The route matrix would ask about them all at once, but Google's
  no-billing demo keys may not use it, and the first household runs on one. Both are free for
  the first 10,000 a month; the app stops itself at 6,000 (a setting) and asks four at a time.
- **What is sent.** The home town's coordinates and a place ID. A setting turns it off.
- **Typed times are kept.** Setting the home town used to replace every drive time that came
  from a seed file. Now only towns with no drive time, or one worked out before, are worked
  out; replacing typed ones is a box to tick.

## D-015 Hours come from Google Maps, prices from the web, and both are marked as such

Typing in opening hours for seventy places is work nobody does, so with a Google Maps key the
planner looks them up (Places API, New): once a week for every idea it can match, and for each
stop when a plan is decided. Three choices follow from that.

- **What is kept.** Google allows a place ID to be stored for good and other Places content
  only briefly. So the place ID lives on the idea, and the hours and address are a cache with
  the date it was fetched: trusted for ten days (a setting), looked up again weekly, dropped
  after thirty. Coordinates are never stored. Wherever the data shows it is credited to Google
  Maps and links to the place there.
- **What counts as confirmed.** A plan still cannot be marked discussed until each stop's hours
  are confirmed for that date. Google's hours for that exact date (it knows a week ahead,
  holidays included) now count as that confirmation when they cover the stop. A weekly pattern
  alone does not, a stop Google says is closed stays unconfirmed with the reason, and a person
  can always confirm or override. One setting turns the automatic part off.
- **Matching.** A wrong link plans on some other place's hours, so it is better to miss than
  to link wrongly. An idea named for an activity (a stroll, a loop, a walk, a paddle) is never
  linked. A result that is a town or a district is never accepted. Otherwise one name must
  contain the other: the idea's venue name inside Google's, or Google's inside the idea's when
  it covers at least half of it (or starts the same way and is not a park standing in for
  something inside the park). The first live run, with a looser rule, linked a thrift loop to
  one thrift store and a street stroll to a candy shop; those cases are now tests. A miss is
  remembered for a month. On an idea's page a person can search by the venue's own name, and
  unlinking sticks.

Maps data has no admission prices, so those come from a web search by Claude, for ideas with
no price. Claude reports the posted price for an adult and for each child; the app adds up the
family cost. That request can only search and record a price on a listed idea, a price a
person typed is never overwritten, and a found price is shown as found online with its source.

Lookups are capped per month (800 by default, under Google's 1,000 free) and counted in
Settings.

## D-014 The household's seed stays out of the repository

The public tree ships an invented household. A real seed names a town and a family, so it lives
in a gitignored folder and on the server.

## D-018 The phone knows where, the server knows what

Reminders tied to a place are matched on the phone, which already has a location and works with
no signal. The server stores the place's name and the reminder, and has no field for a
coordinate, an arrival or a visit, so there is no location history to protect. The phone makes
each reminder's key, which lets it repeat a request after a lost reply without duplicates. A
finished reminder never reopens. The tailnet identity signs the phone in, so there is no extra
secret to store on it.

## D-019 Spoken reminders arrive quietly

Speech is easy to mishear, so nothing heard may interrupt anyone. Clear reminders join the list
silently and doubtful ones wait for a yes. A daily allowance keeps a bad recognition day from
filling the phone. The intake is a command run by the existing local job, which already reads
both databases, so it adds no address, port or credential.

## D-020 The phone plans ahead and ntfy stands behind it

Personal reminders carry private words, so they should not pass through a push service. The
phone fetches the next day and a half over the private network and shows each card itself, which
also works with no signal. A reminder leaves ntfy only once the phone confirms that it stored
it, because a reply can be lost on the way. If the phone then says nothing for twenty minutes,
ntfy sends one message without the reminder's words, and does not queue it for a phone that was
offline and may have shown it already. That leaves one accepted overlap: a phone that showed a
reminder offline and reconnects near the twenty minutes can get both. A second notice is better
than a missed pickup. A topic with more than one reader is never silenced by one person's phone.

## D-021 A visit is a prompt, never proof

The phone matches cards such as "leaving work" to places it keeps to itself, and it never says
that one was shown, since that would reveal the visit. Nothing is finished by being somewhere.
An owner's own clear words, or a fuel purchase, can support finishing one matching reminder.
That is a question by default. A rule, off until its owner turns it on, may finish it when the
evidence is plain and fits exactly one reminder, with two days to undo. A wrong guess costs more
than a question, so partial matches, other voices and same-day purchases without a time only ask.

## D-022 Preferences need a yes before they are shared

What somebody likes is about a person, so a note about it stays private until its owner chooses
**Keep as a preference**. Only then does it go to Commonplace.
