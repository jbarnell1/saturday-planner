"""Choose a single short-lived invitation locally. Never send private inputs to a model."""
import hashlib
import json
from datetime import date, datetime, timedelta

from . import commonplace, daily, day_context, family, routines


def focus(now: datetime, due, blocks, follow, household, library, default, quiet=False, pickup_week=""):
    day = now.date()
    at = now.strftime("%H:%M")
    if quiet or (library or {}).get("paused") or not 6 <= now.hour < 22:
        return None

    def idea(title, detail, why, link="", label=""):
        return dict(title=title, detail=detail, why=why, link=link, label=label)

    def routine(text):
        return next((r for r in due if text in r["title"].casefold()), None)

    def open_task(text):
        r = routine(text)
        return r and r["done_on"] != day.isoformat()

    def task(text, title, detail):
        r = routine(text)
        return idea(title, detail, f'On your schedule · {r["at"]}', f'#routine-{r["id"]}', "See routine")

    current = next(iter((household or {}).get("days", [])), {})
    meals = [m for m in current.get("meals", []) if m["slot"].lower() in ("dinner", "supper")]
    events = current.get("events", [])
    today = [b for b in blocks if b["day"] == day.isoformat()]
    # Don't turn a lapsed pickup, handoff or protected block into an overdue suggestion.
    if "15:55" <= at < "16:31" and open_task("pick up the kids"):
        return task("pick up the kids", "Head out for pickup", "Pick up the kids at 4:30. Bring a snack and water.")
    clashes(today, household)
    for b in today:
        if b["finished"] or b["until"] <= at or b["at"] > (now + timedelta(minutes=75)).strftime("%H:%M"):
            continue
        if b.get("calendar_clash") or b.get("clash"):
            return idea("Check the overlap", "Two plans share this time. Agree on what to move before heading out.",
                        "Calendar · overlapping plans", "/time", "Check times")
        if b["kind"] in ("Creative", "Solo"):
            return idea("Give her the whole stretch", "Take the kids, the questions and the cleanup. "
                        "Let her decide how she wants to spend the time.", f'Protected time · until {b["until"]}',
                        "/time", "See plan")
        if b["kind"] == "Date" and b["coverage"] != "Needed":
            return idea("Take care of the handoff", "Pack what the kids need and handle the details. "
                        "Put your phone away when you get there.", "Date on the calendar", "/time", "See plan")
    if at < "09:00" and open_task("sunday school"):
        return task("sunday school", "Give everyone a little margin", "Get the kids up, pack the bag and find shoes "
                    "before you get ready. Sunday School starts at nine.")
    if "09:45" <= at < "11:50" and open_task("help before"):
        return task("help before", "Make the handoff easy", "Pack the kids’ bags, fill water bottles and find shoes. "
                    "Take care of lunch and cleanup before the 11:50 drop-off.")
    for event in events:
        start, _, end = event["when"].partition(" to ")
        if end and at < "15:00" and start <= "16:30" < end and open_task("pick up the kids"):
            return idea("Double-check the handoff", "A calendar entry overlaps pickup. Confirm who’s driving "
                        "before making other plans.", "Calendar · pickup overlap", "#day-context", "See calendar")
        if end and start <= at < end:
            return None
    tip = (library or {}).get("tip")
    if tip and tip.get("action"):
        action = tip["action"]
        complete = (action in ("dishes", "laundry") and routine(action) and not open_task(action))
        if action == "date" and any(b["kind"] == "Date" for b in blocks):
            complete = True
        if action in ("time", "bedtime") and any(
            b["kind"] in ("Creative", "Solo") and b["finished"] for b in today
        ):
            complete = True
        deadline = {"supper": "18:30", "bedtime": "21:00", "time": "20:00"}.get(action, "21:30")
        if not complete and at < deadline:
            return idea("Follow through", tip["message"], tip["why"])
    if follow and "08:00" <= at < "20:00":
        return idea("Come back to what you heard", "You set aside a note for today. Ask how it went, "
                    "then leave room for the answer.", "From your notebook", "#follow", "Read the note")
    if "15:45" <= at < "17:15" and open_task("weekly review"):
        return task("weekly review", "Make room for a conversation", "Ask when she'd like to talk. "
                    "Start with something you appreciated, then listen without defending.")
    if at < "09:30" and open_task("friday laundry"):
        return task("friday laundry", "Own one whole load", "Learn the settings, wash, dry and put it away. "
                    "Set your own timer so she doesn't have to track it.")
    if "13:00" <= at < "17:00" and open_task("saturday laundry"):
        return task("saturday laundry", "Finish the laundry", "Fold and put everything in its place. "
                    "Start with the pile that’s in the way.")
    if "16:31" <= at < "18:30" and routine("pick up the kids") and open_task("dishes"):
        meal = ("Start " + meals[0]["title"]) if meals else (
            "Get the pizza and movie ready" if routine("pizza and a movie") else "Handle supper")
        return idea("Take the evening shift", meal + ". Own dishes and bedtime too, even if work runs late.",
                    "Workday · after pickup")
    titles = {e.get("title", "").strip().casefold() for e in events}
    cancelled = any("dinner" in t and ("canceled" in t or "cancelled" in t) for t in titles)
    if "17:30" <= at < "19:00" and open_task("monday dinner"):
        if cancelled:
            return idea("Take care of supper", "Check the change of plans and cover supper and cleanup at home.",
                        "Calendar · dinner change", "#day-context", "Check calendar")
        return task("monday dinner", "Take the lead getting out the door", "If family dinner is on, pack the bag "
                    "and get the kids ready. Check the plan before starting supper.")
    if "10:00" <= at < "15:00" and household and household.get("groceries") and routine("friday laundry"):
        try:
            anchor = date.fromisoformat(pickup_week)
        except ValueError:
            anchor = None
        if anchor and (day - anchor).days % 14 == 0:
            return idea("Confirm grocery pickup", "Check the store and pickup window. If lunch won’t work, "
                        "coordinate a Saturday pickup around nap time.", "Pickup week · open grocery list",
                        "#day-context", "See list")
    if "07:00" <= at < "17:00" and tip:
        if tip.get("plan") in ("Date", "Family", "Child") and any(
            b["kind"] == tip["plan"] and not b["finished"] and b["at"] > at for b in today
        ):
            return idea("A free outing together", tip["message"], tip["why"], "/time", "See plan")
        if tip.get("source") == "keeper" and not any(
            not b["finished"] and b["at"] <= at < b["until"] for b in today
        ):
            return idea("A deadline coming up", tip["message"], tip["why"], "/commonplace#week", "Check dates")
    openings = {"sitter available", "babysitter available", "childcare available"}
    if ("08:00" <= at < "17:00" and not any(b["kind"] == "Date" for b in blocks)
            and any(e.get("title", "").strip().casefold() in openings
                    and (" to " not in e["when"] or e["when"].split(" to ")[1] > at) for e in events)):
        return idea("An opening for a date", "Ask if she’d like to go out. Confirm the sitter and plan the details.",
                    "Calendar · possible childcare", "/time#book", "Plan time")
    if "11:00" <= at < "17:00" and not any(b["kind"] == "Date" for b in blocks) and day.weekday() == 3:
        plan = "Pick a place she likes and handle the arrangements."
        if (library or {}).get("free"):
            plan = "Pack snacks from home and choose a free walk together."
        elif (library or {}).get("light"):
            plan = "Choose a short outing nearby and take care of the details."
        return idea("Make time for the two of you", "Check childcare before suggesting a date. " + plan,
                    "No date reserved in the next week",
                    "/time#book", "Plan time")
    if current.get("tip") and "10:00" <= at < "18:30" and not routine("monday dinner"):
        return idea("A hand with the plan", current["tip"], "From your family calendar",
                    "#day-context", "Check the plan")
    if ("07:00" <= at < "17:00" and tip and not tip.get("action") and not tip.get("plan")
            and not today and not routine("monday dinner")):
        return idea("A little help today", tip["message"], tip["why"])
    if at < "09:00" and routine("pick up the kids"):
        return idea("Give her a head start", "Get the kids up and dressed, then clear breakfast and pack their bags.",
                    "Workday · morning")
    if at >= "19:00" and routine("pick up the kids"):
        return idea("Make coming home easy", "Handle bedtime. Put your own things away, then ask if she wants "
                    "company or some quiet.", "Workday · winding down")
    guide = (library or {}).get("guide")
    if guide:
        if guide["key"] == "skip":
            return None
        note = guide.get("note")
        action = idea(guide["title"], guide["detail"], "From a note you chose" if note else "A thought for now",
                      f"/commonplace#n-{note}" if note else "", "Revisit note" if note else "")
        if guide["key"].startswith("noticed_"):
            action["why"] = "A possibility · from Listener"
        return dict(action, choice=guide["key"], passive=guide.get("passive", False))
    if (library or {}).get("light"):
        return idea("Make a little room", "Put away your phone and spend five quiet minutes together.",
                    "A lighter day")
    if (library or {}).get("free"):
        return idea("Leave a small surprise", "Write one specific thing you noticed and appreciated today.",
                    "A free gesture")
    return idea(*default, f"{daily.current_slot(now).name} · a small gesture")


def enabled(settings, owner):
    return (settings.care_enabled and settings.auth in ("tailscale", "local") and not settings.demo
            and str(owner) == settings.context_owner)


def quiet(db, owner, now):
    return (db.meta("pause_daily") == now.date().isoformat()
            or db.meta(f"quiet_slot_{owner}") == f"{now.date()}:{daily.current_slot(now).name}")


def clashes(blocks, household):
    days = {str(d["day"]): d["events"] for d in (household or {}).get("days", []) if "day" in d}
    for b in blocks:
        b["calendar_clash"] = False
        for event in days.get(b["day"], []):
            start, _, end = event["when"].partition(" to ")
            if (end and start < b["until"] and b["at"] < end and not b["finished"]
                    and event["title"].strip().casefold() != b.get("title", "").strip().casefold()):
                b["calendar_clash"] = True
                break
    return blocks


def preferences(db, owner, now):
    data = json.loads(db.meta(f"idea_feedback_{owner}") or "{}")
    return {k: v for k, v in data.items() if v >= str(now.date())}


def tailor(db, owner, now, selected):
    if not selected:
        return None
    # No text, person names, or excerpts in feedback storage.
    identity = selected.get("choice") or selected["title"]
    if selected["title"] == "Follow through":
        identity += selected["detail"]
    key = hashlib.sha256(identity.encode()).hexdigest()
    if key in preferences(db, owner, now):
        return None
    return dict(selected, key=key)


def feedback(db, owner, now, action, key):
    prefs = preferences(db, owner, now)
    if action == "reset":
        prefs.clear()
    elif action in ("handled", "wrong", "never"):
        expiry = {"handled": now.date(), "wrong": now.date()+timedelta(days=13), "never": date.max}
        prefs[key] = str(expiry[action])
        db.set_meta(f"quiet_slot_{owner}", f"{now.date()}:{daily.current_slot(now).name}")
    else:
        return
    db.set_meta(f"idea_feedback_{owner}", json.dumps(prefs))


def live_idea(db, settings, now):
    owner = int(settings.context_owner)
    day = now.date()
    rows = [r for r in db.routines(owner) if r["mine"] and routines.occurs(r, day)]
    brief = commonplace.summary(settings, dict(id=owner, role="planner"))
    blocks = family.conflicts(db, db.family_time(owner, day, day + timedelta(days=6)))
    selected = focus(now, rows, blocks, family.reminders(db.notebook(owner), day),
                     day_context.read(settings, owner, now), brief, daily.suggestion(day, daily.current_slot(now)),
                     quiet(db, owner, now), settings.pickup_week)
    return tailor(db, owner, now, selected)


def can_prompt(db, settings, now):
    """Shared notifications get a yes/no decision only. Never include personal content."""
    if not settings.care_enabled:
        return True
    if not settings.context_owner.isdecimal():
        return False
    owner = int(settings.context_owner)
    if not enabled(settings, owner) or quiet(db, owner, now):
        return False
    day = now.date()
    slot = daily.current_slot(now)
    rows = [r for r in db.routines(owner) if r["mine"] and routines.occurs(r, day)]
    for r in rows:
        if r["alert"] and r["at"] and r["done_on"] != str(day):
            start = datetime.fromisoformat(f'{day}T{r["at"]}')
            if abs((start - now.replace(tzinfo=None)).total_seconds()) < 1800:
                return False
    nearby = db.personal_alerts(day, (now - timedelta(minutes=30)).strftime("%H:%M"),
                                (now + timedelta(minutes=30)).strftime("%H:%M"))
    if any(a["owner"] == owner for a in nearby):
        return False
    selected = live_idea(db, settings, now)
    if not selected or selected.get("passive") or selected.get("choice", "").startswith("noticed_"):
        return False
    return slot.name != "Afternoon" or selected["why"].startswith((
        "Calendar ·", "Protected time", "Date on the calendar", "Pickup week", "On your schedule",
    )) or selected["title"] == "A deadline coming up"


def weekly(blocks):
    planned = {b["kind"] for b in blocks}
    return [text for kind, text in (
        ("Creative", "Choose a creative evening. Take bedtime from seven and own the cleanup."),
        ("Date", "Arrange childcare and plan a date out. Confirm before counting on a sitter."),
        ("Child", "Plan ten minutes with one child and let them choose the activity."),
    ) if kind not in planned]
