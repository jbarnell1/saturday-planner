# Saturday, every day

**Design proposal for review.** Keep the name, the little sun and the whole outing planner.
Give the person doing the planning a new first screen. The question it should answer in ten
seconds is "What can I take care of while I'm here?"

## A day in the app

| When | What I see | What I can do |
| --- | --- | --- |
| 7:15, before breakfast | A short WEB passage and "What did your partner do this week that made you feel loved?" | "When you saved me the corner piece, I felt known." Say it over coffee if it rings true. |
| 12:30, on a break | My note from Sunday resurfaces. "Ask how the presentation went." | Read it here. Call when it suits us. Tap done or move it to after dinner. |
| 5:15, arriving home | "Let one child lead ten minutes of play. Follow their rules." | Leave the phone on the counter. Tomorrow, let a different child choose. |
| After dinner | "Kitchen reset" means leftovers, counters, sink and setting up breakfast. | Finish or defer it myself. If the routine is unrealistic, change it. Nobody else has to reassign it. |
| Wednesday | Two Saturday options are ready. The outing budget is tight. | Open Plan, compare the free option, check hours, decide and talk it over as usual. |
| Sunday, five minutes | Upcoming promises, one chore I keep moving, last Saturday's wrap-up. | Ask what actually made the week easier. Drop an unhelpful prompt, own one recurring job and log outing spend. |

A day with no check marks is fine. Never score a marriage, count affection, compare parents,
send a report to a partner or imply a verse is a judgment on an unfinished task. A good test
after two weeks is whether someone else had to remember, ask or follow up less often.

## Put the relationship first

Give the largest space to a gesture. The task list can wait a few inches down the screen.
Offer two choices, **For my partner** and **For my kids**, with five ways to connect.
Let people skip suggestions without explaining. A kind moment does not need a receipt.

| Gesture | For my partner | For a child |
| --- | --- | --- |
| Compliments | Notice how they made a newcomer feel welcome. Tell them which moment stood out. | Describe the moment they tried again after the tower fell. |
| Gifts | Pick three songs from your history together. Give each one a handwritten caption. | Make a bookmark with a favorite character and tuck it into tonight's book. |
| Time | Bring two drinks to the porch. Ask which part of the week they wish they could replay. | Let them teach you a game. Give them ten minutes without looking at a screen. |
| Kindness | Remember an appointment and check in afterward. Take care of dinner if the day ran late. | Return to a hard moment, apologize for your part and give them a chance to talk. |
| Affection | Put down whatever is in your hands to greet them. Offer a hug. | Let them choose a hug, a high five or a wave. Respect the answer. |

**Personal touches over time.** In Remember, record "liked the lemon cake at the picnic"
with a person and optional date. Offer a reminder before the next picnic. Let the user
turn that memory into a recipe night or a gift idea. Keep surprises off shared lists and
lock screens. Offer an easy way to forget an old preference and avoid assuming that a
person always wants the same kind of affection. For multiple children, let the parent
choose whom to spend one-on-one time with without tracking who has received the most.

Start with gifts made from things at home. Later, allow an explicit "under $10" filter
only when a separately mapped gifts envelope supports it. Keep a free choice visible.
An outing allowance never becomes gift money. Do not buy, send, schedule a message or
write a compliment on the user's behalf. Prompt for the real detail only they know.

## Screens and interaction

- **Today** is the planner's start after sign-in. Date, greeting and an illustrated landscape.
  One practical invitation, with the passage nearby. Then a short list of commitments with
  one-tap completion and undo. Keep "add" in reach. On desktop, put reading and Saturday
  alongside the list. On phones, use one column, thumb-sized controls and the existing bottom bar.
  Make a long list collapsible. If everything is done, leave the space quiet.
- **Home routines** starts as a section of Today. Choose a job, its definition of done, next
  date and repeat pattern. A job belongs to its creator. Start with once and daily, then add
  specific weekdays, every other week and "after last done". Missed days roll into one open
  job. Show "move" and "stop repeating" in the row menu. On a busy day offer a five-minute
  version. A partner may later opt into a shared list and claim something, never get silently assigned.
- **Remember** starts with short dated notes in the same capture form. Later, offer undated
  notes, search, edit, a local time, snooze and deletion. Example: save "They loved the
  dinosaur book", pin a library reminder for Friday, then choose whether to add a library
  idea to Saturday. Preserve the note if the reminder is dismissed. Show the audience before
  saving. No automatic sharing, location tracking or background reading of conversations.
- **Saturday** stays at `/` for bookmarks, the offline itinerary and household sign-ins.
  Keep the discussed-only view, directions, forecast, packing, backup, wrap-up, calendar,
  Surprise and Quick add. Keep Plan, Ideas, Learned and Settings reachable. Keep planner-only
  decisions and existing household visibility rules. Show setup and urgent outing links on Today.
- **Settings** groups people and privacy, reminder delivery, outing rules, and connections.
  Preview what will leave the app. The home screen should still work without push, a model
  key or the budget service. Preserve dark mode, keyboard access, reduced motion and prefix hosting.

## A small, predictable notification service

Reuse the local clock, scheduler and ntfy transport. Give daily prompts their own optional
topic so turning on Saturday alerts never opts someone into devotions. Start with up to three
opt-in slots, morning, midday and evening. Use normal priority. Limit catch-up to a short
window and deduplicate by local date and slot, including across restarts and the repeated
hour in autumn. Never replay a morning backlog at bedtime. Keep the app usable when delivery fails.

For the first version, send only curated public text, a reference, and a link to Today.
Explain that every subscriber can read these and that planner accounts share the notification
log. Keep personal task text, notes and names out. Later, add per-person delivery routes
and quiet hours before enabling timed note alerts. Default the lock screen to "A reminder
is ready". Bundle simultaneous items and let the person pause the day. Preserve the weekly
planner's own alerts. Test with an injected transport, never a household topic.

Use the [World English Bible, Protestant Edition](https://ebible.org/engwebp/).
Store exact text and chapter links locally. Distinguish the practical suggestion from the quote.
Offer a reference-only mode, per-slot toggles and a larger rotation before expanding to reading
plans. No generated scripture.

## Money stays upstream

The source budgeting app already exposes a period, category identity, remaining amount,
rollover and special category types. A separate adapter should return only the selected
expense envelope. The person setting it up picks the budget and category by stable IDs.
Do not copy the ledger, store bank credentials or infer what a spouse bought.

Proposed read-only response for the adapter owner, with invented values:

```json
{
  "purpose": "family_outings",
  "currency": "USD",
  "available_minor": 1800,
  "period_start": "2027-05-01",
  "period_end_exclusive": "2027-06-01",
  "as_of": "2027-05-12T13:00:00Z"
}
```

- Map the source's effective remaining amount once, including rollover. Do not add rollover
  twice. Skip income and unsupported count-up categories. Require an actual data freshness time.
- First show a planner-only comparison, e.g. "$18 available for outings, refreshed at 8 AM".
  If the local planner has $32 left, show both separately. Never subtract logged outings from
  $18 again. Do not infer bank availability from a category or add the two balances.
- Later, with an explicit house rule, limit a new suggestion to the lesser of the local
  remainder and the fresh external amount after any **unposted** commitments. Reconcile holds
  by stable references or ask the user. Until that is reliable, keep the comparison informational.
  Enforce any hard ceiling in engine validation and test proposals, swaps and manual builds.
- If the adapter is enabled but unavailable, older than 24 hours, in another currency, missing
  the target date or ambiguous, say "Budget unavailable" and favor free daily ideas. Never
  change the existing monthly rule or a decided plan. With no adapter, behavior stays local.

## Where Claude helps

Start with one button, **Give me another idea**. A local library works immediately. Later
let Claude choose among already eligible ideas by ID and explain one in a sentence. For
example, "I have ten minutes and everyone is tired" can offer "Sit on the floor and let
your child show you one thing they made." Validate the ID against time, cost and dismissals.
If the response fails validation, the key is missing or the existing cap is reached, use a
local choice. Label the source. Never let the model send a message or decide a plan.

Keep personal notes separate from the outing memory and reflection jobs. A later "turn into
a reminder" action should parse dates locally, show the exact proposed reminder and require
Save. No model access to raw notes, budget records, identities or notification endpoints.
Use only explicit, non-sensitive choices such as "indoors", "no spend" and "ten minutes"
for idea selection. No web tools in that request. Test with a fake client and invalid IDs.

## Delivery and review order

1. **Today and daily nudges.** Additive tables, planner-owned list, dated reminders, repeat
   and undo, local invitations, WEB reading, opt-in ntfy and Saturday links. Verify 375 px
   and desktop, both roles, a second planner, time changes, restart, disabled services and
   a complete Saturday workflow. No app rewrite or background data import.
2. **Routines and notebook.** Split out lists only when they outgrow Today. Add edit,
   reschedule, search, pause, private destinations and timed alerts. Test ownership on every
   operation, no text in shared feeds, deletion and snooze across a date change.
3. **Read-only budget comparison.** Build against the example above while the upstream owner
   handles live data. Test zero, overspend, stale snapshots, overlapping commitments, period
   boundaries and an unplugged adapter. Review any enforcement separately.
4. **Optional assistant and weekly review.** Trial the curated selector and a five-minute
   Sunday review with a kill switch. Keep it only if it leads to more useful choices with
   fewer interruptions. Ask in person what to change.

Ship behind independent controls where appropriate. Back up SQLite before rollout. To roll
back, disable the new prompts and restore the prior image. Leave additive data in place
until the owner chooses to remove it. Keep private pages out of service-worker caches.
