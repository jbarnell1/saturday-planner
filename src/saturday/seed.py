"""Load a seed file: towns, ideas, memberships, equipment, house-rule overrides and people.

The public repository ships an invented household (seeds/demo.yaml). A real household keeps
its own file outside the repository and points SAT_SEED_FILE at it. Loading is safe to repeat:
existing ideas are left alone unless update=True.
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path
from typing import Any

import yaml

from . import auth, rules
from .db import DB, slug

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
_SPAN = re.compile(r"^(\d{1,2})(?::(\d{2}))?\s*-\s*(\d{1,2})(?::(\d{2}))?$")


def parse_hours(value: Any) -> dict | None:
    """'daily 09:00-17:00', 'Tue-Sat 9-17', 'Mon-Fri 9-20; Sat 9-18; Sun closed', or a dict.

    Days that are not named are closed, unless 'daily' sets the default. None means nobody has
    checked the hours yet.
    """
    if value is None or value == "":
        return None
    if isinstance(value, dict):
        return {str(k).lower(): v for k, v in value.items()}
    out: dict[str, list[str] | None] = {}
    for part in str(value).split(";"):
        part = part.strip()
        if not part:
            continue
        days_text, _, span_text = part.partition(" ")
        span_text = span_text.strip().lower()
        if span_text in {"closed", ""}:
            span = None
        else:
            m = _SPAN.match(span_text)
            if not m:
                raise ValueError(f"cannot read hours: {part!r}")
            span = [f"{int(m.group(1)):02d}:{m.group(2) or '00'}", f"{int(m.group(3)):02d}:{m.group(4) or '00'}"]
        days_text = days_text.lower()
        if days_text == "daily":
            out["default"] = span
            continue
        for chunk in days_text.split(","):
            first, _, last = chunk.partition("-")
            first, last = first[:3], (last or first)[:3]
            if first not in DAYS or last not in DAYS:
                raise ValueError(f"cannot read days: {part!r}")
            i = DAYS.index(first)
            while True:
                out[DAYS[i]] = span
                if DAYS[i] == last:
                    break
                i = (i + 1) % 7
    if "default" not in out:
        out["default"] = None
    return out


def _months(value: Any) -> str:
    if not value:
        return ""
    return ",".join(str(int(m)) for m in value)


def _date(value: Any) -> str | None:
    if value in (None, ""):
        return None
    if isinstance(value, date):
        return value.isoformat()
    return date.fromisoformat(str(value)).isoformat()


def idea_fields(row: dict, db: DB) -> dict:
    season = row.get("season") or [None, None]
    cost = row.get("cost")
    return {
        "key": row.get("key") or slug(row["name"]),
        "name": row["name"],
        "town": row.get("town", ""),
        "area": row.get("area", "") or "",
        "address": row.get("address", "") or "",
        "drive": row.get("drive"),
        "role": row.get("role", "kids"),
        "category": row.get("category", "") or "",
        "cost": None if cost is None else float(cost),
        "cost_notes": row.get("cost_notes", "") or "",
        "equipment": row.get("equipment", "") or "",
        "equipment_mode": row.get("equipment_mode", "") or "",
        "setting": row.get("setting", "indoor"),
        "months": _months(row.get("months")),
        "season_start": season[0],
        "season_end": season[1],
        "event_date": _date(row.get("event_date")),
        "hours": parse_hours(row.get("hours")),
        "minutes": int(row.get("minutes", 90)),
        "url": row.get("url", "") or "",
        "status": row.get("status", "active"),
        "source": row.get("source", "seed"),
        "verified_on": _date(row.get("verified")),
        "favorite": bool(row.get("favorite", False)),
        "notes": row.get("notes", "") or "",
    }


def load_seed(db: DB, path: Path | str, *, update: bool = False) -> dict[str, int]:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    counts = {"settings": 0, "users": 0, "towns": 0, "ideas": 0, "equipment": 0, "passes": 0,
              "pairings": 0, "blackouts": 0, "visits": 0}

    for key, value in (data.get("settings") or {}).items():
        if key not in rules.BY_KEY:
            raise ValueError(f"unknown setting in seed: {key}")
        if update or key not in db.settings():
            db.set_setting(key, rules.coerce(rules.BY_KEY[key], value))
            counts["settings"] += 1

    for user in data.get("users") or []:
        password = user.get("password")
        db.upsert_user(user["name"], user.get("role", "household"), user.get("identity"),
                       auth.hash_password(password) if password else None)
        counts["users"] += 1

    for town in data.get("towns") or []:
        db.upsert_town(town["name"], town.get("region"), town.get("drive"), town.get("lat"), town.get("lon"))
        counts["towns"] += 1

    for gear in data.get("equipment") or []:
        fields = {
            "name": gear["name"], "modes": gear.get("modes", []), "months": _months(gear.get("months")),
            "min_feels_like": gear.get("min_feels_like"), "max_wind": gear.get("max_wind"),
            "dry": bool(gear.get("dry", False)), "no_storms": bool(gear.get("no_storms", False)),
            "travels": bool(gear.get("travels", False)), "owned": bool(gear.get("owned", True)),
            "packing": gear.get("packing", []), "notes": gear.get("notes", "") or "",
        }
        found = db.one("SELECT id FROM equipment WHERE key = ?", [gear["key"]])
        if found and update:
            db.update("equipment", found["id"], **fields)
        elif not found:
            db.insert("equipment", key=gear["key"], **fields)
            counts["equipment"] += 1

    ids: dict[str, int] = {}
    for row in data.get("ideas") or []:
        fields = idea_fields(row, db)
        found = db.idea_by_key(fields["key"])
        if found:
            ids[fields["key"]] = found["id"]
            if update:
                db.update_idea(found["id"], **{k: v for k, v in fields.items() if k != "key"})
        else:
            ids[fields["key"]] = db.add_idea(**fields)
            counts["ideas"] += 1
        for visited in row.get("visited") or []:
            db.add_visit(ids[fields["key"]], _date(visited), source="seed")
            counts["visits"] += 1

    def idea_id(key: str) -> int:
        if key in ids:
            return ids[key]
        found = db.idea_by_key(key)
        if not found:
            raise ValueError(f"seed refers to an idea that is not in it: {key}")
        return found["id"]

    for entry in data.get("passes") or []:
        fields = {
            "name": entry["name"], "kind": entry.get("kind", "membership"),
            "people": entry.get("people", "") or "", "start_date": _date(entry.get("start")),
            "expiry_date": _date(entry.get("expiry")), "held": bool(entry.get("held", True)),
            "cost": entry.get("cost"), "notes": entry.get("notes", "") or "",
        }
        found = db.one("SELECT id FROM passes WHERE key = ?", [entry["key"]])
        if found and not update:
            continue
        if found:
            db.update("passes", found["id"], **fields)
            pass_id = found["id"]
            db.run("DELETE FROM pass_ideas WHERE pass_id = ?", [pass_id])
        else:
            pass_id = db.insert("passes", key=entry["key"], **fields)
            counts["passes"] += 1
        for cover in entry.get("covers") or []:
            db.insert("pass_ideas", pass_id=pass_id, idea_id=idea_id(cover["idea"]),
                      coverage=cover.get("coverage", "free"), price=cover.get("price"),
                      visits_allowed=cover.get("visits"),
                      dates=[_date(d) for d in cover.get("dates") or []])

    if data.get("pairings") and (update or not db.pairings()):
        db.run("DELETE FROM pairings")
        for pairing in data["pairings"]:
            db.insert("pairings", name=pairing["name"], idea_ids=[idea_id(k) for k in pairing["ideas"]],
                      note=pairing.get("note", "") or "")
            counts["pairings"] += 1

    for blackout in data.get("blackouts") or []:
        day = _date(blackout["date"])
        effect = blackout.get("effect", "no_outing")
        if not db.value("SELECT 1 FROM blackouts WHERE date = ? AND effect = ?", [day, effect]):
            db.insert("blackouts", date=day, reason=blackout.get("reason", "") or "", effect=effect)
            counts["blackouts"] += 1

    db.set_meta("seeded", Path(path).name)
    return counts
