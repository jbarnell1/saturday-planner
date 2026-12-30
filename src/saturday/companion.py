"""Reminders tied to a place, shared with the owner's phone.

The phone knows where its saved places are and decides when it has arrived. This side only ever
holds the place's name, so there is no location, no visit and no history to store or leak.
"""

from __future__ import annotations

import re
from datetime import UTC, timedelta
from typing import Annotated, Literal

from fastapi import Form, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from . import commonplace, delivery, evidence, family

LIMIT = 200
CHECK_DAYS = 14   # an unanswered check leaves on its own
DAILY = 5         # spoken reminders a day that may skip the check


def tidy(value: str, limit: int) -> str:
    """One line of plain text, or an empty string when there is nothing usable."""
    text = " ".join(value.split())
    return text if len(text) <= limit and text.isprintable() else ""


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Reminder(Strict):
    key: str = Field(pattern=r"^[0-9a-f]{32}$")
    place: str = Field(max_length=60)
    text: str = Field(max_length=200)


class Sync(Strict):
    add: list[Reminder] = Field(default_factory=list, max_length=LIMIT)
    done: list[str] = Field(default_factory=list, max_length=LIMIT)


class Heard(Reminder):
    review: bool


class Finished(Strict):
    key: str = Field(pattern=r"^[0-9a-f]{32}$")
    text: str = Field(min_length=2, max_length=200)
    at: int = Field(gt=10**9, lt=10**11)
    review: bool


class HeardBatch(Strict):
    owner: int = Field(gt=0)
    rows: list[Heard] = Field(default_factory=list, max_length=24)
    finished: list[Finished] = Field(default_factory=list, max_length=24)


Key = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]


class Device(Strict):
    id: Key
    ready: bool
    since: int = Field(ge=0, lt=2**53)


class Press(Strict):
    id: Key
    key: Key
    do: Literal["done", "undo", "skip", "tomorrow", "accept", "wrong"]


class Quick(Strict):
    id: Key
    kind: Literal["thought", "moment", "task", "preference", "prayer"]
    person: str = Field(default="", max_length=60)
    text: str = Field(min_length=1, max_length=2000)


class Day(Strict):
    """What changed on the phone. There is no field for a place, an arrival or a time of either."""
    device: Device
    holding: list[Key] = Field(default_factory=list, max_length=LIMIT)
    shown: list[Key] = Field(default_factory=list, max_length=LIMIT)
    presses: list[Press] = Field(default_factory=list, max_length=100)
    notes: list[Quick] = Field(default_factory=list, max_length=50)
    rules: dict[Literal["errand", "fuel"], bool] = Field(default_factory=dict)


def _ago(now, **span) -> str:
    return (now.astimezone(UTC) - timedelta(**span)).strftime("%Y-%m-%dT%H:%M:%SZ")


def hear(db, now, batch: HeardBatch) -> int:
    """Spoken place reminders from the server's own refresh job. Nothing here notifies anyone."""
    rows = [dict(key=r.key, place=tidy(r.place, 60), text=tidy(r.text, 200), review=r.review) for r in batch.rows]
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    added = db.hear_place_reminders(batch.owner, [r for r in rows if r["place"] and r["text"]],
                                    midnight, _ago(now, days=2), DAILY, LIMIT)
    evidence.speech(db, batch.owner, [r.model_dump() for r in batch.finished], now)
    return added


NOTE_TOPIC = {"thought": "Remember", "moment": family.MOMENT_TOPIC, "preference": "Interest", "prayer": "Prayer"}


def quick(db, now, owner: int, note: Quick) -> str:
    """Save a thought from the phone. A preference stays in the notebook until it is approved there."""
    if db.request_result(owner, note.id):
        return "ok"
    text = note.text.replace("\x00", "").strip()
    if not text:
        return "changed"
    if note.kind == "task":
        title = " ".join(text.split())[:180]
        db.remember(owner, note.id, "daily_items", dict(title=title, kind="Reminder", starts=str(now.date()), daily=0))
    else:
        row = family.note(now, note.person, NOTE_TOPIC[note.kind], text, False, "", "09:00", False)
        db.remember(owner, note.id, "notebook", row)
    return "ok"


def register(app, need, page, back):
    planner = app.state.planner
    db = planner.db

    @app.post("/api/companion/sync")
    def sync(request: Request, changes: Sync):
        """The phone sends what changed since last time and gets the open list back. Safe to
        repeat: keys are made on the phone, and a finished reminder never reopens."""
        user = need(request, planner_only=True)
        # A web page cannot add this header across origins without a preflight, which is refused.
        if request.headers.get("x-saturday-companion") != "1":
            raise HTTPException(403, "Use the companion app.")
        rows = [dict(key=r.key, place=tidy(r.place, 60), text=tidy(r.text, 200)) for r in changes.add]
        if any(not r["place"] or not r["text"] for r in rows) or any(
                not re.fullmatch(r"[0-9a-f]{32}", k) for k in changes.done):
            raise HTTPException(400, "Check the reminder.")
        if not db.sync_place_reminders(user["id"], rows, changes.done, LIMIT):
            raise HTTPException(409, f"Keep up to {LIMIT} open reminders.")
        return {"reminders": [{k: r[k] for k in ("key", "place", "text")}
                              for r in db.place_reminders(user["id"])]}

    @app.post("/api/companion/day")
    def day(request: Request, body: Day, response: Response):
        """The phone's one exchange: receipts, button presses and quick notes in, the next day and
        a half of cards out. Each change has its own id, so a lost reply is safe to repeat."""
        user = need(request, planner_only=True)
        if request.headers.get("x-saturday-companion") != "1":
            raise HTTPException(403, "Use the companion app.")
        owner, now, settings = user["id"], planner.now(), app.state.settings
        phone = body.device
        active = delivery.check_in(db, owner, phone.id, phone.ready, phone.since, now)
        results = {}
        for note in body.notes:
            results[note.id] = quick(db, now, owner, note)
        db.shown_cards(owner, body.shown)
        for press in body.presses:
            result = db.request_result(owner, press.id)
            if result is None:
                result = delivery.act(db, settings, planner, owner, press.key, press.do, now)
                db.record_request(owner, press.id, result)
            results[press.id] = result
        if body.rules:
            evidence.set_rules(db, owner, body.rules)
        if active:
            db.hold_cards(owner, body.holding, now.timestamp())
        fuel = evidence.fuel(db, settings, owner, now)
        response.headers["Cache-Control"] = "private, no-store"
        return dict(delivery.feed(db, settings, planner, owner, now, active), as_of=int(now.timestamp()),
                    active=active, results=results, rules=evidence.rules(db, owner),
                    sources=dict(fuel=fuel, library=commonplace.enabled(settings, user)))

    @app.post("/today/phone/release")
    def release(request: Request):
        user = need(request, planner_only=True)
        delivery.release(db, user["id"], planner.now())
        return back(request, "/today/places", message="Personal reminders go through ntfy again.")

    @app.post("/today/places/rules")
    def rules(request: Request, errand: bool = Form(False), fuel: bool = Form(False)):
        user = need(request, planner_only=True)
        evidence.set_rules(db, user["id"], dict(errand=errand, fuel=fuel))
        return back(request, "/today/places", message="Saved.")

    @app.post("/today/places/{key}/evidence")
    def weigh(request: Request, key: str, do: Literal["done", "wrong", "undo"] = Form(...)):
        user = need(request, planner_only=True)
        if evidence.answer(db, user["id"], key, do, planner.now()) != "ok":
            raise HTTPException(404, "This suggestion is no longer available.")
        return back(request, "/today/places")

    @app.get("/today/places")
    def places(request: Request):
        user = need(request, planner_only=True)
        rows = db.place_reminders(user["id"])
        groups: dict[str, list[dict]] = {}
        for row in rows:
            groups.setdefault(row["place"].casefold(), []).append(row)
        phone = delivery.device(db, user["id"])
        return page(request, "places.html", user, groups=list(groups.values()), phone=phone,
                    phone_quiet=bool(phone) and planner.now().timestamp() - phone["seen"] > 6 * 3600,
                    proof=evidence.checks(db, user["id"], planner.now()), rules=evidence.rules(db, user["id"]),
                    checks=db.place_checks(user["id"], _ago(planner.now(), days=CHECK_DAYS)))

    @app.post("/today/places/add")
    def add(request: Request, place: str = Form(""), text: str = Form("")):
        from uuid import uuid4

        user = need(request, planner_only=True)
        row = dict(key=uuid4().hex, place=tidy(place, 60), text=tidy(text, 200))
        if not row["place"] or not row["text"]:
            return back(request, "/today/places", error="Name a place and what to remember there.")
        if not db.sync_place_reminders(user["id"], [row], [], LIMIT):
            return back(request, "/today/places", error=f"Keep up to {LIMIT} open reminders.")
        return back(request, "/today/places", message="Saved. Your phone picks it up on its next sync.")

    @app.post("/today/places/{key}/keep")
    def keep(request: Request, key: str):
        user = need(request, planner_only=True)
        if not db.keep_place_check(user["id"], key):
            raise HTTPException(404, "This suggestion is no longer available.")
        return back(request, "/today/places", message="Kept. Your phone picks it up on its next sync.")

    @app.post("/today/places/{key}/done")
    def done(request: Request, key: str):
        user = need(request, planner_only=True)
        db.sync_place_reminders(user["id"], [], [key], LIMIT)
        return back(request, "/today/places", message="Done.")
