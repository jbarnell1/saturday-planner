"""Optional personal snapshot. No remote requests, shared data or model access."""

from __future__ import annotations

import json
from datetime import UTC, datetime, time, timedelta
from pathlib import Path

from .config import Settings


def _text(value: str) -> str:
    if not isinstance(value, str) or len(value) > 360:
        raise ValueError
    return value.strip()


def _time(value: str) -> str:
    if time.fromisoformat(value).strftime("%H:%M") != value:
        raise ValueError
    return value


def _event(row: dict) -> dict:
    name = _text(row.get("title", "")) or "Calendar event"
    if row["all_day"] is True:
        return {"title": name, "when": "All day"}
    start = _time(row["start"])
    end = "24:00" if row["end"] == "24:00" else _time(row["end"])
    return {"title": name, "when": f"{start} to {end}"}


def read(settings: Settings, owner: int, now: datetime) -> dict | None:
    if (not settings.context_file or settings.demo or settings.auth == "none"
            or settings.context_owner != str(owner)):
        return None
    try:
        with Path(settings.context_file).open("rb") as stream:
            raw = stream.read(131073)
        if len(raw) > 131072:
            raise ValueError
        data = json.loads(raw)
        stamp = datetime.fromisoformat(data["as_of"])
        if not stamp.tzinfo or data["zone"] != settings.tz_name:
            raise ValueError
        age = now.astimezone(UTC) - stamp.astimezone(UTC)
        if not timedelta() <= age < timedelta(hours=6):
            raise ValueError
        today = now.astimezone(settings.tz).date()
        missing = set(data.get("missing", []))
        if not missing <= {"meals", "events", "groceries"}:
            raise ValueError
        days = []
        for offset in range(7):
            day = today + timedelta(days=offset)
            source = data["days"].get(day.isoformat())
            if source is None:
                if offset == 0:
                    raise ValueError
                break
            meals = [] if "meals" in missing else [
                {"slot": _text(m["slot"]), "title": _text(m.get("title", "")) or "Meal planned"}
                for m in source["meals"]]
            events = [] if "events" in missing else [_event(e) for e in source["events"]]
            days.append(dict(day=day, meals=meals, events=events, tip=_text(source.get("tip", ""))))
        groceries = None if "groceries" in missing else data["groceries"]
        items = data.get("items", []) if groceries is not None else []
        if groceries is not None and (type(groceries) is not int or groceries < 0):
            raise ValueError
        if not isinstance(items, list) or len(items) > (groceries or 0):
            raise ValueError
        return dict(days=days, groceries=groceries, shopping=[_text(item) for item in items],
                    missing=sorted(missing), updated=stamp.astimezone(settings.tz).strftime("%b %d, %H:%M"))
    except (OSError, ValueError, TypeError, AttributeError, KeyError, OverflowError, RecursionError):
        return {"unavailable": True}
