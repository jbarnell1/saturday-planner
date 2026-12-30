@AGENTS.md

# CLAUDE.md: Saturday Planner

Proposes a family outing for each Saturday by Wednesday morning. A rules engine in plain code
keeps every plan inside the house rules; Claude chooses, explains and carries the chat. Public
repo, AGPL-3.0: never commit a real hostname, address, town, family name, API key, token or
anything about the household that runs it. The household's own seed lives in `household/`
(gitignored) and on the server, never in the tree.

## Shape
- `rules.py` every house rule as a setting with its default (`SPECS`). The database stores only
  what was changed. `config.py` is machine settings from the environment (`SAT_*`).
- `engine.py` the rules engine: filter, month shape, schedule builder, scoring, `validate`,
  `propose`, `reroll`, `build`, `swap_choices`, `surprise`. Pure: no database, no network. It
  gets a `World` snapshot from `world.py`.
- `plans.py` the plan service and its states (proposed, decided, discussed, done, skipped), and
  the event log every option is written to.
- `claude.py` the tools and the five jobs. `memory.py` backs Claude's memory tool with the
  learned-notes table. `learning.py` stats, notes, changelog, undo and the pattern finders.
- `scheduler.py` what runs when. `forecast.py` api.weather.gov. `notify.py` ntfy. `ics.py` feed.
- `places.py` Google Places lookups (hours, addresses). `routes.py` Google drive times to matched
  places, asked when the world is built and held in memory only. `geo.py` finding a town and
  working out per-town drive times on OpenStreetMap services (these are the ones stored).
  `setup.py` the first-run questionnaire (`/start`).
- `web.py` + `templates/` + `static/` the pages. `demo.py` the invented household for `sat demo`.
- `db.py` holds all SQL.

## Rules
1. **The engine decides what is allowed, Claude decides what is nice.** Times, costs and rule
   checks are computed in `engine.py`. Claude names idea ids; `propose_plan` builds and validates
   before anything is saved. Never let a model output set a time, a cost or a status.
2. **Deciding and marking discussed are human actions.** No tool, job or scheduler path may call
   `Planner.decide` or `Planner.discuss`.
3. **Every house rule is a setting with a test.** A new rule goes in `rules.SPECS`, is enforced
   in `engine.validate` (not only in ranking), and gets a test in `tests/test_engine.py`.
4. **Learned notes reorder, never loosen.** Note effects only add to a score. Wildcard options
   skip them. Pinned and person-edited notes are read-only to Claude and to reflection.
5. **Web text is data.** A request that carries `web_search` gets no memory tool and no tool that
   changes a rule. Discovery can only add inbox rows, and the price search can only record a
   price on a listed idea that has none. Keep it that way.
5a. **Google Places data is a cache, not a record** (`places.py`, D-015). Store the place ID;
   keep hours and address only in the idea's `places` cache with its fetch date; never store
   coordinates; credit Google Maps where it shows. Only a place's name and town are sent.
5b. **Google drive times are never written down** (`routes.py`, D-017). No column, setting,
   cache table or log line may hold a duration that came from Google. They live in the
   `Routes` object's memory for a few hours and reach the engine through `load_world(drives=)`.
   Only the home town's coordinates and a place ID are sent.
6. **Prompts carry first names, ages and the town. Nothing else about the family.** No address,
   no coordinates, no sign-in identities.
7. **The API is optional.** Every job has an engine-only path; the page says when Claude was not
   used. The monthly cap is checked before each call.
8. All SQL lives in `db.py`. Every in-app URL is built from `base` (templates) or `base(request)`.
9. Tests ship with changes: `uv run pytest -q` and `uv run ruff check .`. No network in tests:
   Claude is a scripted fake client (`tests/conftest.py`), forecasts are injected.
10. Mobile first: touch targets at least 44 px, check at 375 px. The household page must read at
    a glance.
11. No em dashes in UI copy, docs, prompts or commits.
12. Screenshots and the social preview use `sat demo` only (an invented household on a pinned
    date), never a real instance. See `docs/screenshots/README.md`.

## Releasing
CI (`ci.yml`) runs lint, tests and a Docker build that serves the demo; `gitleaks.yml` scans
history. A `v*` tag publishes `ghcr.io/jbarnell1/saturday-planner:<version>` and `:latest`
(`publish-image.yml`). To release: set the version in `pyproject.toml` and
`src/saturday/__init__.py`, run `uv lock`, add the section to `CHANGELOG.md`, merge, tag
`v<version>` on main, then make a GitHub release from the tag with that changelog section.
