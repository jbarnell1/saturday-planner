"""Personal planning. Private text stays out of the outing world, language model and ntfy."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

from . import daily, routines
from .db import DB, MOMENT_TOPIC
from .plans import clock_label

TOPICS = {
    "Remember": "Ask about this the next time you have a quiet moment.",
    "Follow up": "Ask how it went. Listen first, then ask if they’d like help.",
    "Gift": "Use this detail to choose a small surprise. A handmade version counts.",
    "Appreciation": "Name the moment you noticed and why it mattered to you.",
    "Interest": "Offer time for this interest. Let them choose what to do with it.",
    "Prayer": "Pray about this, then ask whether anything has changed.",
    "Promise": "Choose the next step and take care of it before someone has to ask.",
    "Weekly review": "Look back at what made last week easier. Keep one change.",
}
KINDS = {
    "Date": "Time together",
    "Solo": "Time to recharge",
    "Creative": "Creative time",
    "Child": "One-on-one",
    "Family": "Family outing",
    "Friends": "Friends & community",
}
COVERAGE = ("Not needed", "I’ve got it", "Needed", "Confirmed")
REPEATS = {
    "once": "Just once",
    "weekly": "Four weeks",
    "fortnightly": "Four alternating weeks",
    "monthly": "Three months, same weekday",
}
MOMENTS = ("A busy morning", "Five quiet minutes", "A hard day", "A little celebration", "Time to reconnect")
# Starting points only. They are unclaimed until someone chooses ownership.
INVENTORY = (
    (
        "Clear and clean the kitchen",
        "Put away loose items, finish dishes, clean counters and sink.",
        "daily",
    ),
    ("Take a load from start to finish", "Wash, dry, fold, put away and check supplies.", "weekly"),
    ("Reset the bathroom", "Clear surfaces, clean fixtures, change towels and restock.", "weekly"),
    ("Plan meals and shop", "Check supplies, plan meals, shop and put groceries away.", "weekly"),
    ("Check outdoor spaces", "Clear paths, put equipment away and note repairs.", "weekly"),
    ("Look ahead together", "Check pickups, appointments, supplies and who owns the next steps.", "weekly"),
    ("Check clothes and supplies", "Sort outgrown things and plan replacements.", "monthly"),
    ("Review annual maintenance", "Check what needs service and arrange the next visit.", "yearly"),
)


def inventory(day: date) -> list[dict]:
    return [
        routines.validate(
            dict(title=title, detail=detail, starts=day.isoformat(), at="09:00", cycle=cycle, minutes=0, mine=False)
        )
        for title, detail, cycle in INVENTORY
    ]


def clean(value: str, limit: int, required: bool = False) -> str:
    text = value.strip()
    if len(text) > limit or (required and not text):
        raise ValueError("Check the required fields and text lengths.")
    return text


def local_time(value: str, alert: bool = False) -> str:
    try:
        parsed = time.fromisoformat(value)
        if parsed.strftime("%H:%M") != value:
            raise ValueError
    except ValueError as exc:
        raise ValueError("Enter a local time.") from exc
    if alert and not "06:00" <= value < "22:00":
        raise ValueError("Choose an alert time between 6 AM and 9:59 PM.")
    return value


def valid_day(raw: str) -> date:
    try:
        day = date.fromisoformat(raw)
        if day.year > 9998:
            raise ValueError
        return day
    except ValueError as exc:
        raise ValueError("Choose a valid date.") from exc


def note(now: datetime, person: str, topic: str, body: str, pinned: bool, day: str, at: str, alert: bool) -> dict:
    if topic == MOMENT_TOPIC:
        if pinned or day or alert:
            raise ValueError("Little moments stay in your notebook without pins or reminders.")
    elif topic not in TOPICS or (alert and not day):
        raise ValueError("Choose a note type and a reminder date for alerts.")
    remind = f"{valid_day(day)}T{local_time(at, alert)}" if day else None
    return dict(
        person=clean(person, 60),
        topic=topic,
        body=clean(body, 2000, True),
        pinned=pinned,
        remind=remind,
        alert=alert,
        saved=now.date().isoformat(),
    )


def reminders(entries: list[dict], day: date) -> list[dict]:
    return sorted(
        (n for n in entries if n["remind"] and not n["checked"] and n["remind"][:10] <= day.isoformat()),
        key=lambda n: n["remind"],
    )


def blocks(
    *,
    kind: str,
    title: str,
    day: str,
    at: str,
    until: str,
    coverage: str,
    helper: str,
    alternate: str,
    detail: str,
    alert: bool,
    repeat: str,
) -> list[dict]:
    first = valid_day(day)
    if kind not in KINDS or coverage not in COVERAGE or repeat not in REPEATS:
        raise ValueError("Choose the time, repeat and childcare options.")
    if local_time(at, alert) >= local_time(until):
        raise ValueError("End time must be after start time on the same day.")
    days = [first]
    if repeat != "once":
        rule = dict(starts=first.isoformat(), cycle=repeat)
        for offset in range(1, 100):
            target = first + timedelta(days=offset)
            if routines.occurs(rule, target):
                days.append(target)
            if len(days) == (3 if repeat == "monthly" else 4):
                break
    helpers = (clean(helper, 60), clean(alternate, 60) or clean(helper, 60))
    return [
        dict(
            kind=kind,
            title=clean(title, 100, True),
            day=day.isoformat(),
            at=at,
            until=until,
            coverage="Needed" if i and coverage == "Confirmed" else coverage,
            helper=helpers[i % 2] if coverage in ("Confirmed", "Needed") else "",
            detail=clean(detail, 500),
            alert=alert,
        )
        for i, day in enumerate(days)
    ]


def conflicts(db: DB, rows: list[dict]) -> list[dict]:
    """Flag overlap without changing a family outing or exposing a private block."""
    if rows:
        plans = db.plans(
            "date BETWEEN ? AND ? AND status IN ('decided','discussed')",
            [min(b["day"] for b in rows), max(b["day"] for b in rows)],
        )
        for row in rows:
            row["clash"] = any(
                p["date"] == row["day"] and p["leave"] < minute(row["until"]) and p["home"] > minute(row["at"])
                for p in plans
            )
    return rows


def minute(at: str) -> int:
    return int(at[:2]) * 60 + int(at[3:])


def departure(db: DB, owner: int, plan: dict | None) -> dict | None:
    if not plan or plan["status"] not in ("decided", "discussed"):
        return None
    leave = plan["leave"]
    items = [
        (60, "Get everyone up and dressed"),
        (35, "Finish breakfast and fill water bottles"),
        (20, "Check bags and pack snacks"),
        (10, "Shoes, bathroom and keys"),
    ]
    items.extend((20, text) for text in dict.fromkeys(plan["packing"]))
    packed = db.packed(owner, plan["id"])
    steps = [
        dict(label=text, at=clock_label(max(0, leave - offset)), done=text in packed)
        for offset, text in sorted(items, key=lambda item: -item[0])
    ]
    return dict(leave=clock_label(leave), steps=steps, plan_id=plan["id"])


def budget(path: str, now: datetime, purpose: str, target: date) -> dict:
    """Read an optional aggregate export. Reject missing, stale, ambiguous or out-of-period amounts."""
    if not path:
        return {}
    try:
        with Path(path).open("rb") as stream:
            raw = stream.read(65537)
        if len(raw) > 65536:
            raise ValueError
        payload = json.loads(raw)
        rows = payload if isinstance(payload, list) else [payload]
        [row] = [r for r in rows if r.get("purpose") == purpose]
        as_of = datetime.fromisoformat(row["as_of"])
        cents = row["available_minor"]
        if (
            row["currency"] != "USD"
            or type(cents) is not int
            or abs(cents) > 10**12
            or not as_of.tzinfo
            or not timedelta() <= now.astimezone(UTC) - as_of.astimezone(UTC) < timedelta(days=1)
            or not valid_day(row["period_start"]) <= target < valid_day(row["period_end_exclusive"])
        ):
            raise ValueError
        return dict(available=cents / 100, updated=as_of.astimezone(now.tzinfo).strftime("%b %d, %H:%M"))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError, OverflowError):
        return {"unavailable": True}


# Only offer things someone could do in a short gap, even if the model is unavailable.
QUICK = {
    ("Time", "partner"): (
        ("Ask about today", "Put the phone down. Ask what would make today easier and listen to the answer."),
        ("One small memory", "Recall the first time you laughed together. Ask what they remember about it."),
        ("A moment outside", "Invite your partner to step outside together for two minutes of fresh air."),
    ),
    ("Time", "kids"): (
        ("Their favorite detail", "Ask a child to show you one tiny thing they love about a favorite toy."),
        ("A one-minute story", "Give a child the opening line of a silly story. Let them invent the ending."),
    ),
    ("Gifts", "partner"): daily.IDEAS["Gifts"]["partner"][1:],
    ("Gifts", "kids"): (
        daily.IDEAS["Gifts"]["kids"][1],
        ("A pocket picture", "Draw a tiny picture of the two of you together and give it to your child."),
    ),
    ("Kindness", "partner"): daily.IDEAS["Kindness"]["partner"][2:],
}


def suggestions(gesture: str, audience: str, moment: str, day: date) -> list[tuple[str, str]]:
    """Build eligible options locally. Private notes and balances never enter this list."""
    if gesture not in daily.IDEAS or audience not in daily.IDEAS[gesture] or moment not in MOMENTS:
        raise ValueError("Choose a gesture, a person and a moment.")
    ideas = daily.IDEAS[gesture][audience]
    if moment in ("A busy morning", "Five quiet minutes"):
        ideas = QUICK.get((gesture, audience), ideas)
    choices = list(ideas)
    offset = (day.toordinal() + MOMENTS.index(moment)) % len(choices)
    return choices[offset:] + choices[:offset]
