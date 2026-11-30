## What this changes

<!-- One or two sentences. Link the issue if there is one. -->

## Why

## How it was tested

<!-- Commands you ran, and what you checked by hand. For a UI change, add a phone-width
     screenshot made with `sat demo` (never a real household). -->

## Checklist

- [ ] `uv run pytest -q` and `uv run ruff check .` pass
- [ ] Tests added or updated for the change
- [ ] A new or changed house rule is a setting in `rules.py`, enforced in `engine.validate`, and tested
- [ ] Nothing automated can decide a plan or mark it discussed
- [ ] No real hostnames, towns, family names, keys or tokens in the diff
- [ ] SQL stays in `db.py`
- [ ] Docs updated if behavior or settings changed (README, `.env.example`, `docs/`)
