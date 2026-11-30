"""An ICS feed of discussed plans, so the family calendar can subscribe."""

from __future__ import annotations

import secrets
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from .db import DB
from .plans import clock_label


def feed_token(db: DB) -> str:
    token = db.meta("ics_token")
    if not token:
        token = secrets.token_urlsafe(24)
        db.set_meta("ics_token", token)
    return token


def _escape(text: str) -> str:
    return (text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\r", "")
            .replace("\n", "\\n"))


def _fold(line: str) -> str:
    """Lines longer than 75 bytes are folded, as RFC 5545 asks."""
    out, raw = [], line.encode("utf-8")
    while len(raw) > 75:
        cut = 75
        while cut > 0 and (raw[cut] & 0xC0) == 0x80:
            cut -= 1
        out.append(raw[:cut].decode("utf-8"))
        raw = b" " + raw[cut:]
    out.append(raw.decode("utf-8"))
    return "\r\n".join(out)


def _stamp(day: date, minutes: int, tz: ZoneInfo) -> str:
    local = datetime.combine(day, datetime.min.time(), tz) + timedelta(minutes=minutes)
    return local.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def build_feed(db: DB, tz: ZoneInfo, name: str = "Saturday Planner") -> str:
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//saturday-planner//EN", "CALSCALE:GREGORIAN",
             f"X-WR-CALNAME:{_escape(name)}"]
    for plan in db.plans("status IN ('discussed', 'done')"):
        if not plan["stops"]:
            continue
        day = date.fromisoformat(plan["date"])
        stops = plan["stops"]
        body = [f"Leave {clock_label(plan['leave'])}"]
        for stop in stops:
            where = f" ({stop['address'] or stop['town']})" if stop["address"] or stop["town"] else ""
            body.append(f"{clock_label(stop['arrive'])} {stop['name']}{where}")
        body.append(f"Home by {clock_label(plan['home'])}")
        if plan["packing"]:
            body.append("Pack: " + ", ".join(plan["packing"]))
        stamp = (plan["discussed_at"] or plan["created_at"]).replace("-", "").replace(":", "")
        lines += [
            "BEGIN:VEVENT",
            f"UID:plan-{plan['id']}@saturday-planner",
            f"DTSTAMP:{stamp}",
            f"DTSTART:{_stamp(day, plan['leave'], tz)}",
            f"DTEND:{_stamp(day, plan['home'], tz)}",
            _fold("SUMMARY:" + _escape("Outing: " + " + ".join(s["name"] for s in stops))),
            _fold("LOCATION:" + _escape(stops[0]["address"] or stops[0]["town"])),
            _fold("DESCRIPTION:" + _escape("\n".join(body))),
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"
