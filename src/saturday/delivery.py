"""Personal notifications for the owner's phone, planned ahead so they work with no signal.

The phone fetches cards over the private network and shows them itself. No push service is
involved. A card moves away from ntfy only when the phone has confirmed that it holds it:

    planned -> held -> shown          the phone has it, and says so afterwards
    planned -> sent                   the phone did not have it in time, so ntfy sent it
    held    -> sent                   no word from the phone 20 minutes later: ntfy, once

Cards that wait for a place carry a rule such as "leave:work". The phone decides, and it never
reports showing one, because that would say where its owner was.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, time, timedelta

from . import care, commonplace, daily, day_context, evidence, family, openings, routines
from .plans import clock_label

AHEAD = timedelta(hours=36)
GRACE = timedelta(minutes=20)
CHORE = re.compile(r"\b(laundry|dish(?:es|washer)|clean|tidy|trash|recycling|vacuum|mop|sweep|fold|kitchen|"
                   r"bathroom|yard|lawn|mow|weed|restock|sort|declutter|wipe|dust)\b", re.I)
PICKUP = re.compile(r"\bpick(?:ing)?[ -]?up\b", re.I)
BACKED = ("routine", "note", "block")      # what ntfy already sent before the phone took over


def key_for(kind: str, *parts) -> str:
    return hashlib.sha256(":".join(map(str, (kind, *parts))).encode()).hexdigest()[:32]


def stamp(day: date, at: str, tz) -> datetime:
    return datetime.combine(day, time.fromisoformat(at), tz)


def sole_planner(db) -> int:
    found = [u["id"] for u in db.users() if u["role"] == "planner"]
    return found[0] if len(found) == 1 else 0


def daily_owner(db, settings) -> int:
    """The daily topic can be shared. One phone may only replace it when it has one reader."""
    return int(settings.daily_owner) if settings.daily_owner.isdecimal() else sole_planner(db)


def personal(db, settings, owner: int) -> bool:
    """Whether this owner's reminders can leave ntfy without silencing somebody else's."""
    return bool(settings.reminder_topics or not settings.daily_ntfy_url) or sole_planner(db) == owner


def device(db, owner: int) -> dict:
    return json.loads(db.meta(f"companion_device_{owner}") or "{}")


def ready(db, owner: int) -> bool:
    return bool(device(db, owner).get("ready"))


def check_in(db, owner: int, id: str, is_ready: bool, since: int, now: datetime) -> bool:
    """Remember the phone. The one that was switched on last delivers; an older one stands down."""
    known = device(db, owner)
    if known and known["id"] != id and (not is_ready or since <= known["since"]):
        return False
    if known and (known["id"] != id or not is_ready):
        db.release_cards(owner, now.timestamp())
    if is_ready or known:
        db.set_meta(f"companion_device_{owner}", json.dumps(
            dict(id=id, ready=is_ready, since=since, seen=int(now.timestamp()))))
    return is_ready


def release(db, owner: int, now: datetime) -> None:
    """Back to ntfy, from the web page, for a lost phone."""
    known = device(db, owner)
    if known:
        db.set_meta(f"companion_device_{owner}", json.dumps(dict(known, ready=False)))
        db.release_cards(owner, now.timestamp())


def _busy(db, owner: int, day: date) -> list[tuple[int, int]]:
    """Time out together or protected time, when a chore can wait."""
    spans = [(p["leave"], p["home"]) for p in db.plans("date=? AND status IN ('decided','discussed')", [day])]
    return spans + [(family.minute(b["at"]), family.minute(b["until"]))
                    for b in db.family_time(owner, day, day) if not b["finished"]]


def _after(spans, at: int) -> int:
    moved = True
    while moved:
        moved = False
        for start, end in spans:
            if start <= at < end:
                at, moved = end + 10, True
    return at


def items(db, owner: int, day: date) -> list[dict]:
    """Everything on the owner's list for a day, each with the key its buttons use."""
    out = []
    for r in db.routines(owner):
        if r["mine"] and routines.occurs(r, day):
            out.append(dict(key=key_for("routine", r["id"], day, r["at"]), kind="routine", id=r["id"], at=r["at"],
                            title=r["title"], detail=r["detail"], alert=bool(r["alert"] and r["at"]),
                            done=r["done_on"] == str(day)))
    for n in db.notebook(owner):
        if n["remind"] and not n["checked"] and n["remind"][:10] == str(day):
            out.append(dict(key=key_for("note", n["id"], n["remind"]), kind="note", id=n["id"], at=n["remind"][11:],
                            title=f'{n["topic"]} · {n["person"]}' if n["person"] else n["topic"],
                            detail=n["body"][:300], alert=bool(n["alert"]), done=False))
    for b in db.family_time(owner, day, day):
        out.append(dict(key=key_for("block", b["id"], day, b["at"]), kind="block", id=b["id"], at=b["at"],
                        until=b["until"], title=b["title"], detail=b["detail"][:300], alert=bool(b["alert"]),
                        done=bool(b["finished"])))
    return out


def _card(key, channel, title, body, at, until, gone, ref, **more) -> dict:
    return dict(dict(key=key, channel=channel, title=title[:120], body=body[:600], at=int(at.timestamp()),
                     until=int(until.timestamp()), gone=int(gone.timestamp()), when="", actions=[], alts=[], go="",
                     urgent=False), ref=ref, **more)


def paused(db, day: date) -> bool:
    return db.meta("pause_daily") == str(day)


def timed(db, settings, owner: int, now: datetime) -> list[dict]:
    """Cards with a time. `slot` is the minute ntfy would have used."""
    tz, out = now.tzinfo, []
    for day in (now.date(), now.date() + timedelta(days=1)):
        if paused(db, day):
            continue
        busy = _busy(db, owner, day)
        for i in items(db, owner, day) if personal(db, settings, owner) else ():
            if not i["alert"] or i["done"] or not "06:00" <= i["at"] < "22:00":
                continue
            at = stamp(day, i["at"], tz)
            ref = dict(kind=i["kind"], id=i["id"], day=str(day), at=i["at"])
            quiet = False
            if i["kind"] == "routine" and CHORE.search(i["title"]) and not PICKUP.search(i["title"]):
                later = _after(busy, family.minute(i["at"]))
                quiet = later > 21 * 60
                if not quiet:
                    at = stamp(day, f"{later // 60:02}:{later % 60:02}", tz)
            gone = stamp(day, i["until"], tz) if i["kind"] == "block" else (
                at + timedelta(hours=1) if PICKUP.search(i["title"]) else stamp(day, "22:00", tz))
            out.append(_card(i["key"], "family" if i["kind"] == "block" else "reminder", i["title"], i["detail"],
                             at, at + GRACE, max(gone, at + GRACE), ref, slot=i["at"], quiet=quiet,
                             urgent=bool(PICKUP.search(i["title"])),
                             actions={"routine": ["done", "hour", "skip"], "note": ["done", "tomorrow", "hour"],
                                      "block": ["done", "change"]}[i["kind"]]))
        for name, raw in daily.schedule(db).items() if owner == daily_owner(db, settings) else ():
            out.extend(_daily(db, settings, day, next(s for s in daily.SLOTS if s.name == name), raw, tz, owner))
        for p in db.plans("date=? AND status IN ('decided','discussed')", [day]):
            if not p["stops"]:
                continue
            leave = datetime.combine(day, time(), tz) + timedelta(minutes=p["leave"])
            first = p["stops"][0]
            out.append(_card(key_for("outing", p["id"], day, p["leave"]), "family",
                             f'Getting ready for {first["name"]}',
                             f'Leave at {clock_label(p["leave"])}. Water bottles, snacks, shoes and keys.',
                             leave - timedelta(minutes=35), leave, leave + timedelta(minutes=30),
                             dict(kind="outing", id=p["id"], day=str(day)), slot="", quiet=False,
                             actions=["directions"], go=f'{first["name"]}, {first["address"] or first["town"]}'))
    return [c for c in out if c["until"] > now.timestamp() and c["at"] < (now + AHEAD).timestamp()]


def _daily(db, settings, day, slot, raw, tz, owner):
    at = stamp(day, raw, tz)
    if not care.can_prompt(db, settings, at):
        return
    ref = dict(kind="daily", day=str(day), id=slot.name, at=raw)
    key = key_for("daily", day, slot.name, raw)
    idea = care.live_idea(db, settings, at) if care.enabled(settings, owner) and slot.name == "Afternoon" else None
    if idea:
        yield _card(key, "suggestion", idea["title"], idea["detail"], at, at + timedelta(hours=1),
                    at + timedelta(hours=4), dict(ref, idea=idea["key"]), slot=raw, quiet=False,
                    actions=["done", "other", "wrong"], alts=alternatives(day, slot))
        return
    verse = daily.reading(day, slot)
    short = db.meta("reference_only") == "yes"
    yield _card(key, "scripture", f"{slot.name} · {verse.reference} (WEB)",
                "Open Today to read it." if short else verse.text, at, at + timedelta(hours=1),
                at + timedelta(hours=4), ref, slot=raw, quiet=False)


def alternatives(day: date, slot) -> list[dict]:
    """Other small things to do, chosen locally so they work with no signal."""
    rows = [daily.suggestion(day, slot, n) for n in range(1, 4)]
    return [dict(title=t, body=d) for t, d in dict.fromkeys(rows)]


def placed(db, settings, owner: int, now: datetime, context, library) -> list[dict]:
    """Cards the phone may show on leaving or reaching a place. Only what is true today."""
    day, tz, out = now.date(), now.tzinfo, []
    if paused(db, day) or (library or {}).get("paused"):
        return []

    def add(name, when, title, body, first, last, **more):
        a, b = stamp(day, first, tz), stamp(day, last, tz)
        if b > now:
            more.setdefault("ref", dict(kind="place", id=name, day=str(day)))
            out.append(_card(more.pop("key", key_for("place", name, day)), "place", title, body, a, b, b,
                             more.pop("ref"), when=when, **more))

    today = items(db, owner, day)
    open_items = [i for i in today if not i["done"]]
    for i in open_items:
        if i["kind"] == "routine" and PICKUP.search(i["title"]) and "08:00" <= i["at"] < "21:00":
            at = family.minute(i["at"])
            first, last = max(0, at - 150), at + 15
            add("pickup", "leave:work", f'Next: {i["title"]}', f'{clock_label(at)}. {i["detail"]}'.strip(),
                f"{first // 60:02}:{first % 60:02}", f"{last // 60:02}:{last % 60:02}", urgent=True,
                actions=["done", "directions"], key=key_for("leaving", i["id"], day),
                ref=dict(kind="routine", id=i["id"], day=str(day), at=i["at"]))
            break
    current = next(iter((context or {}).get("days", [])), {})
    supper = next((m["title"] for m in current.get("meals", []) if m["slot"].lower() in ("dinner", "supper")), "")
    chores = [i["title"] for i in open_items if i["kind"] == "routine" and CHORE.search(i["title"])][:3]
    if supper or chores:
        light = "Keep it simple tonight. " if (library or {}).get("light") else ""
        lines = ([f"Supper is {supper}."] if supper and now.hour < 19 else []) + (
            ["Still open: " + ", ".join(chores) + "."] if chores else [])
        if lines:
            add("home", "arrive:home", "A hand at home", light + " ".join(lines), "15:00", "21:00")
    shopping = (context or {}).get("shopping") or []
    if shopping:
        # The list is only as good as its last update, and it may be hours old by the time it is used.
        end = min(now + timedelta(hours=6), stamp(day, "22:00", tz))
        if end > now:
            out.append(_card(key_for("shop", day), "place", "On the shopping list", "\n".join(shopping[:12]) + (
                f"\nand {len(shopping) - 12} more" if len(shopping) > 12 else ""), now - timedelta(minutes=1), end, end,
                dict(kind="place", id="shop", day=str(day)), when="arrive:shop"))
    if care.enabled(settings, owner) and not care.quiet(db, owner, now):
        week = f"{day.isocalendar().year}-{day.isocalendar().week}"
        gift = family.budget(settings.budget_file, now, "gifts", day)
        # The amount stays here. Unknown or tight both mean a gesture that costs nothing.
        if gift.get("available", 0) >= 15 and not (library or {}).get("free"):
            add("kind", "arrive:shop", "A small surprise", "There’s room in the gift plan for something little. "
                "A favorite snack counts.", "08:00", "20:30", key=key_for("kind", week), actions=["done", "skip"])
        else:
            title, detail = daily.suggestion(day, daily.SLOTS[2], 0, "Kindness", "partner")
            add("kind", "arrive:home", title, detail, "15:00", "20:30", key=key_for("kind", week),
                actions=["done", "skip"])
        prayers = [n for n in db.notebook(owner) if n["topic"] == "Prayer" and not n["checked"]]
        if prayers:
            n = prayers[day.toordinal() % len(prayers)]
            add("prayer", "arrive:worship", "Someone to pray for", (f'{n["person"]}: ' if n["person"] else "")
                + n["body"][:200], "06:00", "21:30")
    return out


def today(db, settings, planner, owner: int, now: datetime, context, library) -> dict:
    """The phone's Today screen. Safe to keep for a day with no signal."""
    day = now.date()
    at = now.strftime("%H:%M")
    slot = daily.current_slot(now)
    rows = items(db, owner, day)
    for i in db.daily_items(owner, day):
        if i["starts"] <= str(day):
            rows.append(dict(key=key_for("item", i["id"], day), kind="item", id=i["id"], at="", title=i["title"],
                             detail="", done=i["done_on"] == str(day)))
    known = {r["id"] for r in rows if r["kind"] == "note"}
    for n in family.reminders(db.notebook(owner), day):
        if n["id"] not in known:
            rows.append(dict(key=key_for("note", n["id"], n["remind"]), kind="note", id=n["id"], at="",
                             title=f'{n["topic"]} · {n["person"]}' if n["person"] else n["topic"],
                             detail=n["body"][:300], done=False))
    for r in rows:
        minutes = family.minute(r["at"]) - family.minute(at) if r["at"] else None
        r["urgent"] = bool(not r["done"] and minutes is not None and (
            -120 <= minutes <= 15 or (PICKUP.search(r["title"]) and -30 <= minutes <= 120)))
    rows.sort(key=lambda r: (r["done"], not r["urgent"], r["at"] or "99"))
    idea = None
    if care.enabled(settings, owner):
        idea = care.live_idea(db, settings, now)
    elif not care.quiet(db, owner, now):
        title, detail = daily.suggestion(day, slot)
        idea = dict(key=key_for("idea", day, slot.name), title=title, detail=detail, why="A small gesture")
    offer = next(iter(openings.proposals(db, settings, owner, now, context)), None)
    verse = daily.reading(day, slot)
    settled = [p for p in db.plans("date BETWEEN ? AND ? AND status IN ('decided','discussed')",
                                   [day, day + timedelta(days=6)]) if p["stops"]][:1]
    ahead = []

    def supper(meals):
        return next((m["title"] for m in meals if m["slot"].lower() in ("dinner", "supper")), "")

    for d in (context or {}).get("days", [])[:2]:
        ahead.append(dict(day=str(d["day"]), events=d["events"][:8], supper=supper(d["meals"])))
    return dict(
        day=str(day), as_of=int(now.timestamp()), good_until=int((now + AHEAD).timestamp()),
        idea=idea and dict(key=key_for("idea", day, idea["key"]), title=idea["title"], body=idea["detail"],
                           why=idea["why"], alts=alternatives(day, slot)),
        idea_ref=idea and dict(kind="idea", day=str(day), id=idea["key"]),
        offer=offer and dict(key=key_for("offer", offer["kind"], offer["day"]), title=offer["title"],
                             body=offer["detail"], why=offer["label"]),
        offer_ref=offer and dict(kind="offer", id=offer["kind"], day=offer["day"]),
        items=[{k: r[k] for k in ("key", "title", "detail", "at", "done", "urgent")} | dict(ref=dict(
            kind=r["kind"], id=r["id"], day=str(day), at=r["at"])) for r in rows[:30]],
        verse=dict(ref=f"{verse.reference} (WEB)", text=verse.text, practice=daily.PRACTICE[verse.reference]),
        ahead=ahead, context="none" if context is None else "stale" if context.get("unavailable") else "ok",
        outing=[dict(day=p["date"], name=" + ".join(s["name"] for s in p["stops"]), leave=clock_label(p["leave"]),
                     go=f'{p["stops"][0]["name"]}, {p["stops"][0]["address"] or p["stops"][0]["town"]}')
                for p in settled])


def feed(db, settings, planner, owner: int, now: datetime, active: bool) -> dict:
    context = day_context.read(settings, owner, now)
    library = commonplace.summary(settings, dict(id=owner, role="planner"))
    timers = timed(db, settings, owner, now)
    spots = placed(db, settings, owner, now, context if context and not context.get("unavailable") else None, library)
    page = today(db, settings, planner, owner, now, context, library)
    refs = {c["key"]: (c["ref"], c["at"], c["until"]) for c in timers}
    refs |= {c["key"]: (c["ref"], None, None) for c in spots}
    for name in ("idea", "offer"):
        ref = page.pop(name + "_ref")
        if ref:
            refs.setdefault(page[name]["key"], (ref, None, None))
    for i in page["items"]:
        refs.setdefault(i["key"], (i.pop("ref"), None, None))
        i.pop("ref", None)
    states = db.plan_cards(owner, refs, now.timestamp())
    cards = []
    for c in timers + spots:
        state = states[c["key"]]
        if state in ("sent", "shown", "closed") or c.pop("quiet", False):
            continue
        cards.append({k: c[k] for k in ("key", "channel", "title", "body", "at", "until", "gone", "when", "actions",
                                        "alts", "go", "urgent")} | dict(held=active and state == "held"))
    for name in ("idea", "offer"):
        if page[name] and states.get(page[name]["key"]) == "closed":
            page[name] = None
    return dict(cards=cards, today=page, checks=evidence.checks(db, owner, now))


def _still(db, owner: int, ref: dict) -> bool:
    """The reminder behind a card may have been finished, moved or deleted since."""
    if paused(db, date.fromisoformat(ref["day"])):
        return False
    return any(i["kind"] == ref["kind"] and i["id"] == ref["id"] and i["at"] == ref["at"] and i["alert"]
               and not i["done"] for i in items(db, owner, date.fromisoformat(ref["day"])))


def phone_has(db, settings, owner: int, day: date, at: str, now: datetime) -> bool:
    """ntfy asks before sending. True only when the phone holds every reminder at this minute.
    A no is recorded in the same step, so the phone cannot pick the same one up afterwards."""
    owner = owner or sole_planner(db)
    if not owner:
        return False
    mine = [i for i in items(db, owner, day) if i["alert"] and not i["done"] and i["at"] == at]
    if not mine:
        return False
    waiting = {c["key"] for c in timed(db, settings, owner, now) if c.get("quiet")} if ready(db, owner) else set()
    answers = [i["key"] in waiting or not db.claim_card(owner, i["key"], dict(
        kind=i["kind"], id=i["id"], day=str(day), at=at), now.timestamp()) for i in mine]
    return all(answers)


def phone_has_daily(db, settings, day: date, slot, now: datetime) -> bool:
    owner, raw = daily_owner(db, settings), daily.schedule(db).get(slot.name)
    if not owner or not raw:
        return False
    return not db.claim_card(owner, key_for("daily", day, slot.name, raw),
                             dict(kind="daily", id=slot.name, day=str(day), at=raw), now.timestamp())


def overdue(db, now: datetime) -> list[tuple[int, str]]:
    """Reminders a phone took on and never reported. Each comes back once, then never again."""
    out = []
    for row in db.lapsed_cards(now.timestamp()):
        ref = row["target"]
        if ref["kind"] in BACKED and now.timestamp() - row["until"] < 3 * 3600 and _still(db, row["owner"], ref):
            out.append((row["owner"], row["key"]))
    return out


def act(db, settings, planner, owner: int, key: str, do: str, now: datetime) -> str:
    """Apply one button press. Every branch can be repeated without changing the outcome."""
    row = db.card(owner, key)
    if not row:
        return evidence.answer(db, owner, key, do, now)
    ref, today_ = row["target"], now.date()
    day = date.fromisoformat(ref["day"])
    kind = ref["kind"]
    if kind != "offer" and not timedelta() <= today_ - day <= timedelta(days=2) and not (
            do == "skip" and day - today_ == timedelta(days=1)):
        return "expired"
    result = "ok"
    if kind == "routine" and do in ("done", "undo"):
        db.finish_routine_day(owner, ref["id"], day, do == "done")
    elif kind == "note" and do in ("done", "undo"):
        db.entry_action(owner, ref["id"], do)
    elif kind == "note" and do == "tomorrow":
        entry = db.entry(owner, ref["id"])
        if not entry:
            return "changed"
        # Moving from the date on the card, not from now, keeps a repeat from moving it twice.
        if entry["remind"] and entry["remind"][:10] <= str(today_):
            db.entry_action(owner, ref["id"], "snooze", f'{today_ + timedelta(days=1)}T{entry["remind"][11:]}')
    elif kind == "block" and do in ("done", "undo"):
        db.time_action(owner, ref["id"], do)
    elif kind == "item" and do in ("done", "undo"):
        db.change_daily_item(owner, ref["id"], day, do)
    elif kind == "offer" and do == "accept":
        result = _accept(db, settings, owner, ref, now)
    elif do in ("done", "wrong") and (kind == "idea" or ref.get("idea")):
        if care.enabled(settings, owner):
            care.feedback(db, owner, now, "handled" if do == "done" else "wrong", ref.get("idea") or ref["id"])
        else:
            db.set_meta(f"quiet_slot_{owner}", f"{today_}:{daily.current_slot(now).name}")
    elif do not in ("skip", "done", "wrong", "undo"):
        return "changed"
    # A finished item leaves the plan by itself, so undoing it anywhere brings its reminder back.
    if result == "ok" and (do in ("skip", "undo") or kind not in ("routine", "note", "block", "item")):
        db.close_card(owner, key, reopen=do == "undo")
    return result


def _accept(db, settings, owner, ref, now) -> str:
    """Book an opening only if it is still open. Nothing is sent to anyone."""
    booked = [b for b in db.family_time(owner, date.fromisoformat(ref["day"]), date.fromisoformat(ref["day"]))
              if b["kind"] == ref["id"]]
    if booked:
        return "ok"
    context = day_context.read(settings, owner, now)
    row = next((p for p in openings.proposals(db, settings, owner, now, context)
                if p["kind"] == ref["id"] and p["day"] == ref["day"]), None)
    if not row:
        return "changed"
    rows = family.blocks(**{k: row[k] for k in ("kind", "title", "day", "at", "until", "coverage", "helper",
                                                "alternate", "detail", "alert", "repeat")})
    return "ok" if db.book_time(owner, 0, rows) else "changed"
