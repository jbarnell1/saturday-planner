"""Builds the engine's World snapshot from the database."""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from datetime import date

from . import engine
from .db import DB
from .engine import Blackout, Coverage, Equipment, Forecast, Idea, NoteEffect, PastPlan, World
from .places import is_fresh
from .rules import Rules


def _months(text: str) -> frozenset[int]:
    return frozenset(int(m) for m in text.split(",") if m.strip()) if text else frozenset()


def _day(text: str | None) -> date | None:
    return date.fromisoformat(text) if text else None


def looked_up(row: dict, today: date | None, fresh_days: int) -> dict | None:
    """The idea's cached Places answer, if there is one and it is still fresh enough to plan on."""
    cache = row.get("places")
    if today is None or not isinstance(cache, dict) or not cache.get("matched"):
        return None
    return cache if is_fresh(cache, today, fresh_days) else None


def to_idea(row: dict, today: date | None = None, fresh_days: int = 10) -> Idea:
    season = (row["season_start"], row["season_end"]) if row.get("season_start") and row.get("season_end") else None
    own_hours = row["hours"] if isinstance(row["hours"], dict) else None
    cache = looked_up(row, today, fresh_days)
    closed = ""
    if cache and cache.get("status") == "CLOSED_PERMANENTLY":
        closed = "Google Maps lists it as permanently closed"
    elif cache and cache.get("status") == "CLOSED_TEMPORARILY":
        closed = "Google Maps lists it as temporarily closed"
    return Idea(
        dated=(cache or {}).get("dated") or None, closed_note=closed,
        id=row["id"], name=row["name"], town=row["town"], region=row.get("region") or row["town"] or "",
        role=row["role"], category=row["category"], area=row["area"], address=row["address"],
        drive=row.get("drive_minutes"), cost=row["cost"], cost_notes=row["cost_notes"],
        setting=row["setting"], months=_months(row["months"]), season=season,
        event_date=_day(row.get("event_date")), hours=(cache or {}).get("hours") or own_hours,
        minutes=row["minutes"], status=row["status"], verified_on=_day(row["verified_on"]),
        favorite=bool(row["favorite"]), equipment=row["equipment"], equipment_mode=row["equipment_mode"],
        url=row["url"], notes=row["notes"],
    )


def load_rules(db: DB) -> Rules:
    return Rules(db.settings())


def load_world(db: DB, today: date, forecast_fn: Callable[[str, date], Forecast | None] | None = None,
               *, rules: Rules | None = None, drives: dict[int, int] | None = None) -> World:
    """`drives` are minutes from home by idea id, asked from Google Maps for this build of the
    world and not stored anywhere. They stand in for the town's drive time on those ideas."""
    rules = rules or load_rules(db)
    idea_rows = db.ideas()
    fresh = rules.places_fresh_days if rules.places_enabled else -1
    ideas = {row["id"]: to_idea(row, today, fresh) for row in idea_rows}
    for idea_id, minutes in (drives or {}).items():
        if idea_id in ideas:
            ideas[idea_id] = dataclasses.replace(ideas[idea_id], drive=minutes)
    category = {i.id: i.category for i in ideas.values()}

    visits: dict[int, list[date]] = {}
    for visit in db.visits():
        visits.setdefault(visit["idea_id"], []).append(date.fromisoformat(visit["date"]))

    plans: list[PastPlan] = []
    ratings: dict[int, list[float]] = {}
    for plan in db.committed_plans():
        ids = tuple(s["idea_id"] for s in plan["stops"] if s["idea_id"])
        day = date.fromisoformat(plan["date"])
        cost = plan["actual_cost"] if plan["actual_cost"] is not None else plan["est_cost"]
        plans.append(PastPlan(
            date=day, status=plan["status"], kind=plan["kind"], window=plan["window"],
            out_of_town=bool(plan["out_of_town"]), cost=cost, idea_ids=ids,
            categories=tuple(category[i] for i in ids if category.get(i)),
        ))
        if plan["status"] != "done":
            # A planned visit counts for the no-repeat rule as soon as it is decided.
            for idea_id in ids:
                visits.setdefault(idea_id, []).append(day)
        scores = [s for s in (plan["rating_kids"], plan["rating_adults"]) if s]
        if plan["status"] == "done" and scores:
            for idea_id in ids:
                ratings.setdefault(idea_id, []).append(sum(scores) / len(scores))

    coverages = [
        Coverage(
            pass_id=row["pass_id"], pass_name=row["pass_name"], idea_id=row["idea_id"],
            coverage=row["coverage"], price=row["price"], visits_allowed=row["visits_allowed"],
            visits_used=(row["visits_logged"] or 0) + (row["visits_adjust"] or 0),
            start=_day(row["start_date"]), expiry=_day(row["expiry_date"]), held=bool(row["held"]),
            dates=frozenset(date.fromisoformat(d) for d in (row["dates"] or [])),
        )
        for row in db.pass_ideas()
    ]
    equipment = {
        row["key"]: Equipment(
            key=row["key"], name=row["name"], months=_months(row["months"]),
            min_feels_like=row["min_feels_like"], max_wind=row["max_wind"], dry=bool(row["dry"]),
            no_storms=bool(row["no_storms"]), travels=bool(row["travels"]), owned=bool(row["owned"]),
            packing=tuple(row["packing"] or []),
        )
        for row in db.equipment()
    }
    note_effects = [
        NoteEffect(note_id=n["id"], when=n["effect"]["when"], delta=float(n["effect"]["delta"]), text=n["text"])
        for n in db.notes()
        if n["status"] in {"active", "pinned"} and isinstance(n["effect"], dict) and n["effect"].get("when")
    ]
    purchases = [
        (date.fromisoformat(p["start_date"]), float(p["cost"]))
        for p in db.passes() if p["held"] and p["cost"] and p["start_date"]
    ]
    return World(
        rules=rules, ideas=ideas, today=today, equipment=equipment, coverages=coverages, plans=plans,
        visits=visits, blackouts=[Blackout(date.fromisoformat(b["date"]), b["reason"], b["effect"])
                                  for b in db.blackouts()],
        ratings={k: sum(v) / len(v) for k, v in ratings.items()},
        pairings=[tuple(p["idea_ids"]) for p in db.pairings()],
        note_effects=note_effects, pass_purchases=purchases,
        forecast_fn=forecast_fn or (lambda town, day: None),
    )


def draft_from_plan(plan: dict) -> engine.Draft:
    """A stored plan back as an engine draft, so it can be re-checked or its stops swapped."""
    forecast = plan.get("forecast")
    return engine.Draft(
        date=date.fromisoformat(plan["date"]), window=plan["window"], kind=plan["kind"],
        stops=[engine.Stop(
            idea_id=s["idea_id"], name=s["name"], role=s["role"], arrive=s["arrive"], depart=s["depart"],
            cost=s["cost"], town=s["town"], address=s["address"], setting=s["setting"],
            covered_by=s["covered_by"], pass_id=s["pass_id"], uses_visit=bool(s["uses_visit"]),
            hours_assumed=bool(s["hours_assumed"]),
        ) for s in plan["stops"]],
        leave=plan["leave"], home=plan["home"], home_limit=plan["home_limit"], cost=plan["est_cost"],
        out_of_town=bool(plan["out_of_town"]), region=plan["region"], reasons=list(plan["reasons"] or []),
        flags=list(plan["flags"] or []), packing=list(plan["packing"] or []),
        wildcard=bool(plan["wildcard"]), kids_only=bool(plan["kids_only"]),
        forecast=Forecast(**forecast) if isinstance(forecast, dict) else None,
    )
