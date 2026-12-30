"""Private pages and owner-scoped form actions for the everyday planner."""

from datetime import date, timedelta

from fastapi import Form, HTTPException, Request

from . import care, commonplace, daily, day_context, family, openings, routines


def register(app, need, page, back):
    planner = app.state.planner
    db = planner.db
    settings = app.state.settings

    def personal(request, name, user, **kwargs):
        return page(
            request,
            name,
            user,
            tz=settings.tz_name,
            push=bool(settings.daily_ntfy_url and settings.scheduler),
            topics=family.TOPICS,
            kinds=family.KINDS,
            **kwargs,
        )

    def entry_for(owner, item, *, planning=False):
        entry = db.entry(owner, item)
        if not entry or (planning and entry["topic"] == family.MOMENT_TOPIC):
            raise HTTPException(404, "This note is no longer available.")
        return entry

    @app.get("/notebook")
    def notebook(request: Request, edit: int = 0, topic: str = "", view: str = "all"):
        user = need(request, planner_only=True)
        selected = entry_for(user["id"], edit) if edit else None
        return notebook_page(request, user, selected, topic, view)

    def notebook_page(request, user, selected, topic="Remember", view="all", error="", query=""):
        entries = db.notebook(user["id"])
        if selected:
            view = "moments" if selected["topic"] == family.MOMENT_TOPIC else "all"
        if view == "moments":
            entries = [n for n in entries if n["topic"] == family.MOMENT_TOPIC]
        elif view == "pinned":
            entries = [n for n in entries if n["pinned"]]
        elif view == "reminders":
            entries = sorted((n for n in entries if n["remind"] and not n["checked"]), key=lambda n: n["remind"])
        if needle := query.strip().casefold():
            entries = [n for n in entries if needle in " ".join([n["person"], n["topic"], n["body"]]).casefold()]
        return personal(
            request,
            "moments.html" if view == "moments" else "notebook.html",
            user,
            entries=entries,
            show_library=commonplace.enabled(settings, user) and settings.commonplace_url,
            selected=selected,
            view=view,
            topic=topic if topic in family.TOPICS else "Remember",
            query=query,
            error=error,
        )

    @app.post("/notebook/search")
    def search(request: Request, query: str = Form(""), view: str = Form("all")):
        user = need(request, planner_only=True)
        return notebook_page(request, user, None, view=view, query=query)

    @app.post("/notebook/save")
    def save_note(
        request: Request,
        item: int = Form(0),
        person: str = Form(""),
        topic: str = Form("Remember"),
        body: str = Form(""),
        pinned: bool = Form(False),
        day: str = Form(""),
        at: str = Form("09:00"),
        alert: bool = Form(False),
    ):
        user = need(request, planner_only=True)
        try:
            row = family.note(planner.now(), person, topic, body, pinned, day, at, alert)
        except ValueError as exc:
            draft = dict(id=item, person=person, topic=topic, body=body, pinned=pinned,
                         remind=f"{day}T{at}" if day else None, alert=alert)
            return notebook_page(request, user, draft, error=str(exc))
        saved = db.save_entry(user["id"], item, row)
        if not saved:
            raise HTTPException(404, "Note unavailable.")
        if topic == family.MOMENT_TOPIC:
            return back(request, f"/notebook?view=moments#entry-{saved}", message="Moment saved.")
        return back(request, f"/notebook#entry-{saved}", message="Note saved.")

    @app.post("/notebook/{item}/action")
    def note_action(request: Request, item: int, action: str = Form(...), home: bool = Form(False)):
        user = need(request, planner_only=True)
        entry = entry_for(user["id"], item)
        if action in ("keep", "restore"):
            if not db.move_moment(user["id"], item, to_moments=action == "keep"):
                raise HTTPException(409, "Only unpinned Remember notes without reminders can move.")
            if action == "keep":
                return back(request, f"/notebook?view=moments#entry-{item}", message="Saved to Little moments.")
            return back(request, f"/notebook#entry-{item}", message="Moved back to notes.")
        if entry["topic"] == family.MOMENT_TOPIC:
            if action == "copy":
                if not commonplace.enabled(settings, user) or request.headers.get("sec-fetch-site") != "same-origin":
                    raise HTTPException(403, "Copy this moment from your private notebook.")
                if not commonplace.copy_moment(settings, user, entry):
                    return back(request, f"/notebook?edit={item}#write",
                                error="Copy not confirmed. Check the Saturday connection in Commonplace.")
                return back(request, "/notebook?view=moments", message="Moment copied to Commonplace.")
            if action != "delete":
                raise HTTPException(400, "Little moments stay in your notebook.")
            db.entry_action(user["id"], item, action)
            return back(request, "/notebook?view=moments", message="Moment deleted.")
        if action == "copy" and entry["topic"] == "Interest":
            # The only way a preference reaches Commonplace: a person pressing this button.
            if not commonplace.enabled(settings, user) or request.headers.get("sec-fetch-site") != "same-origin":
                raise HTTPException(403, "Approve this preference from your private notebook.")
            if not commonplace.copy_moment(settings, user, entry):
                return back(request, f"/notebook?edit={item}#write",
                            error="Copy not confirmed. Check the Saturday connection in Commonplace.")
            return back(request, "/notebook", message="Preference kept in Commonplace.")
        if action not in ("done", "undo", "snooze", "pin", "delete"):
            raise HTTPException(400, "Choose a note action.")
        tomorrow = planner.today() + timedelta(days=1)
        at = entry["remind"][11:] if entry["remind"] else "09:00"
        db.entry_action(user["id"], item, action, f"{tomorrow}T{at}")
        return back(request, "/today#follow" if home else "/notebook")

    @app.get("/time")
    def family_time(request: Request, edit: int = 0, note: int = 0, kind: str = "Date", day: str = ""):
        user = need(request, planner_only=True)
        owner = user["id"]
        selected = db.block(owner, edit) if edit else None
        if edit and not selected:
            raise HTTPException(404, "Time unavailable.")
        source = entry_for(owner, note, planning=True) if note else None
        return time_page(request, user, selected, source, kind, day)

    def time_page(request, user, selected, source=None, kind="Date", day="", error=""):
        today = planner.today()
        rows = db.family_time(user["id"], date.min, date.max)
        upcoming = family.conflicts(db, [r for r in rows if r["day"] >= today.isoformat() and not r["finished"]])
        context = day_context.read(settings, user["id"], planner.now())
        care.clashes(upcoming, context)
        proposals = openings.proposals(db, settings, user["id"], planner.now(), context)
        if request.query_params.get("draft") and selected is None and source is None:
            selected = next((p for p in proposals if p["kind"] == kind and p["day"] == day), None)
            if not selected:
                error = "That opening has changed. Check the calendar and choose a new time."
                day = ""
        recent = [r for r in reversed(rows) if r["day"] < today.isoformat() or r["finished"]]
        return personal(
            request,
            "time.html",
            user,
            selected=selected,
            upcoming=upcoming,
            recent=recent,
            proposals=proposals,
            error=error,
            source=source,
            chosen=kind if kind in family.KINDS else "Date",
            start_day=day or today.isoformat(),
            coverage=family.COVERAGE,
            guidance=commonplace.summary(settings, user) or {},
            repeats=family.REPEATS,
            saturday=planner.this_saturday(),
            gift=family.budget(settings.budget_file, planner.now(), "gifts", today),
        )

    @app.post("/time/save")
    def save_time(
        request: Request,
        item: int = Form(0),
        kind: str = Form(...),
        title: str = Form(...),
        day: str = Form(...),
        at: str = Form(...),
        until: str = Form(...),
        detail: str = Form(""),
        coverage: str = Form("Not needed"),
        helper: str = Form(""),
        alternate: str = Form(""),
        alert: bool = Form(False),
        repeat: str = Form("once"),
    ):
        user = need(request, planner_only=True)
        owner = user["id"]
        if item and not db.block(owner, item):
            raise HTTPException(404, "Time unavailable.")
        draft = dict(kind=kind, title=title, day=day, at=at, until=until, detail=detail,
                     coverage=coverage, helper=helper, alternate=alternate, alert=alert,
                     repeat="once" if item else repeat)
        try:
            rows = family.blocks(**draft)
            if family.valid_day(day) < planner.today():
                raise ValueError("Pick today or a later date.")
            if not db.book_time(owner, item, rows):
                raise ValueError("Two times overlap. No changes saved. Pick another time.")
        except ValueError as exc:
            return time_page(request, user, dict(draft, id=item), error=str(exc))
        return back(request, "/time", message="Time saved. No invitations were sent.")

    @app.post("/time/{item}/action")
    def time_action(request: Request, item: int, action: str = Form(...)):
        user = need(request, planner_only=True)
        row = db.block(user["id"], item)
        if not row or action not in ("confirm", "done", "undo", "delete"):
            raise HTTPException(404, "Time unavailable.")
        if action == "done" and row["day"] > planner.today().isoformat():
            raise HTTPException(400, "Wait until the day to mark this complete.")
        db.time_action(user["id"], item, action)
        return back(request, "/time")

    @app.get("/reflect")
    def reflect(request: Request):
        user = need(request, planner_only=True)
        today = planner.today()
        prayers = [n for n in db.notebook(user["id"]) if n["topic"] == "Prayer"]
        return personal(
            request,
            "reflect.html",
            user,
            slots=daily.SLOTS,
            current=daily.current_slot(planner.now()),
            readings=[(s, daily.reading(today, s)) for s in daily.SLOTS],
            practice=daily.PRACTICE,
            rooms=daily.PRAYERS,
            room=today.weekday(),
            prayers=prayers,
            schedule=daily.schedule(db),
            scheduler=settings.scheduler,
        )

    @app.get("/review")
    def review(request: Request):
        user = need(request, planner_only=True)
        owner = user["id"]
        today = planner.today()
        start = today - timedelta(days=6)
        past = db.family_time(owner, start, today)
        this_week = db.family_time(owner, today, today + timedelta(days=6))
        context = day_context.read(settings, owner, planner.now())
        upcoming = [r for r in this_week if not r["finished"]]
        care.clashes(family.conflicts(db, upcoming), context)
        rows = db.routines(owner)
        recent = db.notebook(owner)
        return personal(
            request,
            "review.html",
            user,
            proposals=openings.proposals(db, settings, owner, planner.now(), context),
            openings=care.weekly(this_week),
            solo_planned=any(b["kind"] == "Solo" and date.fromisoformat(b["day"]).weekday() == 5
                             for b in db.family_time(owner, today.replace(day=1), today + timedelta(days=30))
                             if b["day"][:7] == today.isoformat()[:7]),
            upcoming=upcoming,
            confirmed=[r for r in past if r["finished"]],
            uncertain=[r for r in past if not r["finished"] and r["day"] < str(today)],
            meals=[d["day"].strftime("%a") for d in (context or {}).get("days", [])
                   for m in d["meals"] if m["slot"].casefold() in ("supper", "dinner")],
            connected=commonplace.enabled(settings, user),
            needs=[r for r in this_week if r["coverage"] == "Needed" and not r["finished"]],
            unclaimed=[r for r in rows if not r["mine"]],
            agenda=routines.agenda(rows, today),
            minutes=db.completed_effort(owner, today - timedelta(days=6), today),
            follow=family.reminders(recent, today),
            last=max((n for n in recent if n["topic"] == "Weekly review"),
                     key=lambda n: (n["saved"], n["id"]), default=None),
            reviews=planner.needs_wrap_up(),
        )

    @app.post("/today/inventory")
    def add_inventory(request: Request):
        user = need(request, planner_only=True)
        count = db.import_routines(user["id"], family.inventory(planner.today()))
        return back(request, "/today/routines#inventory", message=f"Added {count} unclaimed routines.")

    @app.post("/today/pack")
    def pack(request: Request, plan_id: int = Form(...), index: int = Form(...), done: bool = Form(...)):
        user = need(request, planner_only=True)
        current = family.departure(db, user["id"], planner.current(planner.this_saturday()))
        if not current or plan_id != current["plan_id"] or not 0 <= index < len(current["steps"]):
            return back(request, "/today", error="This plan has changed. Check the new departure details.")
        db.pack(user["id"], plan_id, current["steps"][index]["label"], done)
        return back(request, "/today#leave")

    @app.post("/today/suggest")
    def suggest(
        request: Request,
        gesture: str = Form(...),
        audience: str = Form(...),
        moment: str = Form(...),
        use_ai: bool = Form(False),
        note: int = Form(0),
    ):
        user = need(request, planner_only=True)
        source = entry_for(user["id"], note, planning=True) if note else None
        try:
            choices = family.suggestions(gesture, audience, moment, planner.today())
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        index, by = 0, "Selected locally"
        if use_ai:
            index, by = app.state.claude.choose_gesture([detail for _, detail in choices], moment)
        return personal(
            request,
            "suggest.html",
            user,
            choice=choices[index],
            by=by,
            source=source,
            gesture=gesture,
            audience=audience,
            moment=moment,
        )
