"""Reminders tied to a place, shared with the owner's phone.

The phone knows where its saved places are and decides when it has arrived. This side only ever
holds the place's name, so there is no location, no visit and no history to store or leak.
"""

from __future__ import annotations

import re
from datetime import UTC, timedelta

from fastapi import Form, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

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


class HeardBatch(Strict):
    owner: int = Field(gt=0)
    rows: list[Heard] = Field(max_length=24)


def _ago(now, **span) -> str:
    return (now.astimezone(UTC) - timedelta(**span)).strftime("%Y-%m-%dT%H:%M:%SZ")


def hear(db, now, batch: HeardBatch) -> int:
    """Spoken place reminders from the server's own refresh job. Nothing here notifies anyone."""
    rows = [dict(key=r.key, place=tidy(r.place, 60), text=tidy(r.text, 200), review=r.review) for r in batch.rows]
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    return db.hear_place_reminders(batch.owner, [r for r in rows if r["place"] and r["text"]],
                                   midnight, _ago(now, days=2), DAILY, LIMIT)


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

    @app.get("/today/places")
    def places(request: Request):
        user = need(request, planner_only=True)
        rows = db.place_reminders(user["id"])
        groups: dict[str, list[dict]] = {}
        for row in rows:
            groups.setdefault(row["place"].casefold(), []).append(row)
        return page(request, "places.html", user, groups=list(groups.values()),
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
