"""The `sat` command: serve the app, load a seed, plan from the terminal, run a job."""

from __future__ import annotations

import argparse
import logging
from datetime import date

from . import __version__
from .claude import Claude
from .config import load
from .db import DB
from .notify import Notifier
from .plans import KIND_LABEL, Planner, clock_label
from .scheduler import SCHEDULE, Jobs
from .seed import load_seed


def _planner() -> tuple[Planner, Claude, Jobs]:
    settings = load()
    db = DB(settings.db_path)
    planner = Planner(db, settings)
    claude = Claude(planner, settings)
    return planner, claude, Jobs(planner, claude, Notifier(db, settings))


def cmd_serve(args: argparse.Namespace) -> None:
    import uvicorn

    from .web import create_app

    settings = load()
    uvicorn.run(create_app(settings), host=args.host or settings.host, port=args.port or settings.port,
                root_path=settings.base_path, proxy_headers=True, forwarded_allow_ips="*", log_level="info")


def cmd_demo(args: argparse.Namespace) -> None:
    """Serve the invented demo household from a throwaway folder, on a pinned date."""
    import tempfile
    from pathlib import Path

    import uvicorn

    from . import demo
    from .web import create_app

    data_dir = Path(args.data) if args.data else Path(tempfile.mkdtemp(prefix="saturday-demo-"))
    settings = demo.demo_settings(load(), data_dir)
    db = DB(settings.db_path)
    clock = demo.build(db, settings)
    print(f"Demo data in {data_dir}. Open http://{args.host}:{args.port}/")
    uvicorn.run(create_app(settings, db=db, clock=clock), host=args.host, port=args.port, log_level="warning")


def cmd_seed(args: argparse.Namespace) -> None:
    settings = load()
    path = args.file or settings.seed_file
    if not path:
        raise SystemExit("Name a seed file, or set SAT_SEED_FILE.")
    counts = load_seed(DB(settings.db_path), path, update=args.update)
    print("Loaded " + ", ".join(f"{n} {what}" for what, n in counts.items() if n) + ".")


def cmd_plan(args: argparse.Namespace) -> None:
    planner, claude, _ = _planner()
    day = date.fromisoformat(args.date) if args.date else planner.this_saturday()
    result = claude.weekly_plan(day, window=args.window) if not args.engine else None
    if result is None:
        planner.generate(day, args.window)
    print(f"{day:%A, %B %d, %Y}")
    if result:
        print(result["note"])
    for note in planner.notes(day):
        print(note)
    for plan in planner.options(day):
        label = KIND_LABEL.get(plan["kind"]) or plan["window"]
        print(f"\n{label}: ${plan['est_cost']:.0f}, leave {clock_label(plan['leave'])}, "
              f"home {clock_label(plan['home'])}{' (wildcard)' if plan['wildcard'] else ''}")
        for stop in plan["stops"]:
            print(f"  {clock_label(stop['arrive']):>8}  {stop['name']}  ${stop['cost']:.0f}")
        for reason in plan["reasons"]:
            print(f"  - {reason}")


def cmd_job(args: argparse.Namespace) -> None:
    _, _, jobs = _planner()
    print(jobs.run(args.name))


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(prog="sat", description="Saturday Planner")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="run the web app and the scheduler")
    serve.add_argument("--host")
    serve.add_argument("--port", type=int)
    serve.set_defaults(fn=cmd_serve)

    demo = sub.add_parser("demo", help="serve an invented demo household on a pinned date")
    demo.add_argument("--host", default="127.0.0.1")
    demo.add_argument("--port", type=int, default=8061)
    demo.add_argument("--data", help="folder for the demo database (default: a new temporary folder)")
    demo.set_defaults(fn=cmd_demo)

    seed = sub.add_parser("seed", help="load a seed file (towns, ideas, memberships, people)")
    seed.add_argument("file", nargs="?")
    seed.add_argument("--update", action="store_true", help="overwrite ideas that already exist")
    seed.set_defaults(fn=cmd_seed)

    plan = sub.add_parser("plan", help="build and print the options for a date")
    plan.add_argument("date", nargs="?", help="YYYY-MM-DD, default this Saturday")
    plan.add_argument("--window", choices=["saturday", "morning", "afternoon", "evening", "full_day"])
    plan.add_argument("--engine", action="store_true", help="rules engine only, no API call")
    plan.set_defaults(fn=cmd_plan)

    job = sub.add_parser("job", help="run one scheduled job now")
    job.add_argument("name", choices=list(SCHEDULE))
    job.set_defaults(fn=cmd_job)

    args = parser.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
