# A week with Saturday

Start with a signed-in planner account. The demo at `/today` uses invented people and
allows account switching. Use fictional details there. Household accounts still open the
shared Saturday itinerary. On a phone, **Home** opens routines and **More** opens the
reflection, review, settings and outing tools.

[Today on desktop](screenshots/desktop-today.png) · [Today on a phone](screenshots/phone-today.png)

## Notice something and act on it

1. Someone mentions a pottery class. In **[Notebook](screenshots/phone-notebook.png)**,
   choose Interest and jot down what you heard. Pin an undated note to rotate it through
   Today. Or add a date and time. It appears on Today from that date until you check it off.
   **Tomorrow** moves the reminder one day ahead at the same time. **Done** keeps the note
   and clears the reminder. Search, edit, unpin or delete entries whenever you like.
2. Choose **Plan time** on the note. For a creative evening, put down what you'll handle
   during that time, including bedtime and cleanup. Ask what time actually works. The first
   500 characters of the note are copied into the editable details. After saving, the two
   records are independent. Deleting one preserves the other.
3. For a small kindness instead, open **Find a thoughtful way to follow up**. Select a
   partner or child, a gesture and the moment. Try five quiet minutes. Personalize the
   idea or just do it. The app never sends a compliment or contacts a helper.
4. At **[Weekly review](screenshots/phone-review.png)**, start by listening. Ask what felt
   heavy. Save what you heard and one concrete promise with a follow-up date.
   Last week's estimated minutes are a conversation starter. Ask what somebody still
   had to notice, pick up, arrange or remind you about.

## Protect time before filling the week

In **[Family time](screenshots/phone-time.png)**, try a weekly date outside the house.
Enter two possible childcare helpers to alternate asks. **Four weeks** makes four dates
one week apart. **Four alternating weeks** places them two weeks apart. Confirming care
for the first date leaves later dates awaiting confirmation. Only tap **Confirm care**
after arranging it yourself. Today shows the next three unfinished blocks this week.
Weekly review shows the whole week, including outstanding childcare.

Use **Creative night** to start at 7 PM, or **Protect a morning** for an 8 to 11 AM
Saturday. Monthly creates three dates on the same numbered weekday, with a fifth weekday
meaning the last. Give a child one-on-one time or set aside time for friends or community.
Each occurrence is editable separately. A conflict with your own blocks stops the whole
save. An overlap with a decided or discussed outing shows a warning.

Personal time stays off the shared calendar. To actually keep a whole Saturday free,
use **Routines → Saturdays → Reserve** before making outing plans. That adds a shared
blackout called Reserved. Release it in Settings. For a decided outing, **Out the door**
works backward from departure, including getting dressed, breakfast, packing and shoes.
Each planner has their own checklist.

**[Routines](screenshots/phone-routines.png)** can start with eight unclaimed jobs or
a [private JSON import](../README.md#my-routines). Add your own definition of done and
estimate the whole job, including planning and putting things away. Add estimates for
unclaimed work too. The next seven days compare your planned minutes with the minutes
in your own inventory. Zero-minute entries are excluded. A check records the estimate at
that moment, and undo removes that day's credit. Completed estimates survive edits and
removal of the routine. There is no partner activity tracking or relationship score.

## Notifications

Use **[Reflection](screenshots/phone-reflect.png) → Daily reflections**. Morning, afternoon
and evening are opt-in and use `SAT_TZ`. The readings come from the public domain
[World English Bible, Protestant Edition](https://ebible.org/engwebp/). Each reading has
a separate practical application. Prayer notes remain in the account. Full reflections
include the reading, application and an idea. Reference-only sends just a citation.

- Enable the scheduler. Set `SAT_PUBLIC_URL` to the externally reachable app URL including
  any base path. Set `SAT_DAILY_NTFY_URL` and optionally `SAT_DAILY_NTFY_TOKEN` for
  reflection delivery. With no topic, enabled reflections appear in the planner log only.
- For personal alerts, check the box on a routine, note or time block. The message says
  "Open Today to check your list." The time is visible in the planner log. Everyone on
  the daily topic receives it by default. Use an access-controlled topic.
- For independent destinations, find each planner's account number under Daily reflections.
  For account 7, set `SAT_REMINDER_NTFY_URL_7` and optionally `SAT_REMINDER_NTFY_TOKEN_7`.
  Once any dedicated URL is set, only mapped accounts receive personal alerts. Unmapped
  accounts have no fallback to the shared topic. Reflections still use the daily topic.
  Check the mapping when changing accounts or restoring a different database.
- Personal alerts run from 06:00 through 21:59 with a ten-minute delivery window. Notes
  use the reminder time, and time blocks use the start time. Alerts at the same minute
  combine across the shared destination or within each mapped account. Daily slots have
  a 30-minute window bounded by the period. Failed deliveries are logged without retry.
- **Pause** affects every planner's personal alerts and reflections through the rest of
  the local day. Outing notifications on `SAT_NTFY_URL` continue independently.

## Budget adapter

The budgeting service owns the live connection. Export a single JSON object or an array
of summaries. Mount the file read-only, outside the public source tree. Set
`SAT_BUDGET_FILE` to its path inside the app container. Replace the file atomically.
For example, this fictional snapshot would be usable on the morning of May 12, 2027.

```json
[
  {
    "purpose": "family_outings",
    "currency": "USD",
    "available_minor": 1800,
    "period_start": "2027-05-01",
    "period_end_exclusive": "2027-06-01",
    "as_of": "2027-05-12T13:00:00Z"
  },
  {
    "purpose": "gifts",
    "currency": "USD",
    "available_minor": 750,
    "period_start": "2027-05-01",
    "period_end_exclusive": "2027-06-01",
    "as_of": "2027-05-12T13:00:00Z"
  }
]
```

Map stable category IDs upstream and include rollover once. Emit only the effective
remaining amount in integer cents. Keep account numbers, bank credentials, purchases
and merchant information out of the file. The app reads at most 64 KiB plus one byte
to detect oversize files. It expects one row per requested purpose. The target day
(today for gifts, Saturday for outings) must fall within the period. The snapshot must
have a time zone, be younger than 24 hours and be no later than the server clock.

All planners can see these summaries. The outing figure appears alongside local spending
limits for comparison. It never changes a rule or deducts an outing twice. Gift ideas
stay free by default. A fresh gift balance of at least $5 allows a treat suggestion capped
at the lesser of $10 and the remaining amount. Missing or invalid data cannot enable it.
The app never buys anything or writes back to the budgeting service.

## Privacy and rollout

Personal pages are planner-only and owner-scoped. They stay out of the offline cache,
shared itinerary, calendar feed, outing memory and scheduled model prompts. The SQLite
database and backups contain readable personal data. Restrict access to the server,
database and backups. Sign out on shared devices. Use local or Tailscale authentication.

With **Use Claude for this choice**, only the selected situation label and curated ideas
go to the model. It returns an index and has no tools. Missing key, exhausted spending
cap, service failure or invalid response all use a local choice. The app displays your
note alongside the result locally. Outing chat remains separate and has its own
[data flows](../README.md#what-leaves-your-server).

Before updating, back up the SQLite database using a consistent backup or stop the app
before copying its data directory. Startup adds tables and indexes. Check a planner and a
household login, test the outing flow, and try alerts with a test topic before enabling
any real ones. To roll back, disable the daily slots and return to the prior image.
Keep the data directory intact to retain the new entries for a future upgrade.
