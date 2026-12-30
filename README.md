<p align="center">
  <img src="docs/brand/logo-160.png" width="128" height="128" alt="Saturday Planner logo: a smiling sun rising over a folded map">
</p>

<h1 align="center">Saturday Planner</h1>

<p align="center">
  A self-hosted family planner for everyday care, time together and Saturday outings.
</p>

<p align="center">
  <a href="https://github.com/jbarnell1/saturday-planner/actions/workflows/ci.yml"><img alt="CI" src="https://img.shields.io/github/actions/workflow/status/jbarnell1/saturday-planner/ci.yml?branch=main&label=ci"></a>
  <a href="https://github.com/jbarnell1/saturday-planner/tags"><img alt="Latest tag" src="https://img.shields.io/github/v/tag/jbarnell1/saturday-planner?sort=semver&label=version"></a>
  <a href="LICENSE"><img alt="License: AGPL-3.0" src="https://img.shields.io/github/license/jbarnell1/saturday-planner"></a>
  <a href="https://github.com/jbarnell1/saturday-planner/pkgs/container/saturday-planner"><img alt="Container image on ghcr.io" src="https://img.shields.io/badge/ghcr.io-jbarnell1%2Fsaturday--planner-2496ed?logo=docker&logoColor=white"></a>
  <a href="https://github.com/jbarnell1/saturday-planner/stargazers"><img alt="GitHub stars" src="https://img.shields.io/github/stars/jbarnell1/saturday-planner"></a>
  <a href="https://github.com/jbarnell1/saturday-planner/commits/main"><img alt="Last commit" src="https://img.shields.io/github/last-commit/jbarnell1/saturday-planner"></a>
</p>

<p align="center">
  <img src="docs/screenshots/phone-today.png" width="30%" alt="Today on a phone, with a thoughtful idea and reminders">
  &nbsp;
  <img src="docs/screenshots/phone-time.png" width="30%" alt="Family time with an evening to create and a date in the park">
  &nbsp;
  <img src="docs/screenshots/phone-household.png" width="30%" alt="Saturday itinerary with leave time, stops, costs and packing list">
</p>

<p align="center"><sub>Screenshots show <code>sat demo</code>: an invented family in an invented town. See <a href="docs/screenshots/README.md">how they were made</a>.</sub></p>

## What it is

A planner opens **Today** to remember what someone said, pick up a household responsibility
or protect a stretch of time for someone else. A private notebook connects those moments to
dates, follow-ups, prayer and a weekly review. [Walk through a week](docs/FAMILY.md).

Every Wednesday at 6:00 AM the outing planner builds two options for
the coming Saturday: where to go, when to leave, what each stop costs and when you will be home.
One parent picks an option, talks it over with the other in person, and taps Discussed. Only
then does the plan show on the page both adults see. On Saturday that page is the itinerary.

What makes it different is how the work is split. **A rules engine in plain code keeps every
plan inside your house rules** (a monthly budget, home in time for the nap, no repeats inside
eight weeks, an adult stop on every out-of-town trip), and **Claude adds the judgment** about
what fits this particular week and learns from what the family accepts and does. A language
model is good at "it has been a heavy week, keep it gentle" and unreliable at arithmetic and at
never forgetting a rule. Code is the reverse. Each does the half it is good at, and if the API
is unavailable the rules engine plans alone.

## Features

- **Guided Today** is optional. Set `SAT_CARE_ENABLED=1` with a trusted `SAT_CONTEXT_OWNER`
  on a single-planner, authenticated installation. Set `SAT_PICKUP_WEEK` to a pickup Friday
  in YYYY-MM-DD format. A locally selected invitation uses timed routines, family plans,
  notebook reminders, the private schedule and optional Commonplace brief. Routine matching
  uses English titles such as “Pick up the kids” and “Friday laundry”. Renaming a routine
  can remove its suggestion. The full list and idea browser remain available.
  Quieting a slot never completes a task. Hide a suggestion for today, two weeks or
  until you restore it. Saturday keeps a digest and expiry for each hidden idea.
  The timed selection has priority over optional [local suggestions](commonplace/README.md).
  Weekly review separates completed time from unconfirmed plans. Calendar overlaps
  are shown on the private time page. Meal names stay on Today.
  Daily pushes contain only a WEB reference. The Sunday evening link opens weekly review.
  Within 30 minutes of a scheduled personal alert the general nudge stays quiet.
  Outing wrap-ups, inbox digests and monthly summaries stay in the app in guided mode.
  Afternoon alerts skip quiet calendars with no timely reason. Personal reminders stay
  generic and never add to the unread count. Everyone on a configured topic can see the
  notification timing. Leave the daily topic unset for in-app readings only.
- **Today** gives each planner a personal list, daily chores, dated reminders and 40 ideas
  for showing care. Pick your partner or your kids, then choose a compliment, gift, time
  together, kindness or affection. Everything works without an AI key or a purchase.
- **Notebook** lets you pin a memory, follow up on a promise, collect gift ideas and plan time.
- **Family time** keeps track of dates, childcare, creative evenings, solo mornings and time
  with a child. Make a short series, alternate helpers and confirm each date individually.
- **Routines and weekly review** show planned work, completed estimates and unclaimed tasks.
  The departure checklist works back from the Saturday leave time.
- **Reflection** pairs a WEB passage with a practical action, a prayer prompt and optional ntfy delivery.
- **Options by Wednesday, without anyone remembering to start it.** One nap-safe plan and one
  nap-stretch plan, each timed to the minute and priced for the whole family.
- **House rules that hold.** Budget, outing window, nap-stretch days and out-of-town Saturdays
  per month, no repeats, seasons, opening hours, equipment and weather limits. Every rule is a
  setting, and every plan is checked against all of them before you see it.
- **Talk it over with Claude.** "Cheaper", "keep it close, we are worn out", "we have a party at
  2:00". Claude revises the options through the same tools, and a plan that breaks a rule is
  refused before it is saved.
- **Deciding and telling stay human.** Nothing shows on the household page until the plan is
  marked discussed. Until then it says only "Plan coming by Thursday".
- **It looks things up so you do not have to type them in.** With a Google Maps key, opening
  hours and addresses come from Google Maps every week, including holiday hours for the coming
  Saturday, and Google's hours for the date count as the confirmation a plan needs. The drive
  to each matched place out of town is asked from Google Maps when plans are worked on. Claude
  searches the web for admission prices that are missing.
- **It learns, and you can read what it learned.** Every option and what became of it is logged.
  Notes like "outdoor plans under 45°F get turned down" need three supporting events before they
  count, can be edited, pinned, deleted and undone, and never loosen a rule.
- **The whole route in one tap.** The plan links to Google Maps with every stop in order,
  starting from wherever your phone is.
- **Weather with a backup.** The forecast is re-checked Thursday and Friday evening. An outdoor
  plan that fails the weather rule is flagged, with its indoor backup one tap away.
- **Memberships and passes pay for themselves.** Member admissions count as $0, visits on a pass
  are counted, and expiry is flagged 60 days out.
- **Surprise me.** One button for one idea for right now or tonight, with a one-line reason.
- **Cheap to run.** About $2 a month in API use by the build's estimate, with a monthly cap you
  set. At the cap, and with no key at all, the rules engine keeps planning.

<p align="center">
  <img src="docs/screenshots/desktop-plan.png" width="92%" alt="The planning view on a desktop: this week's two options side by side with times, costs and month counters">
</p>

<p align="center">
  <img src="docs/screenshots/phone-learned.png" width="30%" alt="What I've learned: pinned and active notes with their evidence counts, and edit, pin and delete">
  &nbsp;
  <img src="docs/screenshots/phone-surprise.png" width="30%" alt="Surprise me: one idea for tonight with leave time, home time and cost">
</p>

## Everyday use

Open **Today** as a planner. The installed app and local planner sign-in open it first.
The Saturday tab and `/` still open the shared itinerary, including for household accounts.
On a phone, use More for Reflection, Weekly review and outing tools including Learned.

- Try **For my partner → Gifts → Another idea**, or **For my kids → Compliments**.
  Save an idea to your own list or act on it without logging anything. A new suggestion and
  reading appear when you open Today in the morning, afternoon or evening.
- Use **Add to my list** for a dated reminder or a repeating chore. A missed day leaves a
  single open item. Use the three dots to put a suggestion in your own words, change
  the date or remove it. Undo is available on the completion date. Items live in SQLite under
  your account. They stay out of Claude, pushes, the shared page and the offline cache.
  As with any data here, anyone with database access can read it. Use real sign-in for
  personal lists. Demo mode lets anyone switch accounts.
- **Daily reflections** is off by default. Choose up to three times in the server's
  configured time zone. All planners share those settings and the notification log.
  The scheduler must be running. Set `SAT_DAILY_NTFY_URL` to a separate topic for phone
  delivery, plus `SAT_DAILY_NTFY_TOKEN` if needed and `SAT_PUBLIC_URL` for the tap target.
  A push contains a verse, application and family idea, or just the reference. Everyone
  on that topic can read it. You can pause reflections and personal alerts for the day.
  Missed slots expire after 30 minutes or at the next period, whichever comes first.
  The app records a failed push in its notification log without retrying.
- The 16 readings come from the [World English Bible, Protestant Edition](https://ebible.org/engwebp/).
  Only tapping the chapter link visits the website. A separate, optional budget file can
  show available amounts for gifts and outings. See the [adapter format](docs/FAMILY.md#budget-adapter).

[Phone preview](docs/screenshots/phone-today.png) · [Desktop preview](docs/screenshots/desktop-today.png)

### My routines

Open **Today → My routines** for a [rolling week](docs/screenshots/phone-routines.png).
Each planner can create, edit, complete, undo or remove their own routines. A check mark
lasts for that date. The next occurrence follows the original schedule even if you miss
one. Add estimates for work you own and work still unclaimed to see your planned share
of the next seven days. Zero minutes excludes a routine from that comparison. Each account
has its own inventory and the app never assigns work to another person.

**Reserve** explicitly adds a shared, whole-day outing blackout with the reason "Reserved".
Existing plans and options must be reviewed first. Remove the blackout under Settings.
This affects the normal monthly rules and outing nudges. Creating a monthly routine alone
does not reserve a date. The calendar feed still contains only discussed and completed plans.

Optional alerts for routines, notes and family time use the daily ntfy topic by default.
You can configure [separate reminder topics](docs/FAMILY.md#notifications). Enable each alert individually.
The generic message and its time are visible to all subscribers and planners. The title and
details of the routine stay in the planner account. Alerts at one time are combined across
accounts, use local server time from 06:00 through 21:59 and expire after ten minutes.
Routine data lives in SQLite, including in any database backups, and is accessible to the
server operator. Never put personal information in the no-sign-in demo.

**Import routines** requires a signed-in planner. Upload a JSON list up to 64 KiB and
100 entries, for example

```json
[
  {
    "title": "Water the herbs",
    "detail": "Check the basil and mint.",
    "starts": "2027-05-12",
    "at": "08:30",
    "cycle": "weekly",
    "mine": true,
    "minutes": 10
  }
]
```

Use `daily`, `weekly`, `fortnightly`, `monthly`, `monthday`, `yearly` or an interval like
`days:3` (2 to 365 days from the first date). Leave `at` blank for an all-day item with
no alert. Use `monthly` for the same numbered weekday, with a fifth occurrence meaning
the last one. Use `monthday` for a fixed date, falling back to the last day of a shorter
month and returning to the original day when possible. February 29 anniversaries
fall on February 28 in shorter years. Existing titles are skipped. Imports never turn
on alerts or reserve dates. Keep personal import files outside the public source tree.

## Quick start

Try it with the invented demo household. No API key, no setup:

```bash
docker run --rm -p 8061:8061 ghcr.io/jbarnell1/saturday-planner sat demo --host 0.0.0.0
```

Open <http://localhost:8061/today>. The demo is pinned to a Wednesday morning with options waiting.

To run it for your own household:

```bash
git clone https://github.com/jbarnell1/saturday-planner && cd saturday-planner
cp .env.example .env                              # add ANTHROPIC_API_KEY, or leave it empty
mkdir -p data seed && sudo chown 1000 data
docker compose up -d
```

Open <http://localhost:8060> and create the planner account. The app then walks you through a
short setup: who is in the family, where home is (a town or ZIP is enough), your budget and
outing window, the towns you drive to, memberships and equipment. Drive times are worked out
for you, and Claude can search for places near home to start your idea bank.

The seed file is optional: a way to load a whole household at once. It is read once, into an
empty database; its format is in [docs/SEED.md](docs/SEED.md). Leave `seed/` empty to start
from the setup page alone.

For a household on a tailnet, [deploy/stack](deploy/stack/README.md) runs the app behind its own
Tailscale name with sign-in by tailnet identity.

### Without Docker

```bash
uv sync
uv run sat demo                           # the invented household, at http://127.0.0.1:8061
SAT_SEED_FILE=seed/seed.yaml uv run sat serve
uv run sat plan --engine                  # print this Saturday's options in the terminal
```

## How a week goes

| When | What happens |
|---|---|
| Wednesday 6:00 AM | Claude builds this Saturday's options through the rules engine and writes a short reason for each. A nudge says they are ready. |
| Wednesday | The planner opens the planning view and approves an option, swaps a stop, re-rolls, or talks it over with Claude. |
| By Thursday evening | They tell the other adult in person, confirm each stop's hours, and tap Discussed. Now the plan is on the household page. If nothing is decided by Thursday noon, the page warns and a second nudge goes out. |
| Thursday and Friday 6:00 PM | The forecast is re-checked. A plan that now fails the weather rule is flagged with its backup. |
| Saturday | The household page is the itinerary: leave time, stops with addresses, costs, home-by time and what to pack. |
| Sunday | A reminder to log what was spent and a quick rating. Budget, visit history and pass use update, and the reflection job updates the learned notes. |

"Plan a day" runs the same flow for any other date: a morning, an afternoon after the nap, an
evening or a full day.

## What leaves your server

- **OpenStreetMap services (Nominatim and Valhalla)**, only when you ask during setup: a town's
  name to find it, and town-level coordinates to work out the drive from home. No key. Never on
  a schedule. Point them elsewhere or switch them off with `SAT_NOMINATIM_URL` and
  `SAT_VALHALLA_URL`.
- **api.weather.gov**, for forecasts: a town's coordinates and the app's name. No key. Set
  `SAT_FORECAST=off` to stop it.
- **The Claude API**, only if you set `ANTHROPIC_API_KEY`. Prompts carry first names, ages, the
  home town, your house rules, the idea bank and the outing history. They never carry a home
  address. The discovery job, off by default, adds web search.
  The optional personal idea selector has its own request with only a fixed situation label
  and curated choices. Notebook entries, family time, routines and external balances stay local.
- **Google Maps (Places API)**, only if you set `GOOGLE_MAPS_API_KEY`: the name of a place in
  your idea bank and its town, to get its opening hours and address back. The place ID is kept;
  the hours and address are a short-lived cache that is looked up again each week.
- **Google Maps (Routes API)**, only with that key, the Routes API enabled on it and a home town
  set: the home town's coordinates and a place ID, to get the drive time back. The answer is
  used for planning and never saved. A setting turns it off.
- **Web search through the Claude API**, for the admission price of ideas that have none (a
  setting, on by default when there is a key): the place's name and town.
- **Your ntfy server**, only for the topics you configure. Outing nudges use `SAT_NTFY_URL`.
  Optional daily reflections use `SAT_DAILY_NTFY_URL`. Personal alerts send a generic prompt
  to open Today, using that topic or a dedicated topic configured for the planner.

Nothing else. The pages load no fonts, scripts or images from other hosts, and there is no
telemetry. Links to Google Maps (a stop's address, the whole route) are plain links: they send
nothing until you tap one, and then it is your phone that opens Maps, not the server.

## Configuration

House rules live in the app, under Settings: every one has a default and can be changed without
touching code. The machine settings below go in `.env`.

| Setting | What it does |
|---|---|
| `ANTHROPIC_API_KEY` | A Claude API key made for the planner. Empty: the rules engine plans alone |
| `GOOGLE_MAPS_API_KEY` | Optional. A Google Maps Platform key with Places API (New), so hours are looked up, not typed in. Add Routes API for Google's drive times |
| `SAT_AUTH` | `local` (accounts with passwords), `tailscale` (trust the tailnet identity header), or `none` |
| `SAT_TZ` | The household's time zone. Schedules are read in it |
| `SAT_SEED_FILE` | A seed file loaded into an empty database |
| `SAT_FORECAST` | `nws` or `off` |
| `SAT_NTFY_URL` | A ntfy topic address for nudges. Empty keeps them in the app |
| `SAT_DAILY_NTFY_URL`, `SAT_DAILY_NTFY_TOKEN` | Separate topic and optional bearer token for daily reflections |
| `SAT_REMINDER_NTFY_URL_<id>`, `SAT_REMINDER_NTFY_TOKEN_<id>` | Optional separate reminder delivery by planner account number |
| `SAT_DAILY_OWNER` | Account number of the only reader of the daily topic, when there are several planners |
| `SAT_FUEL_FILE` | Optional list of [fuel purchase dates](docs/FAMILY.md#finishing-errands) from your finance service |
| `SAT_BUDGET_FILE` | Path to a read-only JSON summary from the external budget service |
| `SAT_CONTEXT_FILE`, `SAT_CONTEXT_OWNER` | Optional [daily context](docs/FAMILY.md#daily-context) file and the one planner account number allowed to view it |
| `SAT_PUBLIC_URL` | The address people open, for links in nudges and the calendar feed |
| `SAT_NOMINATIM_URL`, `SAT_VALHALLA_URL` | Where towns are found and drive times worked out. Empty switches one off |
| `SAT_BASE_PATH` | The path a reverse proxy serves the app under, if it has no hostname of its own |

The full list with comments is in [.env.example](.env.example).

## Documentation

| Doc | What it answers |
|---|---|
| [docs/FAMILY.md](docs/FAMILY.md) | How do I use the family planner and configure alerts, optional AI and budgets? |
| [docs/SEED.md](docs/SEED.md) | How do I describe my towns, ideas, memberships and equipment? |
| [deploy/stack/README.md](deploy/stack/README.md) | How do I run it behind Tailscale with sign-in by identity? |
| [docs/DECISIONS.md](docs/DECISIONS.md) | Why is it built this way? |
| [docs/ACCEPTANCE.md](docs/ACCEPTANCE.md) | What does it promise, and which test holds each promise? |
| [docs/ROADMAP.md](docs/ROADMAP.md) | What works today, what are the limits, what is next? |
| [SECURITY.md](SECURITY.md) | How does sign-in work, and what can Claude do and not do? |
| [CONTRIBUTING.md](CONTRIBUTING.md) | How do I set it up and send a change? |
| [CHANGELOG.md](CHANGELOG.md) | What changed in each release? |

## Project status and roadmap

Used by one household so far. Everything in the list above is built and tested, but it is new:
expect rough edges. Forecasts are United States only, drive times are per town unless a Google
Maps key is set, and the Claude jobs have run against the real API only a handful of times,
not for real weeks yet.
The honest list is in [docs/ROADMAP.md](docs/ROADMAP.md).

## How it was built

This project was built with heavy help from Claude Code, from a written build spec, in the open
about that. The rules engine is plain Python with a test for every house rule, and the spec's
acceptance checks are tests too ([docs/ACCEPTANCE.md](docs/ACCEPTANCE.md)): more than 130 tests, no network
needed, run on every push along with a Docker build and a secret scan.

## Contributing

Bug reports and pull requests are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md).

## Security

Run it on a private network. Report a vulnerability privately through GitHub's Security tab.
See [SECURITY.md](SECURITY.md).

## License

[AGPL-3.0](LICENSE).
