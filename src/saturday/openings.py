"""Ephemeral suggestions. Recompute when opened, save only through the normal form."""
from datetime import timedelta

from . import care, family
from .plans import clock_label

OPTIONS = {
    "Creative": ((1, 3, 6), "19:00", "21:00", "A creative evening",
                 "Take bedtime and cleanup from seven. Let her decide how to use the time."),
    "Date": ((3, 1, 5), "18:00", "20:30", "A date out",
             "Ask about childcare first. Choose a walk or a place she loves and handle the details."),
    "Solo": ((5,), "08:00", "11:00", "A morning to herself",
             "Handle wake-up, breakfast and the kids through eleven. Leave the morning open for her."),
    "Child": ((6, 1, 3, 5), "15:30", "16:00", "A little one-on-one time",
              "Put the phone away. Let one child choose what to play and take turns next time."),
}


def proposals(db, settings, owner, now, context):
    if not care.enabled(settings, owner) or not context or "events" in context.get("missing", []):
        return []
    today = now.date()
    week = today - timedelta(days=today.weekday())
    days = {d["day"]: d["events"] for d in context.get("days", [])}
    blocked = {b["date"] for b in db.blackouts(str(today))}
    bookings = db.family_time(owner, min(week, today.replace(day=1)), today + timedelta(days=6))
    busy = [(b["day"], b["at"], b["until"]) for b in bookings]
    candidates = []
    for kind, (order, at, until, title, detail) in OPTIONS.items():
        for day in sorted(days, key=lambda d: (d < today, d >= week + timedelta(days=7),
                                                order.index(d.weekday()) if d.weekday() in order else 9)):
            if (day.weekday() not in order or str(day) in blocked or day < today
                    or day > today + timedelta(days=6)
                    or (day == today and (kind == "Date" or now.strftime("%H:%M") >= at))):
                continue
            span = day - timedelta(days=day.weekday())
            if any(b["kind"] == kind and (
                    (b["day"][:7] == str(day)[:7]) if kind == "Solo" else
                    str(span) <= b["day"] < str(span + timedelta(days=7))) for b in bookings):
                continue
            start, stop = family.minute(at) - 20, family.minute(until) + 20
            for event in days[day]:
                left, _, right = event["when"].partition(" to ")
                if not right or left >= right or (family.minute(left) < stop and family.minute(right) > start):
                    break
            else:
                candidates.append(dict(kind=kind, day=str(day), at=at, until=until, title=title, detail=detail,
                                       label=f"{day:%a, %b} {day.day} · {clock_label(family.minute(at))}",
                                       helper="", alternate="", coverage="Needed" if kind == "Date" else "I’ve got it",
                                       id=0, alert=False, repeat="once"))
    results = {}
    for row in family.conflicts(db, candidates):
        day, at, until = row["day"], row["at"], row["until"]
        if row["clash"] or row["kind"] in results or any(
                d == day and family.minute(a) < family.minute(until) + 20
                and family.minute(b) > family.minute(at) - 20 for d, a, b in busy):
            continue
        if row["kind"] == "Date":
            helpers = [s.strip()[:60] for s in settings.date_helpers.split("|") if s.strip()]
            if helpers:
                index = family.valid_day(day).toordinal() - 1
                row["helper"] = helpers[(index // 7) % len(helpers)]
                if len(helpers) > 1:
                    row["alternate"] = helpers[(index // 7 + 1) % len(helpers)]
        results[row["kind"]] = row
        busy.append((day, at, until))
    return list(results.values())
