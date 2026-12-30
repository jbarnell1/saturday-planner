"""The pages. Phone first: the household page should be readable at a glance from the car.

Every action is a plain form post that redirects back, so the app works without JavaScript;
the script only adds the chat thread and a "working" state on slow buttons. Every in-app URL
is built from `base`, so the app can sit at a path behind a reverse proxy.
"""

from __future__ import annotations

import contextlib
import json
import logging
from calendar import month_abbr
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import FastAPI, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import (
    __version__,
    auth,
    care,
    commonplace,
    companion,
    daily,
    day_context,
    engine,
    family,
    family_web,
    ics,
    learning,
    routines,
)
from . import rules as rules_mod
from . import setup as setup_mod
from .claude import Claude
from .config import Settings, load
from .db import DB
from .forecast import ForecastService
from .geo import ATTRIBUTION, Geo
from .holidays import holiday_name
from .notify import Notifier
from .places import PlacesError, is_fresh
from .plans import KIND_LABEL, TURN_DOWN_REASONS, WINDOWS, PlanError, Planner, clock_label, route_url
from .scheduler import SCHEDULE, Jobs, Scheduler, pass_warnings, verification_queue
from .seed import load_seed, parse_hours
from .world import load_world

HERE = Path(__file__).parent
log = logging.getLogger("saturday.web")
ROLES = {"kids": "Kids", "adults": "Adults", "both": "Everyone", "food": "Food"}
STATUS_STEPS = [("proposed", "Proposed"), ("decided", "Decided"), ("discussed", "Discussed"), ("done", "Done")]
EFFECTS = {"no_outing": "No outing", "no_nap_stretch": "No nap-stretch", "no_out_of_town": "No out-of-town"}
PUBLIC_PATHS = {"/login", "/setup", "/healthz", "/manifest.webmanifest", "/sw.js", "/calendar.ics"}


class NeedsLogin(Exception):
    pass


def money(value: float | None) -> str:
    if value is None:
        return "?"
    return "Free" if value == 0 else (f"${value:,.0f}" if float(value).is_integer() else f"${value:,.2f}")


def day_label(value: date | str, style: str = "long") -> str:
    day = date.fromisoformat(value) if isinstance(value, str) else value
    if style == "short":
        return f"{day:%a}, {day:%b} {day.day}"
    return f"{day:%A}, {day:%B} {day.day}"


def hours_text(hours: dict | None) -> str:
    """Hours back in the form the seed and the edit form use."""
    if not hours:
        return ""
    parts = []
    if hours.get("default"):
        parts.append(f"daily {hours['default'][0]}-{hours['default'][1]}")
    for key in rules_mod.DAYS:
        if key in hours:
            span = hours[key]
            parts.append(f"{key.capitalize()} {span[0]}-{span[1]}" if span else f"{key.capitalize()} closed")
    return "; ".join(parts)


def create_app(settings: Settings | None = None, *, db: DB | None = None, clock=None,
               claude_client: Any = None) -> FastAPI:
    settings = settings or load()
    db = db or DB(settings.db_path)
    planner = Planner(db, settings, ForecastService(db, settings), clock=clock)
    claude = Claude(planner, settings, client=claude_client)
    geo = Geo(settings)
    notifier = Notifier(db, settings)
    jobs = Jobs(planner, claude, notifier)
    scheduler = Scheduler(jobs)

    if not db.ideas() and settings.seed_file and Path(settings.seed_file).is_file():
        log.info("empty database: loading %s", settings.seed_file)
        load_seed(db, settings.seed_file)

    app = FastAPI(title="Saturday Planner", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings, app.state.db, app.state.planner = settings, db, planner
    app.state.claude, app.state.jobs, app.state.scheduler = claude, jobs, scheduler
    app.state.geo = geo
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    templates = Jinja2Templates(directory=HERE / "templates")
    templates.env.filters.update(clock=clock_label, money=money, day=day_label, hours_text=hours_text)
    templates.env.filters["monthname"] = lambda value: month_abbr[int(value)]
    templates.env.globals.update(
        moment_topic=family.MOMENT_TOPIC,
        available_gestures=daily.IDEAS.keys(), available_moments=family.MOMENTS, note_topics=family.TOPICS,
        ROLES=ROLES, KIND_LABEL=KIND_LABEL, WINDOWS=WINDOWS, REASONS=TURN_DOWN_REASONS, EFFECTS=EFFECTS,
        STATUS_STEPS=STATUS_STEPS, version=__version__, maps_url=lambda stop: (
            "https://www.google.com/maps/search/?api=1&query="
            + quote(f"{stop['name']} {stop['address'] or stop['town']}")),
    )

    if settings.scheduler:
        @app.on_event("startup")
        def _start() -> None:
            scheduler.start()

        @app.on_event("shutdown")
        def _stop() -> None:
            scheduler.stop()

    # --- request plumbing ---------------------------------------------------------------------

    def base(request: Request) -> str:
        return request.scope.get("root_path", "") or settings.base_path

    def who(request: Request) -> dict | None:
        return auth.current_user(settings, db, request.headers, request.cookies)

    def need(request: Request, planner_only: bool = False) -> dict:
        user = who(request)
        if user is None:
            raise NeedsLogin()
        if planner_only and user["role"] != "planner":
            raise HTTPException(403, "This page is for the person who plans.")
        return user

    def back(request: Request, path: str, message: str = "", error: str = "") -> RedirectResponse:
        response = RedirectResponse(base(request) + path, status_code=303)
        if message or error:
            response.set_cookie("sat_flash", json.dumps({"m": message, "e": error}), max_age=30,
                                httponly=True, samesite="lax")
        return response

    def page(request: Request, name: str, user: dict | None, **context: Any) -> HTMLResponse:
        flash = {}
        with contextlib.suppress(ValueError):
            flash = json.loads(request.cookies.get("sat_flash") or "{}")
        r = planner.rules()
        if name in {"notebook.html", "time.html", "reflect.html", "routines.html", "today.html", "settings.html"}:
            context.update(
                own_topic=bool(settings.reminder_topics),
                reminder_push=bool(settings.scheduler and settings.reminder_topic(user["id"])[0]),
                paused=db.meta("pause_daily") == planner.today().isoformat(),
                reference_only=db.meta("reference_only") == "yes",
            )
        context.update(
            base=base(request), user=user, flash=flash, today=planner.today(), demo=settings.demo,
            auth_mode=settings.auth, all_users=db.users() if settings.auth == "none" else [],
            can_chat=bool(user) and (user["role"] == "planner" or r.household_chat),
            unread=len(db.notifications(unread_only=True)) if user and user["role"] == "planner" else 0,
            path=request.url.path,
        )
        response = templates.TemplateResponse(request, name, context)
        if name in {"notebook.html", "moments.html", "time.html", "reflect.html", "review.html", "suggest.html",
                    "today.html", "routines.html", "places.html", "settings.html"}:
            response.headers["Cache-Control"] = "private, no-store"
            response.headers["Referrer-Policy"] = "no-referrer"
        if flash:
            response.delete_cookie("sat_flash")
        return response

    @app.exception_handler(NeedsLogin)
    def _login_redirect(request: Request, exc: NeedsLogin) -> Response:
        if settings.auth == "tailscale":
            return templates.TemplateResponse(
                request, "error.html",
                {"base": base(request), "user": None, "flash": {}, "title": "Not on the list",
                 "message": "This planner does not know your sign-in yet. Ask the person who plans to "
                            "add you under Settings, People.", "path": "", "unread": 0, "demo": False,
                 "auth_mode": "tailscale", "all_users": [], "can_chat": False}, status_code=403)
        needs_setup = not any(u["password_hash"] for u in db.users())
        return RedirectResponse(base(request) + ("/setup" if needs_setup else "/login"), status_code=303)

    @app.exception_handler(HTTPException)
    def _http_error(request: Request, exc: HTTPException) -> Response:
        if request.url.path.startswith(base(request) + "/api/") or "json" in request.headers.get("accept", ""):
            return JSONResponse({"error": exc.detail}, status_code=exc.status_code)
        title = {403: "Not for this sign-in", 404: "Not found"}.get(exc.status_code, "Something went wrong")
        return templates.TemplateResponse(
            request, "error.html",
            {"base": base(request), "user": None, "flash": {}, "title": title, "message": str(exc.detail),
             "path": "", "unread": 0, "demo": False, "auth_mode": settings.auth, "all_users": [],
             "can_chat": False}, status_code=exc.status_code)

    def parse_day(value: str | None, default: date | None = None) -> date:
        if not value:
            if default is None:
                raise HTTPException(400, "A date is needed.")
            return default
        try:
            return date.fromisoformat(value)
        except ValueError as exc:
            raise HTTPException(400, "That is not a date.") from exc

    def plan_path(day: date | str) -> str:
        return f"/plan?date={day if isinstance(day, str) else day.isoformat()}"

    def decorate(plan: dict | None) -> dict | None:
        """Add what the templates need: the backup, unconfirmed stops and labels."""
        if plan is None:
            return None
        plan["backup"] = planner.backup_for(plan["id"])
        plan["waiting"] = planner.unconfirmed_stops(plan)
        plan["day"] = date.fromisoformat(plan["date"])
        plan["kind_label"] = KIND_LABEL.get(plan["kind"], "")
        matched = {}
        for stop in plan["stops"]:
            idea = db.idea(stop["idea_id"]) if stop["idea_id"] else None
            if idea and idea.get("place_id"):
                matched[stop["idea_id"]] = idea["place_id"]
        plan["route_url"] = route_url(plan["stops"], matched)
        return plan

    # --- sign-in ------------------------------------------------------------------------------

    @app.get("/login", response_class=HTMLResponse)
    def login_form(request: Request):
        if settings.auth != "local":
            return back(request, "/")
        return page(request, "login.html", None, setup=False)

    @app.post("/login")
    def login(request: Request, identity: str = Form(...), password: str = Form(...)):
        user = db.user_by_identity(identity.strip())
        if settings.auth != "local" or not user or not auth.check_password(password, user["password_hash"]):
            return back(request, "/login", error="That name and password do not match.")
        response = back(request, "/today" if user["role"] == "planner" else "/")
        response.set_cookie(auth.COOKIE, auth.sign_session(user["id"], auth.secret_key(settings, db)),
                            max_age=auth.SESSION_DAYS * 86400, httponly=True, samesite="lax")
        return response

    @app.post("/logout")
    def logout(request: Request):
        response = back(request, "/login")
        response.delete_cookie(auth.COOKIE)
        return response

    @app.get("/setup", response_class=HTMLResponse)
    def setup_form(request: Request):
        if settings.auth != "local" or any(u["password_hash"] for u in db.users()):
            return back(request, "/")
        first = next((u for u in db.users() if u["role"] == "planner"), None)
        return page(request, "login.html", None, setup=True, first=first)

    @app.post("/setup")
    def setup(request: Request, name: str = Form(...), identity: str = Form(...), password: str = Form(...)):
        if settings.auth != "local" or any(u["password_hash"] for u in db.users()):
            raise HTTPException(403, "Setup is already done.")
        if len(password) < 8:
            return back(request, "/setup", error="Use a password of at least 8 characters.")
        first = next((u for u in db.users() if u["role"] == "planner"), None)
        if first:
            db.update("users", first["id"], name=name.strip(), identity=identity.strip(),
                      password_hash=auth.hash_password(password))
            user_id = first["id"]
        else:
            user_id = db.upsert_user(name.strip(), "planner", identity.strip(), auth.hash_password(password))
        response = back(request, "/", message="Welcome. You are the planner.")
        response.set_cookie(auth.COOKIE, auth.sign_session(user_id, auth.secret_key(settings, db)),
                            max_age=auth.SESSION_DAYS * 86400, httponly=True, samesite="lax")
        return response

    @app.post("/dev/as/{user_id}")
    def dev_switch(request: Request, user_id: int):
        if settings.auth != "none":
            raise HTTPException(404, "Not found")
        response = back(request, "/")
        response.set_cookie("sat_dev_user", str(user_id), samesite="lax")
        return response

    family_web.register(app, need, page, back)
    commonplace.register(app, settings, need)
    companion.register(app, need, page, back)

    # --- Today --------------------------------------------------------------------------------

    @app.get("/today", response_class=HTMLResponse)
    def today_view(request: Request, idea: int = 0, gesture: str = "", audience: str = ""):
        user = need(request)
        if user["role"] != "planner":
            return back(request, "/")
        now = planner.now()
        day = now.date()
        slot = daily.current_slot(now)
        category, person, _ = daily.selection(day, slot)
        guided = care.enabled(settings, user["id"]) and not (idea or gesture or audience)
        gesture = gesture or category
        audience = audience or person
        if gesture not in daily.IDEAS or audience not in daily.IDEAS[gesture]:
            raise HTTPException(400, "Choose a gesture and who it is for.")
        title, detail = daily.suggestion(day, slot, idea, gesture, audience)
        items = db.daily_items(user["id"], day)
        current = [item for item in items if item["starts"] <= day.isoformat()]
        recurring = db.routines(user["id"])
        due = [r for r in recurring if r["mine"] and routines.occurs(r, day)]
        pending = [r for r in due if r["done_on"] != day.isoformat()]
        ready = [r for r in pending if r["at"] and r["at"] <= now.strftime("%H:%M")]
        saturday = planner.this_saturday()
        plan = planner.current(saturday)
        entries = db.notebook(user["id"])
        follow = family.reminders(entries, day)
        blocks = family.conflicts(db, db.family_time(user["id"], day, day + timedelta(days=6)))
        verse = daily.reading(day, slot)
        featured = [n for n in entries if n["pinned"] and not n["remind"] and not n["checked"]]
        household = day_context.read(settings, user["id"], now)
        library = commonplace.summary(settings, user)
        invitation = care.focus(now, due, blocks, follow, household, library, (title, detail),
                                care.quiet(db, user["id"], now), settings.pickup_week) if guided else None
        if guided:
            invitation = care.tailor(db, user["id"], now, invitation)
            care.clashes(blocks, household)
        return page(
            request, "today.html",  user, slot=slot, title=title, detail=detail,
            has_feedback=guided and bool(care.preferences(db, user["id"], now)),
            next_idea=(idea + 1) % len(daily.IDEAS[gesture][audience]), verse=verse,
            practice=daily.PRACTICE[verse.reference], follow=follow,
            household_day=household, library=library, guided=guided, invitation=invitation,
            slot_quiet=guided and care.quiet(db, user["id"], now),
            personalized=care.enabled(settings, user["id"]),
            featured=featured[day.toordinal() % len(featured)] if featured else None,
            blocks=[b for b in blocks if not b["finished"]], kinds=family.KINDS,
            departure=family.departure(db, user["id"], plan),
            envelope=family.budget(settings.budget_file, now, "family_outings", saturday),
            gift=family.budget(settings.budget_file, now, "gifts", day) if gesture == "Gifts" else {},
            gestures=daily.IDEAS.keys(), gesture=gesture, audience=audience,
            items=current, upcoming=[item for item in items if item["starts"] > day.isoformat()],
            due=due, focus=ready[-1] if ready else next(iter(pending), None), ready=bool(ready),
            held=any(b["date"] == saturday.isoformat() and b["effect"] == "no_outing"
                     for b in db.blackouts(saturday.isoformat())),
            slots=daily.SLOTS, schedule=daily.schedule(db), tz=settings.tz_name,
            push=bool(settings.daily_ntfy_url), scheduler=settings.scheduler,
            saturday=saturday, plan=plan, options=len(planner.options(saturday)),
            counters=engine.counters(load_world(db, day), saturday, include_day=True),
            to_wrap=planner.needs_wrap_up(),
            setup_left=any(s["needed"] and not s["done"] for s in setup_mod.progress(db, settings, planner.rules())),
        )

    @app.post("/today/feedback")
    def idea_feedback(request: Request, action: str = Form(...), key: str = Form(""), period: str = Form("")):
        owner = need(request, planner_only=True)["id"]
        if not care.enabled(settings, owner) or request.headers.get("sec-fetch-site") != "same-origin":
            raise HTTPException(403)
        now = planner.now()
        if action == "reset":
            care.feedback(db, owner, now, action, "")
        elif period == f"{now.date()}:{daily.current_slot(now).name}":
            selected = care.live_idea(db, settings, now)
            if selected and selected["key"] == key:
                care.feedback(db, owner, now, action, key)
        return back(request, "/today")

    @app.post("/today/quiet")
    def quiet_invitation(request: Request, period: str = Form("")):
        user = need(request, planner_only=True)
        now = planner.now()
        expected = f"{now.date()}:{daily.current_slot(now).name}"
        if care.enabled(settings, user["id"]) and period in ("", expected):
            db.set_meta(f"quiet_slot_{user['id']}", period)
        return back(request, "/today")

    @app.post("/today/add")
    def add_item(request: Request, title: str = Form(""), kind: str = Form("Reminder"),
                 starts: str = Form(""), repeat: bool = Form(False)):
        user = need(request, planner_only=True)
        day = planner.today()
        title = title.strip()
        if not title or len(title) > 180 or kind not in {"Chore", "Reminder", "Family"}:
            return back(request, "/today", error="Choose a type and enter 1 to 180 characters.")
        when = parse_day(starts, day)
        if when < day:
            return back(request, "/today", error="Pick today or a later date.")
        db.add_daily_item(user["id"], title, kind, when, repeat)
        return back(request, "/today#list", message="Added for " + day_label(when, "short") + ".")

    @app.post("/today/items/{item}")
    def change_item(request: Request, item: int, action: str = Form(...), day: str = Form(...),
                    title: str = Form(""), starts: str = Form("")):
        user = need(request, planner_only=True)
        today = planner.today()
        if day != today.isoformat():
            return back(request, "/today", error="The day changed. Check the refreshed list.")
        if action == "save":
            when = parse_day(starts)
            if not 1 <= len(title.strip()) <= 180 or when < today:
                return back(request, "/today", error="Use 1 to 180 characters and pick today or a later date.")
            changed = db.revise_daily_item(user["id"], item, today, title.strip(), when)
        else:
            changed = db.change_daily_item(user["id"], item, today, action)
        if not changed:
            return back(request, "/today", error="This item is no longer available.")
        return back(request, "/today#list")

    @app.post("/today/schedule")
    async def daily_schedule(request: Request):
        need(request, planner_only=True)
        form = await request.form()
        try:
            daily.save_schedule(db, {s.name: str(form.get(s.name, "")) for s in daily.SLOTS
                                     if form.get(f"enable_{s.name}")})
        except ValueError:
            return back(request, "/today", error="Check the time range for each daily prompt.")
        db.set_meta("reference_only", "yes" if form.get("reference_only") else "no")
        db.set_meta("pause_daily", planner.today().isoformat() if form.get("pause") else "")
        return back(request, "/today", message="Daily prompt settings saved.")

    # --- Calendar routines --------------------------------------------------------------------

    @app.get("/today/routines", response_class=HTMLResponse)
    def routine_view(request: Request, edit: int = 0):
        user = need(request, planner_only=True)
        rows = db.routines(user["id"])
        for row in rows:
            row["label"] = routines.label(row)
            row["interval"] = routines.interval_days(row["cycle"])
        selected = next((r for r in rows if r["id"] == edit), None)
        if edit and not selected:
            raise HTTPException(404, "Routine not found.")
        today = planner.today()
        reserved = {b["date"] for b in db.blackouts(today.isoformat()) if b["effect"] == "no_outing"}
        weekends = []
        reservations = db.family_time(user["id"], today, today + timedelta(weeks=5))
        for i in range(5):
            day = planner.this_saturday() + timedelta(weeks=i)
            weekends.append(dict(day=day, reserved=day.isoformat() in reserved,
                                 planned=planner.current(day) or planner.options(day),
                                 rows=[r for r in rows if r["mine"] and routines.occurs(r, day)
                                       and r["cycle"] in ("monthly", "monthday")] +
                                      [b for b in reservations if b["day"] == day.isoformat() and not b["finished"]]))
        return page(request, "routines.html", user, rows=rows, selected=selected, cycles=routines.CYCLES,
                    weekends=weekends, agenda=routines.agenda(rows, today), tz=settings.tz_name)

    @app.post("/today/routines/import")
    async def import_routines(request: Request, file: UploadFile):
        user = need(request, planner_only=True)
        if settings.auth == "none" or settings.demo:
            raise HTTPException(403, "Private imports require sign-in.")
        try:
            rows = routines.parse_file(await file.read(65537))
        except ValueError as exc:
            return back(request, "/today/routines", error=str(exc))
        count = db.import_routines(user["id"], rows)
        return back(request, "/today/routines", message=f"Added {count}. Skipped {len(rows) - count} duplicate titles.")

    @app.post("/today/routines/save")
    def save_routine(request: Request, item: int = Form(0), title: str = Form(""), detail: str = Form(""),
                     starts: str = Form(""), at: str = Form(""), cycle: str = Form(""), minutes: int = Form(0),
                     mine: bool = Form(False), alert: bool = Form(False), interval: str = Form("")):
        user = need(request, planner_only=True)
        if cycle == "interval":
            cycle = f"days:{interval}"
        try:
            row = routines.validate(dict(title=title, detail=detail, starts=starts, at=at, cycle=cycle,
                                         mine=mine, minutes=minutes))
            if alert and mine and not "06:00" <= at < "22:00":
                raise ValueError("Alerts are available from 6 AM to 9:59 PM.")
        except ValueError as exc:
            return back(request, "/today/routines", error=str(exc))
        if not db.edit_routine(user["id"], item, row, alert and mine):
            return back(request, "/today/routines", error="Check the routine and use a unique title.")
        return back(request, "/today/routines", message="Routine saved.")

    @app.post("/today/routines/{item}/remove")
    def remove_routine(request: Request, item: int):
        user = need(request, planner_only=True)
        db.remove_routine(user["id"], item)
        return back(request, "/today/routines", message="Routine removed.")

    @app.post("/today/routines/{item}/mark")
    def mark_routine(request: Request, item: int, day: str = Form(...), done: bool = Form(...)):
        user = need(request, planner_only=True)
        today = planner.today()
        row = next((r for r in db.routines(user["id"]) if r["id"] == item and r["mine"]), None)
        if day != today.isoformat() or not row or not routines.occurs(row, today):
            return back(request, "/today", error="Check the refreshed list.")
        db.mark_routine(user["id"], item, today, done)
        return back(request, "/today#list")

    @app.post("/today/routines/hold")
    def hold_saturday(request: Request, day: str = Form(...)):
        need(request, planner_only=True)
        target = parse_day(day)
        if target.weekday() != 5 or not planner.today() <= target <= planner.this_saturday() + timedelta(weeks=4):
            return back(request, "/today/routines", error="Choose an upcoming Saturday.")
        if planner.current(target) or planner.options(target):
            return back(request, "/today/routines", error="Review the existing plan or options first.")
        holds = db.blackouts(target.isoformat())
        if not any(b["date"] == target.isoformat() and b["effect"] == "no_outing" for b in holds):
            db.insert("blackouts", date=target.isoformat(), reason="Reserved", effect="no_outing")
        return back(request, "/today/routines#weekends", message="Saturday reserved. Release it in Settings.")

    # --- household ----------------------------------------------------------------------------

    @app.get("/", response_class=HTMLResponse)
    def household(request: Request):
        user = need(request)
        view = planner.household()
        view["plan"] = decorate(view["plan"])
        for item in view["upcoming"]:
            item["plan"] = decorate(item["plan"])
        saturday = view["saturday"]
        current = planner.current(saturday)
        return page(
            request, "household.html", user, view=view, c=view["counters"],
            held=any(b["date"] == saturday.isoformat() and b["effect"] == "no_outing"
                     for b in db.blackouts(saturday.isoformat())),
            deadline=planner.deadline(saturday, "discuss_by"),
            to_wrap=planner.needs_wrap_up() if user["role"] == "planner" else [],
            decided_waiting=bool(current and current["status"] == "decided"),
            past=bool(view["plan"]) and saturday < planner.today(),
            setup_left=sum(1 for s in setup_mod.progress(db, settings, planner.rules())
                           if s["needed"] and not s["done"]) if user["role"] == "planner" else 0,
        )

    # --- planning -----------------------------------------------------------------------------

    @app.get("/plan", response_class=HTMLResponse)
    def plan_view(request: Request, date: str | None = None):
        user = need(request)
        r = planner.rules()
        if user["role"] != "planner" and not r.household_sees_options:
            raise HTTPException(403, "Planning is for the person who plans. The household page shows "
                                     "the plan once it has been talked over.")
        day = parse_day(date, planner.this_saturday())
        current = decorate(planner.current(day))
        options = [decorate(p) for p in planner.options(day)]
        world = planner.world(warm=False)
        conversation = db.conversation(f"plan:{day.isoformat()}", user["id"])
        ok, why = claude.available()
        return page(
            request, "plan.html", user, day=day, current=current, options=options,
            google_drives=planner.routes.working() and bool(current or options),
            c=engine.counters(world, day, include_day=True), engine_notes=planner.notes(day),
            source_note=planner.source_note(day), undecided=day == planner.this_saturday() and planner.undecided(day),
            weeks=planner.weeks_ahead(8), others=planner.other_dates(), editable=user["role"] == "planner",
            blackouts=[b for b in world.blackouts if b.date == day], holiday=holiday_name(day),
            messages=db.messages(conversation), claude_ok=ok, claude_why=why,
            is_saturday=day.weekday() == 5, default_window=engine.default_window_key(day),
            discuss_by=planner.deadline(day, "discuss_by") if day.weekday() == 5 else None,
            past=day < planner.today(),
        )

    @app.post("/plan/generate")
    def plan_generate(request: Request, date: str = Form(...), window: str = Form("")):
        user = need(request, planner_only=True)
        day = parse_day(date)
        if day < planner.today():
            return back(request, plan_path(day), error="That date has passed.")
        window = window if window in WINDOWS else engine.default_window_key(day)
        if window == "saturday" and day.weekday() != 5:
            window = "morning"
        kind = "weekly" if day.weekday() == 5 and window == "saturday" else "plan_day"
        result = claude.weekly_plan(day, user_id=user["id"], window=window, event_kind=kind)
        if not result["options"]:
            notes = " ".join(planner.notes(day)) or "Nothing in the idea bank fits that date."
            return back(request, plan_path(day), error=notes)
        return back(request, plan_path(day), message=f"{result['options']} options ready.")

    def act(request: Request, plan_id: int, fn, done: str) -> RedirectResponse:
        """Run one plan action and go back to its date, with the rule it broke if it broke one."""
        user = need(request, planner_only=True)
        plan = db.plan(plan_id)
        if not plan:
            raise HTTPException(404, "That plan is gone.")
        try:
            fn(user)
        except PlanError as exc:
            return back(request, plan_path(plan["date"]), error=str(exc))
        return back(request, plan_path(plan["date"]), message=done)

    @app.post("/plan/{plan_id}/decide")
    def plan_decide(request: Request, plan_id: int):
        return act(request, plan_id, lambda u: planner.decide(plan_id, u["id"]),
                   "Decided. Confirm the hours, talk it over, then tap Discussed.")

    @app.post("/plan/{plan_id}/reopen")
    def plan_reopen(request: Request, plan_id: int):
        return act(request, plan_id, lambda u: planner.reopen(plan_id), "Reopened.")

    @app.post("/plan/{plan_id}/reroll")
    def plan_reroll(request: Request, plan_id: int, reason: str = Form("")):
        return act(request, plan_id, lambda u: planner.reroll(plan_id, u["id"], reason or None),
                   "Here is a different one.")

    @app.post("/plan/{plan_id}/turn-down")
    def plan_turn_down(request: Request, plan_id: int, reason: str = Form(...)):
        return act(request, plan_id, lambda u: planner.turn_down(plan_id, reason, u["id"]),
                   "Noted. That feeds what the planner learns.")

    @app.post("/plan/{plan_id}/discuss")
    def plan_discuss(request: Request, plan_id: int):
        return act(request, plan_id, lambda u: planner.discuss(plan_id, u["id"]),
                   "Marked as discussed. It is on the household page now.")

    @app.post("/plan/{plan_id}/backup")
    def plan_backup(request: Request, plan_id: int):
        return act(request, plan_id, lambda u: planner.use_backup(plan_id, u["id"]), "Switched to the backup.")

    @app.post("/plan/{plan_id}/check-hours")
    def plan_check_hours(request: Request, plan_id: int):
        need(request, planner_only=True)
        plan = db.plan(plan_id)
        if not plan:
            raise HTTPException(404, "That plan is gone.")
        ok, why = planner.places.available()
        if not ok:
            return back(request, plan_path(plan["date"]) + "#plan", error=f"Hours were not looked up: {why}.")
        problems = planner.check_hours(plan_id)
        return back(request, plan_path(plan["date"]) + "#plan",
                    message="" if problems else "Hours checked on Google Maps.", error=" ".join(problems))

    @app.post("/plan/skip")
    def plan_skip(request: Request, date: str = Form(...), reason: str = Form("")):
        user = need(request, planner_only=True)
        day = parse_day(date)
        planner.skip(day, user["id"], reason if reason in TURN_DOWN_REASONS else None)
        return back(request, plan_path(day), message="Skipped. No outing that day.")

    @app.post("/plan/unskip")
    def plan_unskip(request: Request, date: str = Form(...)):
        need(request, planner_only=True)
        day = parse_day(date)
        planner.unskip(day)
        return back(request, plan_path(day), message="Back on.")

    @app.post("/stop/{stop_id}/confirm")
    def stop_confirm(request: Request, stop_id: int, confirmed: str = Form("")):
        need(request, planner_only=True)
        stop = db.one("SELECT s.*, p.date FROM stops s JOIN plans p ON p.id = s.plan_id WHERE s.id = ?", [stop_id])
        if not stop:
            raise HTTPException(404, "That stop is gone.")
        planner.confirm_hours(stop_id, confirmed == "1")
        return back(request, plan_path(stop["date"]) + "#plan")

    @app.get("/plan/{plan_id}/swap/{index}", response_class=HTMLResponse)
    def swap_form(request: Request, plan_id: int, index: int):
        user = need(request, planner_only=True)
        plan = decorate(db.plan(plan_id))
        if not plan or not 0 <= index < len(plan["stops"]):
            raise HTTPException(404, "That stop is gone.")
        try:
            choices = planner.swap_choices(plan_id, index)
        except PlanError as exc:
            return back(request, plan_path(plan["date"]), error=str(exc))
        rows = []
        for draft in choices:
            new = next(s for s in draft.stops if s.idea_id not in [x["idea_id"] for x in plan["stops"]])
            rows.append({"idea_id": new.idea_id, "name": new.name, "town": new.town, "cost": new.cost,
                         "covered_by": new.covered_by, "total": draft.cost, "home": draft.home,
                         "leave": draft.leave, "reason": draft.reasons[0] if draft.reasons else ""})
        return page(request, "swap.html", user, plan=plan, index=index, stop=plan["stops"][index], rows=rows)

    @app.post("/plan/{plan_id}/swap")
    def swap(request: Request, plan_id: int, index: int = Form(...), idea_id: int = Form(...)):
        return act(request, plan_id, lambda u: planner.swap(plan_id, index, idea_id, u["id"]), "Swapped.")

    @app.post("/plan/chat")
    def plan_chat(request: Request, date: str = Form(...), text: str = Form(...)):
        user = need(request)
        r = planner.rules()
        if user["role"] != "planner" and not r.household_chat:
            raise HTTPException(403, "The planning chat is for the person who plans.")
        day = parse_day(date)
        if not text.strip():
            raise HTTPException(400, "Say something first.")
        out = claude.chat(day, user, text)
        if "json" in request.headers.get("accept", ""):
            return JSONResponse(out)
        return back(request, plan_path(day) + "#chat")

    # --- wrap-up ------------------------------------------------------------------------------

    @app.get("/wrapup/{plan_id}", response_class=HTMLResponse)
    def wrapup_form(request: Request, plan_id: int):
        user = need(request, planner_only=True)
        plan = decorate(db.plan(plan_id))
        if not plan or plan["status"] not in ("decided", "discussed", "done"):
            raise HTTPException(404, "There is nothing to wrap up there.")
        return page(request, "wrapup.html", user, plan=plan)

    @app.post("/wrapup/{plan_id}")
    def wrapup(request: Request, plan_id: int, actual_cost: float = Form(...), rating_kids: int = Form(0),
               rating_adults: int = Form(0), repeat: str = Form(""), note: str = Form("")):
        user = need(request, planner_only=True)
        try:
            planner.wrap_up(plan_id, actual_cost=actual_cost, rating_kids=rating_kids or None,
                            rating_adults=rating_adults or None,
                            repeat={"yes": True, "no": False}.get(repeat), note=note, user_id=user["id"])
        except PlanError as exc:
            return back(request, f"/wrapup/{plan_id}", error=str(exc))
        return back(request, "/", message="Logged. Budget, visits and passes are up to date.")

    # --- idea bank and quick add --------------------------------------------------------------

    @app.get("/ideas", response_class=HTMLResponse)
    def ideas(request: Request, town: str = "", role: str = "", cost: str = "", month: int = 0,
              visited: str = "", status: str = "active", q: str = ""):
        user = need(request, planner_only=True)
        r = planner.rules()
        rows = db.ideas()
        queue = {i["id"] for i in verification_queue(db, planner.today(), r.verify_months)}
        counts = {"inbox": sum(1 for i in rows if i["status"] == "inbox"), "verify": len(queue)}
        towns = sorted({i["town"] for i in rows if i["town"]})

        def keep(i: dict) -> bool:
            if status == "verify":
                if i["id"] not in queue:
                    return False
            elif status != "all" and i["status"] != status:
                return False
            if town and i["town"] != town:
                return False
            if role and i["role"] != role:
                return False
            if q and q.lower() not in f"{i['name']} {i['notes']} {i['category']}".lower():
                return False
            if visited == "yes" and not i["visit_count"]:
                return False
            if visited == "no" and i["visit_count"]:
                return False
            if month and i["months"] and str(month) not in i["months"].split(","):
                return False
            if cost == "free" and i["cost"] != 0:
                return False
            if cost == "cheap" and not (i["cost"] is not None and i["cost"] <= r.cheap_threshold):
                return False
            if cost == "unknown" and i["cost"] is not None:
                return False
            return not (cost == "paid" and (i["cost"] is None or i["cost"] <= r.cheap_threshold))

        shown = [i for i in rows if keep(i)]
        for i in shown:
            i["needs_check"] = i["id"] in queue
        return page(request, "ideas.html", user, ideas=shown, towns=towns, counts=counts, total=len(rows),
                    f={"town": town, "role": role, "cost": cost, "month": month, "visited": visited,
                       "status": status, "q": q})

    def idea_form_fields(form: dict) -> dict:
        def number(key: str, kind=float):
            raw = str(form.get(key, "")).strip().replace("$", "")
            return kind(raw) if raw != "" else None

        months = ",".join(sorted({m for m in form.getlist("months") if m.isdigit()}, key=int))
        try:
            hours = parse_hours(str(form.get("hours", "")).strip())
        except ValueError as exc:
            raise PlanError(f"Hours: {exc}. Try 'daily 09:00-17:00' or 'Tue-Sat 10:00-17:00'.") from exc
        return {
            "name": str(form.get("name", "")).strip(), "town": str(form.get("town", "")).strip(),
            "area": str(form.get("area", "")).strip(), "address": str(form.get("address", "")).strip(),
            "drive": number("drive", int), "role": form.get("role", "kids"),
            "category": str(form.get("category", "")).strip().lower(), "cost": number("cost"),
            "cost_notes": str(form.get("cost_notes", "")).strip(), "equipment": form.get("equipment", ""),
            "setting": form.get("setting", "indoor"), "months": months,
            "season_start": str(form.get("season_start", "")).strip() or None,
            "season_end": str(form.get("season_end", "")).strip() or None,
            "event_date": str(form.get("event_date", "")).strip() or None, "hours": hours,
            "minutes": number("minutes", int) or 90, "url": str(form.get("url", "")).strip(),
            "favorite": form.get("favorite") == "1", "notes": str(form.get("notes", "")).strip(),
        }

    @app.get("/ideas/{idea_id}", response_class=HTMLResponse)
    def idea_view(request: Request, idea_id: int):
        user = need(request, planner_only=True)
        idea = db.idea(idea_id)
        if not idea:
            raise HTTPException(404, "That idea is gone.")
        covers = [c for c in db.pass_ideas() if c["idea_id"] == idea_id]
        cache = idea["places"] if isinstance(idea.get("places"), dict) else None
        fresh = bool(cache) and cache.get("matched") and not cache.get("expired") and \
            is_fresh(cache, planner.today(), planner.rules().places_fresh_days)
        return page(request, "idea.html", user, idea=idea, visits=db.idea_visits(idea_id), covers=covers,
                    equipment=db.equipment(), towns=db.towns(), looked_up=cache, looked_up_fresh=fresh,
                    maps_ok=planner.places.available()[0])

    @app.post("/ideas/{idea_id}")
    async def idea_save(request: Request, idea_id: int):
        need(request, planner_only=True)
        form = await request.form()
        try:
            fields = idea_form_fields(form)
        except (PlanError, ValueError) as exc:
            return back(request, f"/ideas/{idea_id}", error=str(exc))
        if not fields["name"]:
            return back(request, f"/ideas/{idea_id}", error="An idea needs a name.")
        before = db.idea(idea_id)
        if before and fields["cost"] != before["cost"]:
            fields["cost_source"] = ""  # a person typed this price: lookups leave it alone from now on
        db.update_idea(idea_id, **fields)
        return back(request, f"/ideas/{idea_id}", message="Saved.")

    @app.post("/ideas/{idea_id}/action")
    def idea_action(request: Request, idea_id: int, do: str = Form(...), visit_date: str = Form(""),
                    search_as: str = Form("")):
        need(request, planner_only=True)
        idea = db.idea(idea_id)
        if not idea:
            raise HTTPException(404, "That idea is gone.")
        today = planner.today().isoformat()
        if do == "verify":
            db.update_idea(idea_id, verified_on=today)
            message = "Stamped as verified today."
        elif do in {"pause", "retire", "activate"}:
            db.update_idea(idea_id, status={"pause": "paused", "retire": "retired", "activate": "active"}[do])
            message = "Updated."
        elif do == "approve":
            db.update_idea(idea_id, status="active", verified_on=None)
            message = "Approved into the idea bank. Check its hours and price before first use."
        elif do == "reject":
            db.run("DELETE FROM ideas WHERE id = ? AND status = 'inbox'", [idea_id])
            return back(request, "/ideas?status=inbox", message="Removed from the inbox.")
        elif do == "visit":
            db.add_visit(idea_id, parse_day(visit_date).isoformat(), source="manual")
            message = "Visit added."
        elif do == "lookup":
            try:
                cache = planner.places.refresh(idea, search_as=search_as.strip()[:120])
            except PlacesError as exc:
                return back(request, f"/ideas/{idea_id}", error=str(exc))
            message = (f"Linked to {cache.get('name')} on Google Maps." if cache.get("matched")
                       else "Google Maps has no clear match for that name and town.")
        elif do == "unlink":
            db.update_idea(idea_id, place_id=None,
                           places={"matched": False, "blocked": True, "fetched_on": today})
            message = "Unlinked. It will not be linked again unless you look it up yourself."
        else:
            raise HTTPException(400, "Unknown action.")
        return back(request, f"/ideas/{idea_id}", message=message)

    @app.get("/add", response_class=HTMLResponse)
    def add_form(request: Request):
        user = need(request)
        return page(request, "add.html", user, towns=[t["name"] for t in db.towns()])

    @app.post("/add")
    def add(request: Request, name: str = Form(...), town: str = Form(""), url: str = Form(""),
            role: str = Form("kids")):
        user = need(request)
        name = name.strip()
        if not name:
            return back(request, "/add", error="An idea needs a name.")
        if role not in ROLES:
            role = "kids"
        idea_id = db.add_idea(name=name, town=town.strip(), url=url.strip(), role=role, source="manual",
                              cost=None, created_by=user["id"])
        target = f"/ideas/{idea_id}" if user["role"] == "planner" else "/add"
        return back(request, target, message=f"Saved {name}. Price and hours can be filled in later.")

    # --- surprise me --------------------------------------------------------------------------

    @app.get("/surprise", response_class=HTMLResponse)
    def surprise_form(request: Request):
        return page(request, "surprise.html", need(request), result=None, mode="now", exclude="")

    @app.post("/surprise", response_class=HTMLResponse)
    def surprise(request: Request, mode: str = Form("now"), exclude: str = Form(""),
                 skip_event: int = Form(0)):
        user = need(request)
        mode = mode if mode in {"now", "tonight"} else "now"
        if skip_event:
            db.run("UPDATE events SET outcome = 'skipped', outcome_at = ? WHERE id = ? AND kind = 'surprise' "
                   "AND outcome = 'shown'", [planner.now().isoformat(), skip_event])
        barred = [int(x) for x in exclude.split(",") if x.strip().isdigit()]
        result = claude.surprise(user, mode, barred)
        if result:
            barred += list(result["draft"].idea_ids)
            idea = db.idea(result["draft"].idea_ids[0])
            result = {**result, "idea": idea, "stop": result["draft"].stops[0]}
        return page(request, "surprise.html", user, result=result, mode=mode, asked=True,
                    exclude=",".join(str(i) for i in barred))

    @app.post("/surprise/{event_id}/{outcome}")
    def surprise_outcome(request: Request, event_id: int, outcome: str):
        need(request)
        if outcome not in {"accepted", "skipped"}:
            raise HTTPException(400, "Unknown outcome.")
        db.run("UPDATE events SET outcome = ?, outcome_at = ? WHERE id = ? AND kind = 'surprise'",
               [outcome, planner.now().isoformat(), event_id])
        message = "Have fun." if outcome == "accepted" else "Maybe another time."
        return back(request, "/surprise", message=message)

    # --- what I've learned --------------------------------------------------------------------

    @app.get("/learned", response_class=HTMLResponse)
    def learned(request: Request):
        user = need(request, planner_only=True)
        return page(request, "learned.html", user, notes=db.notes(), changes=db.note_changes(60),
                    stats=learning.stats(db), reasons=learning.turn_down_counts(db),
                    min_evidence=planner.rules().note_min_evidence)

    @app.post("/learned/add")
    def learned_add(request: Request, text: str = Form(...)):
        user = need(request, planner_only=True)
        if text.strip():
            learning.remember(db, planner.rules(), text.strip(), user["name"])
        return back(request, "/learned", message="Pinned.")

    @app.post("/learned/{note_id}/{do}")
    def learned_action(request: Request, note_id: int, do: str, text: str = Form("")):
        user = need(request, planner_only=True)
        r = planner.rules()
        if do == "edit" and text.strip():
            learning.edit_note(db, r, note_id, user["name"], text=text)
        elif do in {"pin", "unpin"}:
            learning.set_pinned(db, r, note_id, user["name"], do == "pin")
        elif do == "delete":
            learning.delete_note(db, note_id, user["name"])
        else:
            raise HTTPException(400, "Unknown action.")
        return back(request, "/learned", message={"delete": "Deleted. It will not be re-learned from the "
                                                            "same evidence."}.get(do, "Updated."))

    @app.post("/learned-undo/{change_id}")
    def learned_undo(request: Request, change_id: int):
        user = need(request, planner_only=True)
        done = learning.undo(db, change_id, user["name"])
        return back(request, "/learned", message="Undone." if done else "", error="" if done else "Already undone.")

    # --- first-run setup ----------------------------------------------------------------------

    def start_do(request: Request, anchor: str, fn) -> RedirectResponse:
        """Run one setup step and go back to the checklist, with the reason if it could not be done."""
        need(request, planner_only=True)
        try:
            message = fn()
        except setup_mod.SetupError as exc:
            return back(request, f"/start#{anchor}", error=str(exc))
        return back(request, f"/start#{anchor}", message=message)

    @app.get("/start", response_class=HTMLResponse)
    def start(request: Request):
        user = need(request, planner_only=True)
        r = planner.rules()
        steps = setup_mod.progress(db, settings, r)
        ok, why = claude.available()
        return page(
            request, "start.html", user, steps={s["key"]: s for s in steps}, step_list=steps,
            complete=setup_mod.is_complete(steps), r=r, done_count=sum(1 for s in steps if s["done"]),
            family=[*(r.family or []), {}, {}], towns=db.towns(), passes=db.passes(),
            equipment=db.equipment(), presets=setup_mod.EQUIPMENT_PRESETS, people=db.users(),
            ideas=len(db.ideas(["active"])), inbox=len(db.ideas(["inbox"])), claude_ok=ok, claude_why=why,
            maps_key=bool(settings.maps_key), attribution=ATTRIBUTION,
            typed_towns=sum(1 for t in db.towns() if setup_mod.typed(t) and t["lat"] is not None),
            can_find=bool(settings.nominatim_url), can_route=bool(settings.valhalla_url),
        )

    @app.post("/start/family")
    async def start_family(request: Request):
        form = await request.form()
        people = [{"name": n, "role": ro, "born": b} for n, ro, b in
                  zip(form.getlist("name"), form.getlist("role"), form.getlist("born"), strict=False)]
        return start_do(request, "family", lambda: f"Saved {setup_mod.set_family(db, people)} people.")

    @app.post("/start/home")
    def start_home(request: Request, q: str = Form(...), replace: str = Form("")):
        def run() -> str:
            found = setup_mod.set_home(db, geo, q, replace=replace == "1")
            extra = f" Drive times worked out for {found['updated']} towns." if found["updated"] else ""
            kept = f" Kept the {found['kept']} drive times already typed in." if found["kept"] else ""
            return f"Home is {found['name']} ({found['label']}).{extra}{kept}"
        return start_do(request, "home", run)

    @app.post("/start/rhythm")
    async def start_rhythm(request: Request):
        need(request, planner_only=True)
        form = await request.form()
        errors = []
        for key in ("monthly_budget", "leave_earliest", "leave_latest", "home_by", "out_of_town_min",
                    "out_of_town_max", "nap_stretch_per_month"):
            spec = rules_mod.BY_KEY[key]
            if form.get(key) in (None, ""):
                continue
            try:
                value = rules_mod.coerce(spec, form.get(key))
            except (ValueError, TypeError) as exc:
                errors.append(f"{spec.label}: {exc}")
                continue
            if value == spec.default:
                db.clear_setting(key)
            else:
                db.set_setting(key, value)
        if errors:
            return back(request, "/start#rhythm", error=" ".join(errors))
        setup_mod.mark(db, "rhythm")
        return back(request, "/start#rhythm", message="Saved. Every other house rule is under Settings.")

    @app.post("/start/town")
    def start_town(request: Request, name: str = Form(...), region: str = Form(""), in_town: str = Form("")):
        def run() -> str:
            town = setup_mod.add_town(db, geo, name, region=region, in_town=in_town == "1")
            drive = (f"{town['drive']} minutes from home" if town["drive"] is not None
                     else "drive time not worked out yet")
            return f"Added {town['name']} ({town['label']}): {drive}."
        return start_do(request, "towns", run)

    @app.post("/start/drives")
    def start_drives(request: Request, replace: str = Form("")):
        def run() -> str:
            result = setup_mod.recompute_drives(db, geo, planner.rules(), replace=replace == "1")
            missing = f" No location yet for: {', '.join(result['missing'])}." if result["missing"] else ""
            kept = f" Kept the {result['kept']} typed in." if result["kept"] else ""
            return f"Drive times worked out for {result['updated']} towns.{kept}{missing}"
        return start_do(request, "towns", run)

    @app.post("/start/equipment")
    def start_equipment(request: Request, preset: str = Form(""), name: str = Form("")):
        def run() -> str:
            added = setup_mod.add_equipment(db, preset, name)
            return f"Added {added}. Its season and weather limits are under Settings."
        return start_do(request, "equipment", run)

    @app.post("/start/find")
    def start_find(request: Request):
        need(request, planner_only=True)
        result = claude.discover(seed=True)
        if not result["used"]:
            return back(request, "/start#ideas", error=result["note"])
        if not result["found"]:
            return back(request, "/start#ideas", error="The search found nothing new to add.")
        return back(request, "/ideas?status=inbox",
                    message=f"{result['found']} places found. Approve the ones you want in the idea bank.")

    @app.post("/start/skip/{step}")
    def start_skip(request: Request, step: str):
        need(request, planner_only=True)
        if step not in {"rhythm", "towns", "passes", "equipment", "people", "lookups"}:
            raise HTTPException(404, "No such step.")
        setup_mod.mark(db, step)
        return back(request, "/start")

    # --- settings -----------------------------------------------------------------------------

    @app.get("/settings", response_class=HTMLResponse)
    def settings_view(request: Request):
        user = need(request, planner_only=True)
        r = planner.rules()
        month = planner.today().strftime("%Y-%m")
        ok, why = claude.available()
        coverage = db.pass_ideas()
        for row in coverage:
            used = (row["visits_logged"] or 0) + (row["visits_adjust"] or 0)
            row["used"] = used
            row["left"] = None if row["visits_allowed"] is None else max(row["visits_allowed"] - used, 0)
        feed = f"{settings.public_url or str(request.base_url).rstrip('/')}/calendar.ics?token={ics.feed_token(db)}"
        return page(
            request, "settings.html", user, groups=rules_mod.GROUPS, specs=rules_mod.SPECS, values=r.as_dict(),
            changed=r.changed(), blackouts=db.blackouts(planner.today().isoformat()), passes=db.passes(),
            coverage=coverage, equipment=db.equipment(), people=db.users(), towns=db.towns(),
            ideas=db.ideas(["active", "paused"]), spend=claude.spend(), cap=r.api_cap, usage=db.usage_by_job(month),
            claude_ok=ok, claude_why=why, key_set=bool(settings.api_key), feed=feed, runs=db.job_runs(15),
            notifications=db.notifications(limit=12), schedule=SCHEDULE, ntfy=bool(settings.ntfy_url),
            reflections=len(daily.schedule(db)), daily_push=bool(settings.daily_ntfy_url and settings.scheduler),
            budget_configured=bool(settings.budget_file),
            warnings=pass_warnings(db, planner.today(), r.pass_warn_days),
            to_verify=len(verification_queue(db, planner.today(), r.verify_months)),
            maps_key=bool(settings.maps_key), maps_ok=planner.places.available(),
            maps_calls=planner.places.calls_this_month(), maps_cap=r.places_monthly_cap,
            maps_linked=sum(1 for i in db.ideas(["active", "paused"]) if i.get("place_id")),
            drives_ok=planner.routes.available(), drives_problem=planner.routes.problem,
            drives_calls=planner.routes.asked_this_month(), drives_cap=r.routes_monthly_cap,
        )

    @app.post("/settings/rules")
    async def settings_rules(request: Request):
        need(request, planner_only=True)
        form = await request.form()
        group = form.get("group")
        errors = []
        for spec in rules_mod.SPECS:
            if spec.group != group:
                continue
            raw = form.get(spec.key)
            if spec.kind == "bool":
                raw = "1" if raw == "1" else "0"
            if raw is None:
                continue
            try:
                value = rules_mod.coerce(spec, raw)
            except (ValueError, TypeError) as exc:
                errors.append(f"{spec.label}: {exc}")
                continue
            if value == spec.default:
                db.clear_setting(spec.key)
            else:
                db.set_setting(spec.key, value)
        if errors:
            return back(request, "/settings", error=" ".join(errors))
        return back(request, f"/settings#{quote(str(group))}", message=f"{group} saved.")

    @app.post("/settings/blackout")
    def settings_blackout(request: Request, date: str = Form(""), reason: str = Form(""),
                          effect: str = Form("no_outing"), delete: int = Form(0)):
        need(request, planner_only=True)
        if delete:
            db.run("DELETE FROM blackouts WHERE id = ?", [delete])
            return back(request, "/settings#blackouts", message="Removed.")
        if effect not in EFFECTS:
            raise HTTPException(400, "Unknown effect.")
        db.insert("blackouts", date=parse_day(date).isoformat(), reason=reason.strip(), effect=effect)
        return back(request, "/settings#blackouts", message="Blackout date added.")

    @app.post("/settings/pass")
    def settings_pass(request: Request, id: int = Form(0), name: str = Form(""), kind: str = Form("membership"),
                      people: str = Form(""), start_date: str = Form(""), expiry_date: str = Form(""),
                      held: str = Form(""), cost: str = Form(""), notes: str = Form(""), delete: str = Form(""),
                      next: str = Form("")):
        need(request, planner_only=True)
        if delete and id:
            db.run("DELETE FROM pass_ideas WHERE pass_id = ?", [id])
            db.run("DELETE FROM passes WHERE id = ?", [id])
            return back(request, "/settings#passes", message="Removed.")
        if not name.strip():
            return back(request, "/settings#passes", error="A pass needs a name.")
        fields = {
            "name": name.strip(), "kind": kind if kind in {"membership", "pass"} else "membership",
            "people": people.strip(), "start_date": start_date or None, "expiry_date": expiry_date or None,
            "held": held == "1", "cost": float(cost) if cost.strip() else None, "notes": notes.strip(),
        }
        if id:
            db.update("passes", id, **fields)
        else:
            from .db import slug
            db.insert("passes", key=f"{slug(name)}-{planner.now():%H%M%S}", **fields)
        return back(request, "/start#passes" if next == "start" else "/settings#passes", message="Saved.")

    @app.post("/settings/cover")
    def settings_cover(request: Request, pass_id: int = Form(0), idea_id: int = Form(0),
                       coverage: str = Form("free"), price: str = Form(""), visits: str = Form(""),
                       delete: int = Form(0)):
        need(request, planner_only=True)
        if delete:
            db.run("DELETE FROM pass_ideas WHERE id = ?", [delete])
            return back(request, "/settings#passes", message="Removed.")
        if coverage not in {"free", "half", "price"} or not pass_id or not idea_id:
            raise HTTPException(400, "Pick a pass, an idea and what it covers.")
        db.insert("pass_ideas", pass_id=pass_id, idea_id=idea_id, coverage=coverage,
                  price=float(price) if price.strip() else None, visits_allowed=int(visits) if visits.strip() else None)
        return back(request, "/settings#passes", message="Coverage added.")

    @app.post("/settings/equipment/{gear_id}")
    def settings_equipment(request: Request, gear_id: int, months: list[str] = Form([]),
                           min_feels_like: str = Form(""), max_wind: str = Form(""), dry: str = Form(""),
                           no_storms: str = Form(""), travels: str = Form(""), owned: str = Form(""),
                           packing: str = Form(""), notes: str = Form("")):
        need(request, planner_only=True)
        db.update(
            "equipment", gear_id, months=",".join(sorted({m for m in months if m.isdigit()}, key=int)),
            min_feels_like=int(min_feels_like) if min_feels_like.strip() else None,
            max_wind=int(max_wind) if max_wind.strip() else None, dry=dry == "1", no_storms=no_storms == "1",
            travels=travels == "1", owned=owned == "1",
            packing=[p.strip() for p in packing.split(",") if p.strip()], notes=notes.strip())
        return back(request, "/settings#equipment", message="Saved.")

    @app.post("/settings/person")
    def settings_person(request: Request, name: str = Form(...), identity: str = Form(""),
                        role: str = Form("household"), password: str = Form(""), delete: int = Form(0),
                        next: str = Form("")):
        user = need(request, planner_only=True)
        if delete:
            if delete == user["id"]:
                return back(request, "/settings#people", error="You cannot remove yourself.")
            db.run("DELETE FROM users WHERE id = ?", [delete])
            return back(request, "/settings#people", message="Removed.")
        if settings.auth == "local" and password and len(password) < 8:
            return back(request, "/settings#people", error="Use a password of at least 8 characters.")
        db.upsert_user(name.strip(), role if role in {"planner", "household"} else "household",
                       identity.strip() or None, auth.hash_password(password) if password else None)
        return back(request, "/start#people" if next == "start" else "/settings#people", message="Saved.")

    @app.post("/settings/town")
    def settings_town(request: Request, name: str = Form(...), region: str = Form(""), drive: str = Form(""),
                      lat: str = Form(""), lon: str = Form("")):
        need(request, planner_only=True)
        try:
            minutes = int(drive) if drive.strip() else None
            before = db.town(name.strip())
            typed = minutes is not None and (before is None or before["drive"] != minutes)
            db.upsert_town(name.strip(), region.strip() or None, minutes,
                           float(lat) if lat.strip() else None, float(lon) if lon.strip() else None,
                           drive_source="person" if typed else None)  # a typed drive is never recomputed
        except ValueError:
            return back(request, "/settings#towns", error="Drive minutes and coordinates must be numbers.")
        return back(request, "/settings#towns", message="Saved.")

    @app.post("/settings/run/{job}")
    def settings_run(request: Request, job: str):
        need(request, planner_only=True)
        if job not in SCHEDULE:
            raise HTTPException(404, "No such job.")
        try:
            detail = jobs.run(job)
            db.record_job(job, f"manual:{planner.now():%Y-%m-%dT%H:%M:%S}", "ok", detail)
        except Exception as exc:  # show the failure instead of a blank error page
            log.exception("manual job %s failed", job)
            db.record_job(job, f"manual:{planner.now():%Y-%m-%dT%H:%M:%S}", "failed", str(exc))
            return back(request, "/settings#jobs", error=f"{job} failed: {exc}")
        return back(request, "/settings#jobs", message=f"{job}: {detail}"[:300])

    @app.post("/notifications/read")
    def notifications_read(request: Request):
        """The bell: mark the nudges as read and show them."""
        need(request, planner_only=True)
        db.run("UPDATE notifications SET read_at = ? WHERE read_at IS NULL", [planner.now().isoformat()])
        return back(request, "/settings#jobs")

    # --- feeds and app shell ------------------------------------------------------------------

    @app.get("/calendar.ics")
    def calendar(token: str = ""):
        if not token or token != ics.feed_token(db):
            raise HTTPException(403, "The calendar link is not right. Copy it again from Settings.")
        return Response(ics.build_feed(db, settings.tz), media_type="text/calendar; charset=utf-8")

    @app.get("/healthz")
    def healthz():
        return {"ok": True, "version": __version__, "ideas": int(db.value("SELECT COUNT(*) FROM ideas", default=0))}

    @app.get("/api/status")
    def status(request: Request):
        need(request)
        saturday = planner.this_saturday()
        current = planner.current(saturday)
        ok, why = claude.available()
        return {"saturday": saturday.isoformat(), "status": current["status"] if current else
                ("proposed" if planner.options(saturday) else "none"), "claude": ok, "claude_note": why}

    @app.get("/manifest.webmanifest")
    def manifest(request: Request):
        b = base(request)
        return JSONResponse({
            "name": "Saturday Planner", "short_name": "Saturday", "id": f"{b}/", "start_url": f"{b}/today",
            "scope": f"{b}/", "display": "standalone", "background_color": "#f6f1e7", "theme_color": "#f6f1e7",
            "icons": [
                {"src": f"{b}/static/icon-192.png", "sizes": "192x192", "type": "image/png"},
                {"src": f"{b}/static/icon-512.png", "sizes": "512x512", "type": "image/png"},
                {"src": f"{b}/static/icon-maskable.png", "sizes": "512x512", "type": "image/png",
                 "purpose": "maskable"},
            ],
        }, media_type="application/manifest+json")

    @app.get("/sw.js")
    def service_worker():
        return PlainTextResponse((HERE / "static" / "sw.js").read_text(encoding="utf-8"),
                                 media_type="application/javascript", headers={"Cache-Control": "no-cache"})

    return app
