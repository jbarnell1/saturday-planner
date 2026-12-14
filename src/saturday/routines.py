"""Private, calendar-based routines. Nothing is written to outing memory or model context."""

from __future__ import annotations

import json
import re
from calendar import monthrange
from datetime import date, datetime, time, timedelta

from .db import DB

CYCLES = {
    "daily": "Daily",
    "weekly": "Weekly",
    "fortnightly": "Every other week",
    "interval": "Every few days",
    "monthday": "Monthly by date",
    "monthly": "Monthly by weekday",
    "yearly": "Yearly",
}
ORDINALS = ("First", "Second", "Third", "Fourth", "Last")


def interval_days(cycle: str) -> int | None:
    """Keep the interval in the existing cycle field so imports and alerts use the same rule."""
    match = re.fullmatch(r"days:([1-9][0-9]{0,2})", cycle)
    if match and 2 <= int(match[1]) <= 365:
        return int(match[1])
    return None


def validate(row: dict) -> dict:
    """One schema for files and forms. Imports never turn on notifications."""
    allowed = {"title", "detail", "starts", "cycle", "at", "mine", "minutes"}
    if not isinstance(row, dict) or row.keys() - allowed:
        raise ValueError("Unexpected fields in a routine.")
    for key in ("title", "detail", "starts", "cycle", "at"):
        if not isinstance(row.get(key, ""), str):
            raise ValueError("Use text for titles, details, dates, times and repeats.")
    title = row.get("title", "").strip()
    detail = row.get("detail", "").strip()
    if not title or len(title) > 90 or len(detail) > 360:
        raise ValueError("Use a title up to 90 characters and details up to 360 characters.")
    try:
        starts = date.fromisoformat(row.get("starts", ""))
        at = row.get("at", "")
        if (at and at != time.fromisoformat(at).strftime("%H:%M")) or row["starts"] != starts.isoformat():
            raise ValueError
    except ValueError as exc:
        raise ValueError("Set a start date (YYYY-MM-DD). Use HH:MM for local time or leave it blank.") from exc
    cycle = row.get("cycle", "")
    if cycle == "interval" or cycle.startswith("days:"):
        if interval_days(cycle) is None:
            raise ValueError("Choose an interval between 2 and 365 days.")
    elif cycle not in CYCLES:
        raise ValueError("Choose a repeat pattern.")
    mine = row.get("mine", True)
    minutes = row.get("minutes", 0)
    if not isinstance(mine, bool) or type(minutes) is not int or not 0 <= minutes <= 1440:
        raise ValueError("Use true or false for mine and 0 to 1440 whole minutes.")
    return dict(title=title, detail=detail, starts=starts.isoformat(), at=at, cycle=cycle,
                mine=mine, minutes=minutes)


def parse_file(data: bytes) -> list[dict]:
    if len(data) > 65536:
        raise ValueError("Use a JSON file up to 64 KB.")
    try:
        rows = json.loads(data)
    except (ValueError, RecursionError) as exc:
        raise ValueError("Choose a valid routines JSON file.") from exc
    if not isinstance(rows, list) or not 1 <= len(rows) <= 100:
        raise ValueError("Provide a list of 1 to 100 routines.")
    return [validate(row) for row in rows]


def occurs(row: dict, day: date) -> bool:
    start = date.fromisoformat(row["starts"])
    if day < start:
        return False
    cycle = row["cycle"]
    if cycle == "daily":
        return True
    if cycle.startswith("days:"):
        interval = interval_days(cycle)
        return interval is not None and (day - start).days % interval == 0
    if cycle == "monthday":
        return day.day == min(start.day, monthrange(day.year, day.month)[1])
    if cycle == "yearly":
        # Feb 29 falls on the final day of February in shorter years.
        return (day.month, day.day) == (start.month, start.day) or (
            (start.month, start.day) == (2, 29) and day.month == 2 and (day + timedelta(days=1)).month == 3)
    if start.weekday() != day.weekday():
        return False
    if cycle == "monthly":
        if start.day > 28:
            return (day + timedelta(days=7)).month != day.month
        return (start.day - 1) // 7 == (day.day - 1) // 7
    return cycle == "weekly" or (cycle == "fortnightly" and (day - start).days % 14 == 0)


def label(row: dict) -> str:
    day = date.fromisoformat(row["starts"])
    if n := interval_days(row["cycle"]):
        return f"Every {n} days from {day:%b} {day.day}, {day.year}"
    if row["cycle"] == "monthday":
        return f"Monthly on day {day.day}" + (" or the last day" if day.day > 28 else "")
    if row["cycle"] == "monthly":
        return f"{ORDINALS[(day.day - 1) // 7]} {day:%A} of the month"
    if row["cycle"] == "yearly":
        return f"Yearly on {day:%b} {day.day}"
    if row["cycle"] == "daily":
        return "Daily"
    return ("Every other " if row["cycle"] == "fortnightly" else "Every ") + day.strftime("%A")


def agenda(rows: list[dict], today: date) -> dict:
    """A rolling week. Estimates cover only inventoried work."""
    days = []
    mine = total = 0
    for i in range(7):
        day = today + timedelta(days=i)
        owned = []
        for row in rows:
            if occurs(row, day):
                total += row["minutes"]
                if row["mine"]:
                    mine += row["minutes"]
                    owned.append(row)
        days.append({"day": day, "rows": owned})
    return {"days": days, "mine": mine, "total": total}


def due_by_owner(db: DB, now: datetime) -> set[tuple[int, str]]:
    if not 6 <= now.hour < 22:
        return set()
    earliest = max(now - timedelta(minutes=9), now.replace(hour=6, minute=0))
    rows = db.routine_alerts(now.date(), earliest.strftime("%H:%M"), now.strftime("%H:%M"))
    private = db.personal_alerts(now.date(), earliest.strftime("%H:%M"), now.strftime("%H:%M"))
    return {(row["owner"], row["at"]) for row in private + rows if "cycle" not in row or occurs(row, now.date())}


def due_alerts(db: DB, now: datetime) -> list[str]:
    return sorted({at for _, at in due_by_owner(db, now)})
