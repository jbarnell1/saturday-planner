"""A throwaway demo household with a few weeks of invented history, on a pinned date.

Used for trying the app and for the screenshots in the README: nothing in it is a real place
or a real family. `sat demo` serves it from a temporary folder and never touches real data.
"""

from __future__ import annotations

import dataclasses
import secrets
from datetime import date, datetime, timedelta
from pathlib import Path

from . import engine, learning
from .config import Settings
from .db import DB
from .plans import Planner
from .seed import load_seed

DEMO_NOW = (2027, 5, 12, 7, 10)  # a Wednesday morning, options just built
SEED = Path(__file__).resolve().parent / "seeds" / "demo.yaml"

HISTORY = [
    # (Saturday, idea keys, spent, kids, adults, repeat, note)
    (date(2027, 4, 10), ["maple-falls-library", "tin-cup-coffee"], 13.25, 2, 3, True,
     "Story time ran long. Good coffee."),
    (date(2027, 4, 17), ["prairie-nature-center", "front-street-stroll"], 18.00, 3, 3, True, "The turtles were a hit."),
    (date(2027, 4, 24), ["maple-falls-zoo", "second-story-books"], 16.40, 3, 2, True, ""),
    (date(2027, 5, 1), ["state-history-museum", "mill-district"], 31.00, 2, 2, False,
     "Too much reading for a three year old."),
    (date(2027, 5, 8), ["heritage-village"], 11.50, 3, 3, True, "Soda fountain. Enough said."),
]
TURNED_DOWN = [
    (date(2027, 4, 10), ["hills-discovery-center", "college-row-stroll"]),
    (date(2027, 4, 24), ["science-hall", "crossroads-roasters"]),
    (date(2027, 5, 8), ["paper-studio", "station-model-trains", "crossroads-roasters"]),
]
THIS_WEEK = [
    ("nap_safe", ["paper-studio", "station-model-trains", "crossroads-roasters"], False, [
        "Free art session and the model trains, both new to you.",
        "It counts as this month's out-of-town Saturday while the weather is mild.",
        "Home by 1:30 with the city grace, and the whole morning costs one coffee stop.",
    ]),
    ("nap_stretch", ["port-ashby-zoo", "sculpture-museum"], True, [
        "The big zoo is half price with your membership, which runs out this spring.",
        "A sculpture lawn for the kids while the grown-ups get the galleries.",
        "It is the month's one nap-stretch day, so it is worth spending on something big.",
    ]),
]


def demo_settings(settings: Settings, data_dir: Path) -> Settings:
    return dataclasses.replace(settings, data_dir=data_dir, auth="none", forecast="demo", demo=True,
                               scheduler=False, api_key="", ntfy_url="", daily_ntfy_url="", budget_file="",
                               maps_key="", reminder_topics={}, seed_file=str(SEED))


class DemoClock:
    def __init__(self, tz):
        self.tz = tz
        self.now = datetime(*DEMO_NOW, tzinfo=tz)

    def __call__(self) -> datetime:
        return self.now

    def at(self, day: date, hour: int = 7) -> None:
        self.now = datetime(day.year, day.month, day.day, hour, 0, tzinfo=self.tz)


def build(db: DB, settings: Settings) -> DemoClock:
    """Fill an empty database with the demo household and its history. Returns the pinned clock."""
    clock = DemoClock(settings.tz)
    if db.ideas():
        return clock
    load_seed(db, SEED)
    planner = Planner(db, settings, clock=clock)
    planner_user = next(u for u in db.users() if u["role"] == "planner")
    ids = {i["key"]: i["id"] for i in db.ideas()}

    def save(day: date, keys: list[str], kind: str = "nap_safe", lunch: bool = False, **kw) -> int:
        draft, problems = engine.build(planner.world(), day, "saturday", kind, [ids[k] for k in keys], lunch)
        if draft is None or problems:
            raise RuntimeError(f"demo plan for {day} does not pass the rules: {problems}")
        return planner.save_draft(draft, batch=secrets.token_hex(6), event_kind="weekly",
                                  user_id=planner_user["id"], **kw)

    turned = dict(TURNED_DOWN)
    for day, keys, spent, kids, adults, repeat, note in HISTORY:
        clock.at(day - timedelta(days=3))
        if day in turned:
            kind = "nap_stretch" if "hills-discovery-center" in turned[day] else "nap_safe"
            planner.turn_down(save(day, turned[day], kind, lunch=kind == "nap_stretch"), "too_far",
                              planner_user["id"])
        plan_id = save(day, keys)
        planner.decide(plan_id, planner_user["id"])
        for stop in db.plan(plan_id)["stops"]:
            planner.confirm_hours(stop["id"], True)
        clock.at(day - timedelta(days=2), 19)
        planner.discuss(plan_id, planner_user["id"])
        clock.at(day + timedelta(days=1), 9)
        planner.wrap_up(plan_id, actual_cost=spent, rating_kids=kids, rating_adults=adults, repeat=repeat,
                        note=note, user_id=planner_user["id"])

    clock.at(date(2027, 5, 9), 21)
    rules = planner.rules()
    learning.reflect(db, rules)
    learning.add_note(db, rules, "Coffee after the kid stop rates better than coffee before it", "claude",
                      evidence_count=3, first_seen="2027-04-10", last_seen="2027-05-01")
    learning.add_note(db, rules, "Museums with a lot of reading run short for the three year old", "claude",
                      evidence_count=1, first_seen="2027-05-01", last_seen="2027-05-01")
    learning.remember(db, rules, "Keep it close to home the Saturday after a work trip", planner_user["name"])

    db.insert("blackouts", date="2027-05-29", reason="Grandparents visiting", effect="no_out_of_town")
    db.add_idea(name="Touch-a-Truck at the fairgrounds", town="Cedar Bend", role="kids", category="event",
                cost=0, event_date="2027-05-22", status="inbox", source="discovered",
                url="https://example.com/touch-a-truck",
                notes="Free, 9 to noon. Fire engines, a digger and a school bus to climb on.")
    db.add_idea(name="Honeybee Bakehouse", town="Maple Falls", role="adults", category="bakery",
                status="inbox", source="discovered", url="https://example.com/honeybee",
                notes="New bakery two blocks from the library. Opens at 7:00.")

    for at, job, model, tokens_in, cached, out, searches, cost in [
        ("2027-05-05T06:00:21", "weekly_plan", "claude-sonnet-5-5", 18400, 41200, 2900, 0, 0.070),
        ("2027-05-05T07:42:10", "chat", "claude-sonnet-5-5", 3100, 30800, 1400, 0, 0.023),
        ("2027-05-09T21:00:12", "reflection", "claude-sonnet-5-5", 15200, 4100, 1500, 0, 0.046),
        ("2027-05-10T07:00:30", "discovery", "claude-haiku-5-5", 38800, 0, 2100, 5, 0.055),
        ("2027-05-12T06:00:19", "weekly_plan", "claude-sonnet-5-5", 17900, 42000, 3100, 0, 0.071),
        ("2027-05-08T16:05:02", "surprise", "claude-haiku-5-5", 9600, 0, 420, 0, 0.001),
    ]:
        db.add_usage(at=at, job=job, model=model, input_tokens=tokens_in, cache_read=cached,
                     output_tokens=out, searches=searches, cost=cost)

    clock.at(date(*DEMO_NOW[:3]), 6)
    saturday = planner.this_saturday()
    note = ("A mild, dry Saturday. One nearly free morning in the city, and one bigger day while the "
            "zoo membership still has a month left.")
    for kind, keys, lunch, reasons in THIS_WEEK:
        plan_id = save(saturday, keys, kind, lunch, source="claude", source_note=note)
        db.update("plans", plan_id, reasons=reasons)
    planner.set_notes(saturday, [])
    conversation = db.conversation(f"plan:{saturday.isoformat()}", planner_user["id"])
    db.add_message(conversation, "user", "Sam is back from a work trip Thursday night. Anything gentler?",
                   user_id=planner_user["id"])
    db.add_message(conversation, "assistant",
                   "The city morning is the gentle one: two short stops, coffee in hand by 11:45 and home "
                   "by 1:30. If that is still too much driving, say so and I will swap it for the library "
                   "and Tin Cup, which keeps you inside ten minutes of home.")
    db.insert("notifications", at="2027-05-12T11:00:21Z", kind="options",
              title="Options ready for Saturday May 15", body="Two options. Decide by Thursday evening.",
              url="/plan", dedupe=f"options:{saturday}")
    clock.now = datetime(*DEMO_NOW, tzinfo=settings.tz)
    today = clock.now.date()
    owner = planner_user["id"]
    db.save_entry(owner, 0, dict(person="Sam", topic="Interest", body="Wants to try a pottery class this summer.",
                                 pinned=True, saved="2027-05-09", remind=None, alert=False))
    db.save_entry(owner, 0, dict(person="Riley", topic="Follow up", body="Ask how the school garden is growing.",
                                 pinned=False, saved="2027-05-11", remind="2027-05-12T16:00", alert=False))
    db.save_entry(owner, 0, dict(person="Jo", topic="Gift", body="Make a little book of our favorite bird calls.",
                                 pinned=False, saved="2027-05-08", remind=None, alert=False))
    db.book_time(owner, 0, [
        dict(kind="Creative", title="Studio evening", day="2027-05-12", at="18:00", until="20:00",
             coverage="I’ve got it", helper="", detail="Take care of dinner and bedtime.", alert=False),
        dict(kind="Date", title="Jazz in the park", day="2027-05-14", at="17:30", until="19:30",
             coverage="Needed", helper="Sitter", detail="Pack a picnic and two blankets.", alert=False),
        dict(kind="Child", title="Library with Riley", day="2027-05-16", at="10:00", until="11:00",
             coverage="Not needed", helper="", detail="", alert=False),
    ])
    db.add_daily_item(owner, "Unload the dishwasher", "Chore", today, daily=True)
    db.add_daily_item(owner, "Ask how the presentation went", "Reminder", today)
    db.add_daily_item(owner, "Read together before bed", "Family", today, daily=True)
    db.add_daily_item(owner, "Return the library books", "Reminder", today + timedelta(days=2))
    db.import_routines(owner, [
        dict(title="Water the herbs", detail="Check the basil and mint on the windowsill.", starts=today.isoformat(),
             cycle="weekly", at="08:30", mine=True, minutes=10),
        dict(title="Set out the recycling", detail="Include the boxes in the garage.", starts="2027-05-13",
             cycle="fortnightly", at="18:00", mine=True, minutes=15),
        dict(title="Change the sheets", detail="", starts="2027-05-14", cycle="weekly", at="17:00",
             mine=False, minutes=20),
        dict(title="Community garden", detail="Bring gloves.", starts="2027-05-22", cycle="monthly", at="09:00",
             mine=True, minutes=0),
    ])
    return clock
