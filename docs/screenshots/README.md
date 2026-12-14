# Screenshots

Every screenshot here shows `sat demo`: an invented household (Alex, Sam, Riley and Jo) in an
invented town (Maple Falls), on a pinned date. None of the places, people, prices or outings
are real, and no real household's instance has ever been photographed for this repository.

The demo's weekly note and reasons marked "Claude" were written by hand for the demo. `sat demo`
runs with no API key, so nothing in it comes from a live API call.

## Making them again

```bash
uv run sat demo --port 8061                       # a fresh invented household
uv run --with playwright python scripts/shots.py http://127.0.0.1:8061
```

The script walks the demo week forward (approve, confirm hours, discussed), so start from a
fresh demo each time. Phone shots are 390x844 and desktop shots are 1440x900, both at scale 2.
Today, routines, notebook, family time, reflection and weekly review come before any outing decisions.

## The logo

`docs/brand/` holds the logo, generated with an image model from a written description (a
smiling sun rising over a folded map, on forest green) and cut to a rounded app icon. The app
icons in `src/saturday/static/` are the same image: rounded for browsers, and a full square
(`icon-maskable.png`) for phones that cut their own shape.
