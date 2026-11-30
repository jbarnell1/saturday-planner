# Contributing to Saturday Planner

Thanks for looking. This is a small project run by one household, so reviews can take a few
days. Bug reports with exact steps are as welcome as code.

## Before you start

- **Bugs and small fixes:** open an issue or go straight to a pull request.
- **New features:** open an issue first. The app is kept small on purpose (one household, one
  outing a week), so it is worth agreeing on the shape before you write code.
- **Security problems:** do not open a public issue. See [SECURITY.md](SECURITY.md).

## Set up

You need Python 3.12 and [uv](https://docs.astral.sh/uv/). No API key and no network are needed
to run the tests or the demo.

```bash
git clone https://github.com/jbarnell1/saturday-planner && cd saturday-planner
uv sync
uv run pytest -q
uv run ruff check .
uv run sat demo          # an invented household at http://127.0.0.1:8061
```

## Where things live

| File | What it does |
|---|---|
| `src/saturday/rules.py` | Every house rule as a setting with its default |
| `src/saturday/engine.py` | The rules engine. Pure functions over a `World` snapshot, no I/O |
| `src/saturday/world.py` | Builds that snapshot from the database |
| `src/saturday/plans.py` | Plan states and the proposal event log |
| `src/saturday/claude.py` | Claude's tools and the five jobs |
| `src/saturday/memory.py` | Claude's memory tool, backed by the learned-notes table |
| `src/saturday/learning.py` | Stats, learned notes, changelog and undo |
| `src/saturday/scheduler.py` | What runs when |
| `src/saturday/forecast.py`, `notify.py`, `ics.py` | Forecasts, nudges, the calendar feed |
| `src/saturday/db.py` | The only code that runs SQL |
| `src/saturday/web.py`, `templates/`, `static/` | The pages |

## Rules a change has to keep

These are the same rules the maintainer works to (they are also in `CLAUDE.md`).

1. **The engine decides what is allowed.** Times, costs and rule checks are computed in
   `engine.py`. A plan from Claude is built and validated by the engine before it is saved.
2. **Deciding and marking discussed stay human actions.** Nothing automated may call them.
3. **Every house rule is a setting with a test.** Add it to `rules.SPECS`, enforce it in
   `engine.validate`, and test it in `tests/test_engine.py`.
4. **Learned notes reorder choices and never loosen a rule.**
5. **Web text is data.** A request with web search gets no memory tool and nothing that changes
   a rule or a setting.
6. **Prompts carry first names, ages and the town, and nothing else about the family.**
7. **The API is optional.** Every job must still work with no key.
8. **All SQL lives in `db.py`.** Every in-app URL is built from `base`.
9. **Tests ship with the change.** No network in tests. `uv run pytest -q` and
   `uv run ruff check .` must pass.
10. **Mobile first.** Touch targets are at least 44 px and pages are checked at 375 px wide.
11. **Never commit anything real.** No hostnames, addresses, towns, family names, keys or
    tokens. Screenshots use `sat demo`.
12. **Plain language, no em dashes** in UI copy, docs, prompts and commit messages.

## Pull requests

- One change per pull request, on a branch off `main`.
- Say what you changed, why, and how you tested it. For a UI change, add a phone-width
  screenshot made with `sat demo`.
- CI runs lint, tests, a Docker build and a secret scan. All of them need to pass.

## Using AI tools

Most of this project was written with Claude Code, and AI-assisted contributions are welcome. The
bar is the same either way: you have read and understood the change, it has tests, and you ran
it. Say in the pull request if a tool wrote most of it.

## License

Saturday Planner is licensed under [AGPL-3.0](LICENSE). By contributing you agree that your
contribution is licensed under the same terms.
