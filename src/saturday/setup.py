"""First-run setup: the questions a household answers once, so the planner has a home base,
drive times, a family, and the things it owns.

Everything here is also editable under Settings. This module is the guided path through it,
and the one place that turns "we live in Maple Falls" into coordinates and drive times.
"""

from __future__ import annotations

from datetime import date

from . import rules as rules_mod
from .config import Settings
from .db import DB, slug
from .geo import Geo, GeoError, padded
from .rules import Rules

EQUIPMENT_PRESETS = {
    "bikes": {
        "name": "Bikes", "months": "3,4,5,6,7,8,9,10,11", "min_feels_like": 50, "max_wind": 20, "dry": True,
        "no_storms": False, "packing": ["Helmets"],
        "notes": "Dry days from March to November, feels like 50 or more, wind under 20 mph.",
    },
    "kayaks": {
        "name": "Kayaks", "months": "6,7,8,9", "min_feels_like": 75, "max_wind": 10, "dry": False,
        "no_storms": True, "packing": ["Life jackets for the children"],
        "notes": "Flat water, June to September, feels like 75 or more, no storms forecast.",
    },
    "sleds": {
        "name": "Sleds", "months": "12,1,2", "min_feels_like": 15, "max_wind": 20, "dry": False,
        "no_storms": True, "packing": ["Snow clothes", "A change of gloves"],
        "notes": "Winter only. The planner cannot see snow on the ground, so check before you go.",
    },
    "wagon": {
        "name": "Wagon or stroller", "months": "", "min_feels_like": None, "max_wind": None, "dry": False,
        "no_storms": False, "packing": [], "notes": "For long walks with small legs.",
    },
}


class SetupError(Exception):
    """Something the person asked for that could not be done. The message is shown as is."""


def set_family(db: DB, people: list[dict]) -> int:
    """Save first names, roles and birth months. That is all Claude is ever told about anyone."""
    family = []
    for person in people:
        name = str(person.get("name", "")).strip()[:40]
        if not name:
            continue
        entry = {"name": name, "role": "child" if person.get("role") == "child" else "adult"}
        born = str(person.get("born", "")).strip()
        if entry["role"] == "child" and born:
            try:
                entry["born"] = date.fromisoformat(born if len(born) > 7 else born + "-01").isoformat()
            except ValueError as exc:
                raise SetupError(f"{name}: that birth month is not a date.") from exc
        family.append(entry)
    if not family:
        raise SetupError("Add at least one person.")
    db.set_setting("family", family)
    return len(family)


def typed(town: dict) -> bool:
    """Does this town have a drive time a person gave it (in Settings or in a seed file)?"""
    return town["drive"] is not None and town["drive_source"] != "computed"


def recompute_drives(db: DB, geo: Geo, rules: Rules, *, replace: bool = False) -> dict:
    """Work out the drive from home to every town that has coordinates and no drive time of its
    own yet, or one that was worked out before. A drive time a person typed is kept unless
    `replace` says otherwise. Returns how many were updated, how many typed ones were kept, and
    which towns have no coordinates yet."""
    if rules.home_lat is None or rules.home_lon is None:
        raise SetupError("Set the home town first.")
    located = [t for t in db.towns() if t["lat"] is not None and t["lon"] is not None]
    towns = [t for t in located if replace or not typed(t)]
    missing = [t["name"] for t in db.towns() if t["lat"] is None or t["lon"] is None]
    kept = len(located) - len(towns)
    if not towns:
        return {"updated": 0, "missing": missing, "kept": kept}
    try:
        minutes = geo.drive_minutes((rules.home_lat, rules.home_lon), [(t["lat"], t["lon"]) for t in towns])
    except GeoError as exc:
        raise SetupError(str(exc)) from exc
    updated = 0
    for town, raw in zip(towns, minutes, strict=True):
        drive = padded(raw, rules.drive_padding_percent, rules.min_drive_minutes)
        if drive is not None:
            db.upsert_town(town["name"], drive=drive, drive_source="computed")
            updated += 1
    return {"updated": updated, "missing": missing, "kept": kept}


def set_home(db: DB, geo: Geo, query: str, *, replace: bool = False) -> dict:
    """Find the home town by name or ZIP, save it as the home base, and work out the drive to
    every town that has none of its own (or to all of them, with `replace`)."""
    try:
        found = geo.find(query)
    except GeoError as exc:
        raise SetupError(str(exc)) from exc
    if not found:
        raise SetupError(f"Nothing was found for {query!r}. Try the town with its state, or a ZIP.")
    place = found[0]
    name = place["name"]
    before = Rules(db.settings())
    db.set_setting("home_town", name)
    db.set_setting("home_lat", place["lat"])
    db.set_setting("home_lon", place["lon"])
    existing = db.town(name)
    db.upsert_town(name, region=existing["region"] if existing else name, lat=place["lat"], lon=place["lon"])
    if before.in_town_regions == rules_mod.BY_KEY["in_town_regions"].default:
        db.set_setting("in_town_regions", [db.town(name)["region"]])
    result = recompute_drives(db, geo, Rules(db.settings()), replace=replace)
    return {**place, **result}


def add_town(db: DB, geo: Geo, name: str, *, region: str = "", in_town: bool = False) -> dict:
    """Add a town the family drives to: find it, and work out the drive from home."""
    name = name.strip()
    if not name:
        raise SetupError("A town needs a name.")
    rules = Rules(db.settings())
    try:
        found = geo.find(name)
    except GeoError as exc:
        raise SetupError(str(exc)) from exc
    if not found:
        raise SetupError(f"Nothing was found for {name!r}. Try adding the state.")
    place = found[0]
    label = place["name"]
    region = region.strip() or (db.town(label) or {}).get("region") or label
    db.upsert_town(label, region=region, lat=place["lat"], lon=place["lon"])
    if in_town and region not in rules.in_town_regions:
        db.set_setting("in_town_regions", [*rules.in_town_regions, region])
    drive = None
    if rules.home_lat is not None and rules.home_lon is not None and not typed(db.town(label)):
        try:
            raw = geo.drive_minutes((rules.home_lat, rules.home_lon), [(place["lat"], place["lon"])])[0]
        except GeoError as exc:
            raise SetupError(str(exc)) from exc
        drive = padded(raw, rules.drive_padding_percent, rules.min_drive_minutes)
        if drive is not None:
            db.upsert_town(label, drive=drive, drive_source="computed")
    return {**place, "region": region, "drive": drive}


def add_equipment(db: DB, preset: str = "", name: str = "") -> str:
    if preset in EQUIPMENT_PRESETS:
        key, fields = preset, dict(EQUIPMENT_PRESETS[preset])
    else:
        label = name.strip()[:40]
        if not label:
            raise SetupError("Name the equipment, or pick one from the list.")
        key = slug(label)
        fields = {"name": label, "months": "", "min_feels_like": None, "max_wind": None, "dry": False,
                  "no_storms": False, "packing": [], "notes": ""}
    if db.one("SELECT id FROM equipment WHERE key = ?", [key]):
        raise SetupError(f"{fields['name']} is already listed.")
    db.insert("equipment", key=key, modes=[], travels=False, owned=True, **fields)
    return fields["name"]


def mark(db: DB, step: str) -> None:
    """Remember that an optional step was looked at, so the checklist stops asking."""
    db.set_meta(f"setup:{step}", "done")


def progress(db: DB, settings: Settings, rules: Rules) -> list[dict]:
    """The setup checklist: what is done, what is needed, what is optional."""
    ideas = db.ideas(["active"])
    towns = [t for t in db.towns() if t["drive"] is not None]
    seen = lambda step: db.meta(f"setup:{step}") == "done"  # noqa: E731
    changed = rules.changed()
    steps = [
        {"key": "family", "title": "Who is in the family", "needed": True, "done": bool(rules.family)},
        {"key": "home", "title": "Where home is", "needed": True,
         "done": rules.home_lat is not None and rules.home_town != "Home"},
        {"key": "rhythm", "title": "Budget and outing window", "needed": False,
         "done": seen("rhythm") or bool({"monthly_budget", "home_by", "leave_latest"} & set(changed))},
        {"key": "towns", "title": "Towns you drive to", "needed": False, "done": seen("towns") or len(towns) > 1},
        {"key": "passes", "title": "Memberships and passes", "needed": False,
         "done": seen("passes") or bool(db.passes())},
        {"key": "equipment", "title": "Bikes, kayaks and the like", "needed": False,
         "done": seen("equipment") or bool(db.equipment())},
        {"key": "ideas", "title": "A starting idea bank", "needed": True, "done": len(ideas) >= 5},
        {"key": "people", "title": "Who signs in", "needed": False, "done": seen("people") or len(db.users()) > 1},
        {"key": "lookups", "title": "Hours and prices looked up for you", "needed": False,
         "done": seen("lookups") or bool(settings.maps_key and settings.api_key)},
    ]
    return steps


def is_complete(steps: list[dict]) -> bool:
    return all(step["done"] for step in steps if step["needed"])
