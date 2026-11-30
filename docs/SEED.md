# The seed file

A seed file is how a household's own world gets into the planner: its towns and drive times,
its idea bank, its memberships and equipment, its people and any house rules that differ from
the defaults. It is loaded once, into an empty database (`SAT_SEED_FILE`), or by hand:

```bash
sat seed path/to/seed.yaml            # adds what is missing, leaves the rest alone
sat seed path/to/seed.yaml --update   # also overwrites ideas and passes that already exist
```

Keep your real seed file out of any public repository. It names your town and your family.
A complete invented example is [`src/saturday/seeds/demo.yaml`](../src/saturday/seeds/demo.yaml).

Everything in the seed can be edited in the app afterwards. The seed is only the starting point.

## Sections

```yaml
settings:        # house rules that differ from the defaults (keys: src/saturday/rules.py)
  home_town: Maple Falls
  in_town_regions: [Maple Falls]     # everything else counts as an out-of-town Saturday
  grace_regions: [Port Ashby]        # regions that get the later home-by time
  family:                            # first names and ages only: this is all Claude is told
    - {name: Alex, role: adult}
    - {name: Riley, role: child, born: "2021-09-14"}

users:           # who may sign in. identity is the Tailscale login (an email) or a sign-in name
  - {name: Alex, role: planner, identity: alex@example.com}
  - {name: Sam, role: household, identity: sam@example.com}

towns:           # drive is minutes one way from home; lat and lon are only for the forecast
  - {name: Maple Falls, region: Maple Falls, drive: 12, lat: 41.6, lon: -93.6}

equipment:
  - key: bikes
    name: Bikes
    months: [3, 4, 5, 6, 7, 8, 9, 10, 11]
    min_feels_like: 50               # an idea that needs bikes is never proposed below this
    max_wind: 20
    dry: true
    no_storms: false
    travels: false                   # false keeps out-of-town rides off the table
    packing: [Helmets]

ideas:
  - key: maple-falls-zoo             # a unique slug: passes and pairings refer to it
    name: Maple Falls Zoo
    town: Maple Falls
    area: ""                         # stops in one area sit within about 15 minutes of each other
    role: kids                       # kids | adults | both | food
    category: zoo
    cost: 37                         # family cost at the door, 2 adults and 2 children. Omit or null if unknown
    cost_notes: $10 adults, $8.50 ages 3 to 12
    setting: outdoor                 # indoor | outdoor | mixed
    months: [4, 5, 6, 7, 8, 9, 10]   # omit for all year
    season: ["11-21", "12-31"]       # a date range inside the year, for things like holiday lights
    hours: daily 09:00-17:00         # see below. Omit until someone has checked
    minutes: 120                     # typical time on site
    drive: 15                        # only when it differs from the town's
    equipment: bikes                 # only for ideas that need it
    url: https://example.com
    verified: "2026-11-20"           # the date hours and prices were last checked. Omit if never
    favorite: false
    status: active                   # active | paused | retired
    notes: Lions are out in the morning.
    visited: ["2026-10-17"]          # past visits, so the no-repeat rule and "new to you" start right

passes:
  - key: zoo-membership
    name: Zoo membership
    kind: membership                 # membership | pass
    held: true                       # false for one you are thinking of buying
    start: "2026-07-01"
    expiry: "2027-06-30"
    cost: 120                        # what it cost; counted in the budget only if the setting says so
    covers:
      - {idea: maple-falls-zoo, coverage: free}
      - {idea: port-ashby-zoo, coverage: half}
      - {idea: science-hall, coverage: free, visits: 1}          # a pass that allows one visit
      - {idea: wonder-museum, coverage: free, dates: ["2027-02-14"]}  # free on these dates only

pairings:        # ready-made combinations the picker should consider
  - {name: Grand Station, ideas: [paper-studio, station-model-trains, crossroads-roasters], note: Nearly free.}

blackouts:
  - {date: "2027-05-29", reason: Grandparents visiting, effect: no_out_of_town}   # or no_outing, no_nap_stretch
```

## Hours

`hours` is a short string. Days that are not named are closed, unless `daily` sets the default.

| You write | Meaning |
|---|---|
| `daily 09:00-17:00` | Every day, 9 to 5 |
| `Tue-Sat 10:00-17:00` | Tuesday to Saturday, closed Sunday and Monday |
| `Mon-Fri 9-20; Sat 9-18; Sun closed` | Different hours by day |
| `daily 09:00-17:00; Mon closed` | Every day but Monday |
| (nothing) | Not checked yet |

An idea with no hours is planned cautiously (an indoor place is assumed open 10:00 to 5:00, a
park all day), the plan shows "hours not checked", and it cannot be marked discussed until
someone confirms the hours for that date.

## Prices

`cost` is always what a family of two adults and two children pays at the door. Discounts do not
go here: say what a membership or pass covers under `passes`, and the planner uses whichever
leaves the lowest cost. An idea with no known price is never proposed. It sits in the idea bank
under "To check" until someone fills it in.
