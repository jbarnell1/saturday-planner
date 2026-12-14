# Status and roadmap

See [Saturday, every day](EVERYDAY.md) for the proposed daily experience, staged rollout,
and boundaries for reminders, budget data and Claude.

## Works today (0.1.0)

Everything in the build spec's ten steps: the rules engine, plan states, the pages, Claude's
tools and jobs, learning, the schedule, nudges, the calendar feed, the usage cap and discovery.
See [ACCEPTANCE.md](ACCEPTANCE.md) for the checks behind that sentence.

It is used by one household. Expect rough edges, and tell me about them.

## Known limits

- **United States forecasts only.** The forecast comes from api.weather.gov. Outside the US, set
  `SAT_FORECAST=off`: plans still work, outdoor ideas are just not checked against the weather.
- **Drive times are per town, unless Google is asked.** Setup works out the drive from the
  middle of your home town to the middle of each town. With a Google Maps key and the Routes
  API, the drive to each matched place out of town comes from Google when plans are worked on;
  places in your own town, and places Google could not match, keep the town's time or one typed
  on the idea. Home is a town, so every time starts from the middle of it, not from your door.
  Travel between two stops in different towns is estimated from the difference in their drive
  times from home.
- **Setup finds towns in the United States** unless you enter coordinates yourself.
- **One household per install.** There is no notion of several families.
- **The Claude jobs are tested against a stand-in client on every push, and against the real API
  only by hand.** Each has run live once (see ACCEPTANCE.md). A few real weeks are the real
  test, and the engine-only path is the fallback if anything is off.
- **Sign-in is simple.** Local accounts have no rate limiting and no password reset page (the
  planner sets a new password under Settings, People).

## Next

- Dated events from RSS and ICS feeds, filed in the review inbox (the spec's phase 2).
- A weekly view of what the verification queue wants checked before Saturday.
- Swap-day dates for reciprocal memberships entered in the app, not only in the seed.
- A one-tap "we went somewhere else" wrap-up, so unplanned outings still feed the budget and
  the no-repeat rule.

## Not planned

- Bookings or ticket purchases. The planner proposes; people buy.
- A map view or live routing.
- Public sign-up or hosting for other households.
