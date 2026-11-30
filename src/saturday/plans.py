"""The plan service: turns engine drafts into stored plans and moves them through their states.

    proposed -> decided -> discussed -> done        (or skipped)

Deciding and marking as discussed are human actions: nothing in the Claude layer calls
`decide` or `discuss`. Every option shown is logged as a proposal event with its context, and
every outcome is stored against it, which is what the learning layers read.
"""

from __future__ import annotations

import json
import logging
import secrets
from collections.abc import Callable
from dataclasses import asdict
from datetime import date, datetime, timedelta
from urllib.parse import urlencode

from . import engine
from .config import Settings
from .db import DB, now, set_clock
from .engine import Draft
from .forecast import ForecastService
from .holidays import holiday_name, holiday_weekend
from .places import Places, PlacesError, hours_for, is_activity, is_fresh
from .routes import Routes
from .rules import DAYS, Rules, hhmm, minutes, parse_when
from .world import draft_from_plan, load_rules, load_world

log = logging.getLogger("saturday.plans")
TURN_DOWN_REASONS = {
    "too_far": "Too far",
    "too_expensive": "Too expensive",
    "too_cold": "Too cold",
    "done_recently": "Done recently",
    "not_in_the_mood": "Not in the mood",
    "kids_too_tired": "Kids too tired",
}
WINDOWS = {
    "saturday": "Saturday morning",
    "morning": "Morning",
    "afternoon": "Afternoon, after nap",
    "evening": "Evening",
    "full_day": "Full day",
}
KIND_LABEL = {"nap_safe": "Nap-safe", "nap_stretch": "Nap-stretch", "other": ""}
CURRENT = ("decided", "discussed", "done", "skipped")


class PlanError(Exception):
    """Something a person asked for that the rules do not allow. The message is shown as is."""


class Planner:
    def __init__(self, db: DB, settings: Settings, forecast: ForecastService | None = None,
                 clock: Callable[[], datetime] | None = None, places: Places | None = None,
                 routes: Routes | None = None):
        self.db = db
        self.settings = settings
        self.forecast = forecast or ForecastService(db, settings)
        self._clock = clock or (lambda: datetime.now(settings.tz))
        set_clock(self._clock)
        self.places = places or Places(db, settings, today=lambda: self._clock().date())
        self.routes = routes or Routes(db, settings, now=self._clock)

    # --- time ---------------------------------------------------------------------------------

    def now(self) -> datetime:
        return self._clock()

    def today(self) -> date:
        return self.now().date()

    def this_saturday(self) -> date:
        return engine.next_saturday(self.today())

    def rules(self) -> Rules:
        return load_rules(self.db)

    def world(self, *, warm: bool = True) -> engine.World:
        if warm:
            self.forecast.warm({i["town"] for i in self.db.ideas(["active"])})
        return load_world(self.db, self.today(), self.forecast.get, drives=self.routes.drives())

    # --- reading ------------------------------------------------------------------------------

    def options(self, day: date) -> list[dict]:
        return self.db.plans_on(day.isoformat(), ["proposed"])

    def current(self, day: date) -> dict | None:
        """The plan a date has settled on, if any."""
        plans = self.db.plans_on(day.isoformat(), CURRENT)
        return plans[-1] if plans else None

    def backup_for(self, plan_id: int) -> dict | None:
        rows = self.db.plans("backup_of = ? AND status = 'backup'", [plan_id])
        return rows[0] if rows else None

    def counters(self, day: date) -> engine.Counters:
        return engine.counters(self.world(warm=False), day, include_day=True)

    def set_notes(self, day: date, notes: list[str]) -> None:
        """What the engine had to say about a date (allowance used, blackout, nothing fits)."""
        self.db.set_meta(f"notes:{day.isoformat()}", json.dumps(notes))

    def notes(self, day: date) -> list[str]:
        return json.loads(self.db.meta(f"notes:{day.isoformat()}") or "[]")

    def source_note(self, day: date) -> str:
        plans = self.db.plans_on(day.isoformat(), ["proposed", "decided", "discussed"])
        return next((p["source_note"] for p in plans if p["source_note"]), "")

    # --- writing options ----------------------------------------------------------------------

    def save_draft(self, draft: Draft, *, batch: str, event_kind: str, user_id: int | None,
                   source: str = "engine", source_note: str = "", status: str = "proposed",
                   log: bool = True, budget_left: float | None = None) -> int:
        forecast = asdict(draft.forecast) if draft.forecast else None
        plan_id = self.db.add_plan(
            [self._stop_row(s) for s in draft.stops],
            date=draft.date.isoformat(), window=draft.window, kind=draft.kind, status=status,
            leave=draft.leave, home=draft.home, home_limit=draft.home_limit, est_cost=draft.cost,
            out_of_town=draft.out_of_town, region=draft.region, forecast=forecast,
            reasons=draft.reasons, flags=draft.flags, packing=draft.packing, wildcard=draft.wildcard,
            kids_only=draft.kids_only, source=source, source_note=source_note, batch=batch,
            created_by=user_id,
        )
        if draft.backup is not None:
            backup = draft.backup
            self.db.add_plan(
                [self._stop_row(s) for s in backup.stops],
                date=backup.date.isoformat(), window=backup.window, kind=backup.kind, status="backup",
                leave=backup.leave, home=backup.home, home_limit=backup.home_limit, est_cost=backup.cost,
                out_of_town=backup.out_of_town, region=backup.region,
                forecast=asdict(backup.forecast) if backup.forecast else None,
                reasons=backup.reasons, flags=backup.flags, packing=backup.packing, backup_of=plan_id,
                source=source, batch=batch, created_by=user_id,
            )
        if log:
            world = self.world(warm=False)
            self.db.add_event(
                batch=batch, user_id=user_id, kind=event_kind, plan_date=draft.date.isoformat(),
                day_type=f"{draft.window}:{draft.kind}", forecast=forecast,
                budget_left=budget_left if budget_left is not None else engine.counters(world, draft.date).budget_left,
                plan_id=plan_id, idea_ids=list(draft.idea_ids),
                summary=" + ".join(s.name for s in draft.stops),
                attrs=engine.attributes(world, draft), wildcard=draft.wildcard, source=source,
            )
        return plan_id

    @staticmethod
    def _stop_row(stop: engine.Stop) -> dict:
        return {
            "idea_id": stop.idea_id, "name": stop.name, "role": stop.role, "arrive": stop.arrive,
            "depart": stop.depart, "cost": stop.cost, "town": stop.town, "address": stop.address,
            "setting": stop.setting, "covered_by": stop.covered_by, "pass_id": stop.pass_id,
            "uses_visit": stop.uses_visit, "hours_assumed": stop.hours_assumed,
        }

    def clear_options(self, day: date) -> None:
        """Retire the options still on the table for a date, before a fresh set is written."""
        for plan in self.options(day):
            self._retire(plan["id"], "replaced")

    def _retire(self, plan_id: int, outcome: str | None, reason: str | None = None) -> None:
        self.db.update("plans", plan_id, status="dismissed")
        self.db.run("UPDATE plans SET status = 'dismissed' WHERE backup_of = ? AND status = 'backup'", [plan_id])
        if outcome:
            self.db.run("UPDATE events SET outcome = ?, reason = ?, outcome_at = ? "
                        "WHERE plan_id = ? AND outcome = 'shown'", [outcome, reason, now(), plan_id])

    def shown_signatures(self, day: date) -> list[frozenset[int]]:
        return [frozenset(e["idea_ids"]) for e in self.db.all(
            "SELECT idea_ids FROM events WHERE plan_date = ? AND kind != 'surprise'", [day.isoformat()])]

    def generate(self, day: date, window: str | None = None, *, user_id: int | None = None,
                 event_kind: str = "weekly", source_note: str = "") -> engine.Proposal:
        """Options from the rules engine alone. Used when Claude is unavailable, and as the
        starting shortlist when it is not."""
        world = self.world()
        proposal = engine.propose(world, day, window, seq=self.db.options_shown())
        self.set_notes(day, proposal.notes)
        if self.current(day) is None:
            self.clear_options(day)
            batch = secrets.token_hex(6)
            for draft in proposal.options:
                self.save_draft(draft, batch=batch, event_kind=event_kind, user_id=user_id,
                                source_note=source_note, budget_left=proposal.counters.budget_left)
        return proposal

    # --- human actions ------------------------------------------------------------------------

    def _plan(self, plan_id: int, *statuses: str) -> dict:
        plan = self.db.plan(plan_id)
        if not plan or (statuses and plan["status"] not in statuses):
            raise PlanError("That plan is no longer available.")
        return plan

    def decide(self, plan_id: int, user_id: int) -> dict:
        plan = self._plan(plan_id, "proposed")
        day = date.fromisoformat(plan["date"])
        if self.current(day):
            raise PlanError("That date already has a plan. Reopen it first.")
        problems = engine.validate(self.world(warm=False), draft_from_plan(plan))
        if problems:
            raise PlanError("This option no longer fits the house rules: " + "; ".join(problems))
        self.db.update("plans", plan_id, status="decided", decided_at=now())
        self.db.set_outcome(plan_id, "accepted")
        for other in self.options(day):
            self._retire(other["id"], "not_chosen")
        self.check_hours(plan_id)
        return self.db.plan(plan_id)

    def reopen(self, plan_id: int) -> None:
        """Back to the drawing board: a decided or discussed plan becomes an option again."""
        self._plan(plan_id, "decided", "discussed")
        self.db.update("plans", plan_id, status="proposed", decided_at=None, discussed_at=None)
        self.db.run("UPDATE stops SET hours_confirmed = 0 WHERE plan_id = ?", [plan_id])
        self.db.set_outcome(plan_id, "shown")

    def turn_down(self, plan_id: int, reason: str, user_id: int) -> None:
        if reason not in TURN_DOWN_REASONS:
            raise PlanError("Pick one of the listed reasons.")
        self._plan(plan_id, "proposed")
        self._retire(plan_id, "turned_down", reason)

    def reroll(self, plan_id: int, user_id: int, reason: str | None = None) -> dict | None:
        plan = self._plan(plan_id, "proposed")
        day = date.fromisoformat(plan["date"])
        world = self.world()
        keep = [draft_from_plan(p) for p in self.options(day) if p["id"] != plan_id]
        draft = engine.reroll(world, day, plan["window"], plan["kind"], self.shown_signatures(day), keep)
        if draft is None:
            raise PlanError("Nothing else passes every rule for that date. Try a swap, or add ideas.")
        self._retire(plan_id, "rerolled", reason if reason in TURN_DOWN_REASONS else None)
        new_id = self.save_draft(draft, batch=plan["batch"] or secrets.token_hex(6), event_kind="reroll",
                                 user_id=user_id, source_note=plan["source_note"])
        return self.db.plan(new_id)

    def swap_choices(self, plan_id: int, stop_index: int) -> list[Draft]:
        plan = self._plan(plan_id, "proposed", "decided")
        return engine.swap_choices(self.world(), draft_from_plan(plan), stop_index)

    def swap(self, plan_id: int, stop_index: int, idea_id: int, user_id: int) -> dict:
        plan = self._plan(plan_id, "proposed", "decided")
        draft = draft_from_plan(plan)
        if not 0 <= stop_index < len(draft.stops) or draft.stops[stop_index].idea_id is None:
            raise PlanError("That stop cannot be swapped.")
        old = draft.stops[stop_index].idea_id
        ids = [idea_id if i == old else i for i in draft.idea_ids]
        lunch = any(s.idea_id is None for s in draft.stops)
        day = date.fromisoformat(plan["date"])
        world = self.world()
        if plan["status"] == "decided":
            # The plan being changed should not count against itself.
            world.plans = [p for p in world.plans if p.date != day]
            for visits in world.visits.values():
                while day in visits:
                    visits.remove(day)
        built, problems = engine.build(world, day, plan["window"], plan["kind"], ids, lunch)
        if built is None or problems:
            raise PlanError("That swap breaks a house rule: " + "; ".join(problems))
        was = plan["status"]
        self._retire(plan_id, "swapped")
        new_id = self.save_draft(built, batch=plan["batch"] or secrets.token_hex(6), event_kind="swap",
                                 user_id=user_id, source_note=plan["source_note"], status=was)
        if was == "decided":
            self.db.update("plans", new_id, decided_at=now())
            self.db.set_outcome(new_id, "accepted")
            self.check_hours(new_id)
        return self.db.plan(new_id)

    def use_backup(self, plan_id: int, user_id: int) -> dict:
        """One tap: the indoor backup takes the plan's place, keeping its state."""
        plan = self._plan(plan_id, "proposed", "decided", "discussed")
        backup = self.backup_for(plan_id)
        if not backup:
            raise PlanError("This plan has no backup.")
        self.db.update("plans", backup["id"], status=plan["status"], backup_of=None,
                       decided_at=plan["decided_at"], discussed_at=plan["discussed_at"],
                       source_note=plan["source_note"])
        self.db.update("plans", plan_id, status="dismissed")
        self.db.set_outcome(plan_id, "swapped", "weather")
        world = self.world(warm=False)
        self.db.add_event(
            batch=plan["batch"] or secrets.token_hex(6), user_id=user_id, kind="backup",
            plan_date=plan["date"], day_type=f"{backup['window']}:{backup['kind']}", forecast=backup["forecast"],
            budget_left=engine.counters(world, date.fromisoformat(plan["date"])).budget_left,
            plan_id=backup["id"], idea_ids=[s["idea_id"] for s in backup["stops"] if s["idea_id"]],
            summary=" + ".join(s["name"] for s in backup["stops"]),
            attrs=engine.attributes(world, draft_from_plan(backup)),
            outcome="accepted" if plan["status"] != "proposed" else "shown", source=backup["source"],
        )
        if plan["status"] != "proposed":
            self.check_hours(backup["id"])
        return self.db.plan(backup["id"])

    def confirm_hours(self, stop_id: int, confirmed: bool) -> None:
        """A person says the hours are right for the date (or takes that back)."""
        self.db.update("stops", stop_id, hours_confirmed=confirmed, confirmed_by="person" if confirmed else "")

    def check_hours(self, plan_id: int) -> list[str]:
        """Ask Google Maps whether each stop is open for its planned time on the plan's date.

        When Google's hours for that exact date cover the stop, that counts as the confirmation
        (a setting). When they say closed, or do not cover the stop, the stop is left
        unconfirmed with a note saying why, and the problem is returned. A stop a person has
        already confirmed is left alone. Never raises: a failed lookup leaves the stop for a
        person to confirm, as before.
        """
        plan = self.db.plan(plan_id)
        if not plan or not plan["stops"]:
            return []
        rules = self.rules()
        today, day = self.today(), date.fromisoformat(plan["date"])
        can_ask, _ = self.places.available()
        problems: list[str] = []
        for stop in plan["stops"]:
            if not stop["idea_id"] or stop["confirmed_by"] == "person":
                continue
            idea = self.db.idea(stop["idea_id"])
            if not idea:
                continue
            cache = idea["places"] if isinstance(idea.get("places"), dict) else None
            asked_today = bool(cache) and cache.get("fetched_on") == today.isoformat()
            if can_ask and not asked_today and (idea.get("place_id") or
                                                (not cache and not is_activity(idea["name"]))):
                try:
                    cache = self.places.refresh(idea)
                except PlacesError as exc:
                    log.warning("hours lookup for %s failed: %s", idea["name"], exc)
            usable = cache if is_fresh(cache, today, rules.places_fresh_days) else None
            known, span = hours_for(usable, day)
            for_that_date = bool(usable) and day.isoformat() in (usable.get("dated") or {})
            confirmed, note = False, ""
            if usable and usable.get("status") in {"CLOSED_PERMANENTLY", "CLOSED_TEMPORARILY"}:
                note = "Google Maps lists it as closed for now."
                problems.append(f"{stop['name']}: {note}")
            elif known and span is None:
                note = "Google Maps lists it as closed that day."
                problems.append(f"{stop['name']}: {note}")
            elif known:
                window = f"{clock_label(minutes(span[0]))} to {clock_label(minutes(span[1]))}"
                if stop["arrive"] >= minutes(span[0]) and stop["depart"] <= minutes(span[1]):
                    if for_that_date:
                        confirmed = bool(rules.places_auto_confirm)
                        note = f"Open {window} that day, per Google Maps."
                    else:
                        note = (f"Usually open {window} on a {day:%A}, per Google Maps. "
                                "It can check the exact date a week ahead.")
                else:
                    note = (f"Google Maps lists it open {window} that day, but this stop runs "
                            f"{clock_label(stop['arrive'])} to {clock_label(stop['depart'])}.")
                    problems.append(f"{stop['name']}: {note}")
            self.db.update("stops", stop["id"], hours_confirmed=confirmed,
                           confirmed_by="places" if confirmed else "", hours_note=note)
        return problems

    def unconfirmed_stops(self, plan: dict) -> list[dict]:
        return [s for s in plan["stops"] if s["idea_id"] and not s["hours_confirmed"]]

    def discuss(self, plan_id: int, user_id: int) -> dict:
        """The planner has told the other adult in person. Only now does the plan reach the
        household page."""
        plan = self._plan(plan_id, "decided")
        waiting = self.unconfirmed_stops(plan)
        if waiting:
            names = ", ".join(s["name"] for s in waiting)
            raise PlanError(f"Confirm the hours for {plan['date']} first: {names}.")
        self.db.update("plans", plan_id, status="discussed", discussed_at=now())
        return self.db.plan(plan_id)

    def skip(self, day: date, user_id: int, reason: str | None = None) -> None:
        current = self.current(day)
        if current and current["status"] in ("decided", "discussed"):
            self.db.update("plans", current["id"], status="skipped")
            self.db.set_outcome(current["id"], "skipped", reason)
            return
        for plan in self.options(day):
            self._retire(plan["id"], "skipped", reason)
        self.db.add_plan([], date=day.isoformat(), window=engine.default_window_key(day), kind="other",
                         status="skipped", leave=0, home=0, home_limit=0, created_by=user_id)

    def unskip(self, day: date) -> None:
        self.db.run("DELETE FROM plans WHERE date = ? AND status = 'skipped' "
                    "AND id NOT IN (SELECT plan_id FROM stops)", [day.isoformat()])
        self.db.run("UPDATE plans SET status = 'decided' WHERE date = ? AND status = 'skipped'",
                    [day.isoformat()])

    def wrap_up(self, plan_id: int, *, actual_cost: float, rating_kids: int | None,
                rating_adults: int | None, repeat: bool | None, note: str, user_id: int) -> dict:
        plan = self._plan(plan_id, "decided", "discussed", "done")
        for rating in (rating_kids, rating_adults):
            if rating is not None and rating not in (1, 2, 3):
                raise PlanError("Ratings run from 1 to 3.")
        if actual_cost < 0:
            raise PlanError("The amount spent cannot be negative.")
        self.db.update("plans", plan_id, status="done", actual_cost=round(actual_cost, 2),
                       rating_kids=rating_kids, rating_adults=rating_adults,
                       repeat=None if repeat is None else int(repeat), wrap_note=note.strip(), done_at=now())
        for stop in plan["stops"]:
            if stop["idea_id"]:
                self.db.add_visit(stop["idea_id"], plan["date"], plan_id)
        self.db.set_outcome(plan_id, "done")
        return self.db.plan(plan_id)

    # --- forecast re-check --------------------------------------------------------------------

    def recheck_forecast(self, day: date) -> dict | None:
        """Thursday and Friday evening: refresh the forecast on the settled plan and flag it when
        an outdoor stop now fails the weather rule."""
        plan = self.current(day)
        if not plan or plan["status"] not in ("decided", "discussed") or not plan["stops"]:
            return None
        world = self.world()
        draft = draft_from_plan(plan)
        far = max((world.ideas[i] for i in draft.idea_ids if i in world.ideas),
                  key=lambda i: i.drive or 0, default=None)
        draft.forecast = world.forecast(far.town, day) if far else None
        problem = engine.weather_fails(world, draft)
        for idea_id in draft.idea_ids:
            idea = world.ideas.get(idea_id)
            gear = engine.equipment_problem(world, idea, day) if idea else None
            problem = problem or gear
        self.db.update("plans", plan["id"], forecast=asdict(draft.forecast) if draft.forecast else None,
                       weather_flag=problem)
        hours = self.check_hours(plan["id"])
        return {"plan": self.db.plan(plan["id"]), "problem": problem, "hours": hours,
                "backup": self.backup_for(plan["id"])}

    # --- views --------------------------------------------------------------------------------

    def deadline(self, saturday: date, rule: str) -> datetime:
        """When a weekly step falls in the week of a Saturday ('thu 12:00' -> that Thursday noon)."""
        day_name, minute = parse_when(self.rules().get(rule))[0]
        offset = (5 - DAYS.index(day_name)) % 7 if day_name in DAYS else 2
        moment = datetime.combine(saturday - timedelta(days=offset), datetime.min.time(), self.settings.tz)
        return moment + timedelta(minutes=minute)

    def undecided(self, saturday: date | None = None) -> bool:
        """True once Thursday noon has passed with nothing decided for this Saturday."""
        saturday = saturday or self.this_saturday()
        if "no_outing" in engine.blackout_effects(self.world(warm=False), saturday):
            return False
        if self.current(saturday):
            return False
        return self.now() >= self.deadline(saturday, "undecided_at")

    def weeks_ahead(self, count: int = 8) -> list[dict]:
        world = self.world(warm=False)
        out = []
        saturday = self.this_saturday()
        for _ in range(count):
            current = self.current(saturday)
            effects = [b for b in world.blackouts if b.date == saturday]
            holiday = holiday_weekend(saturday)
            out.append({
                "date": saturday, "plan": current, "options": len(self.options(saturday)),
                "holiday": holiday, "blackouts": effects,
                "summary": " + ".join(s["name"] for s in current["stops"]) if current and current["stops"] else "",
            })
            saturday += timedelta(days=7)
        return out

    def other_dates(self) -> list[dict]:
        """Plans on dates that are not Saturdays, from today on."""
        rows = self.db.plans("date >= ? AND status IN ('proposed', 'decided', 'discussed')",
                             [self.today().isoformat()])
        seen: dict[str, dict] = {}
        for plan in rows:
            if date.fromisoformat(plan["date"]).weekday() != 5:
                entry = seen.setdefault(plan["date"], {"date": date.fromisoformat(plan["date"]),
                                                       "plan": None, "options": 0})
                if plan["status"] == "proposed":
                    entry["options"] += 1
                else:
                    entry["plan"] = plan
        return list(seen.values())

    def needs_wrap_up(self) -> list[dict]:
        return self.db.plans("date < ? AND status IN ('decided', 'discussed')", [self.today().isoformat()])

    def household(self) -> dict:
        """What both adults may see: discussed plans only."""
        saturday = self.this_saturday()
        today = self.today().isoformat()
        plan = self.current(saturday)
        visible = plan if plan and plan["status"] in ("discussed", "done") else None
        upcoming = self.db.plans("date >= ? AND date != ? AND status IN ('decided', 'discussed')",
                                 [today, saturday.isoformat()])
        return {
            "saturday": saturday,
            "plan": visible,
            "skipped": bool(plan and plan["status"] == "skipped"),
            "upcoming": [{"date": date.fromisoformat(p["date"]),
                          "plan": p if p["status"] == "discussed" else None} for p in upcoming],
            "counters": self.counters(saturday),
            "holiday": holiday_name(saturday) or holiday_weekend(saturday),
        }


def route_url(stops: list[dict], place_ids: dict[int, str] | None = None) -> str | None:
    """One Google Maps link for the whole outing: every stop that is a place, in order.

    It is only a link. Nothing is asked of Google until a person taps it. No starting point is
    given, so Maps starts from wherever the phone is, and no home address is needed. The route
    ends at the last stop. A stop that is not a place ("Lunch out") is left out. Where an idea
    is matched to a Google place its place ID goes along, so Maps opens that exact place and
    not whatever the name happens to find."""
    place_ids = place_ids or {}
    places = [stop for stop in stops if stop.get("idea_id")]
    if not places:
        return None

    def words(stop: dict) -> str:
        text = f"{stop['name']}, {stop.get('address') or stop.get('town') or ''}".strip(", ")
        return text.replace("|", " ")  # the bar separates stops in the link

    *between, last = places
    params = {"api": "1", "destination": words(last)}
    if place_ids.get(last["idea_id"]):
        params["destination_place_id"] = place_ids[last["idea_id"]]
    if between:
        params["waypoints"] = "|".join(words(stop) for stop in between)
        ids = [place_ids.get(stop["idea_id"]) for stop in between]
        if all(ids):  # Maps wants one ID for every stop in between, or none
            params["waypoint_place_ids"] = "|".join(ids)
    params["travelmode"] = "driving"
    return "https://www.google.com/maps/dir/?" + urlencode(params)


def clock_label(minutes: int) -> str:
    """08:30 -> '8:30 AM'."""
    text = hhmm(minutes)
    hour, minute = int(text[:2]), text[3:]
    suffix = "AM" if hour < 12 else "PM"
    return f"{(hour - 1) % 12 + 1}:{minute} {suffix}"
