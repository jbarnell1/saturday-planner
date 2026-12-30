"""Moving personal reminders from ntfy to one phone, without doubles or losses. Invented data."""

import dataclasses
import json
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from saturday import daily, delivery, evidence, family
from saturday.companion import HeardBatch, hear
from saturday.notify import Notifier
from saturday.scheduler import Jobs, Scheduler
from saturday.web import create_app

URL = "/api/companion/day"
APP = {"X-Saturday-Companion": "1"}
PHONE, OTHER = "a" * 32, "b" * 32
DAY = date(2027, 3, 3)     # the shared clock's Wednesday


@pytest.fixture
def rig(settings, db, clock, user):
    """One planner with a private topic, a phone client and a scheduler that records what ntfy sent."""
    settings = dataclasses.replace(settings, scheduler=False, daily_ntfy_url="https://ntfy.example/daily",
                                   reminder_topics={user["id"]: ("https://ntfy.example/mine", "")},
                                   daily_owner=str(user["id"]))
    app = create_app(settings, db=db, clock=clock)
    sent = []
    notifier = Notifier(db, settings, post=lambda url, body, headers: sent.append((url, headers)))
    jobs = Jobs(app.state.planner, app.state.claude, notifier)

    class Rig:
        owner, web, ntfy, scheduler = user["id"], TestClient(app), sent, Scheduler(jobs)
        app_settings = settings

        def sync(self, ready=True, phone=PHONE, since=1, **body):
            reply = self.web.post(URL, json=dict(device=dict(id=phone, ready=ready, since=since), **body), headers=APP)
            assert reply.status_code == 200, reply.text
            return reply.json()

        def adopt(self, **body):
            """What the app does: fetch, store, then confirm what it stored."""
            cards = [c for c in self.sync(**body)["cards"] if not c["when"]]
            return [c for c in self.sync(holding=[c["key"] for c in cards])["cards"] if not c["when"]]

        def tick(self, *at):
            clock.set(*at)
            return [r for r in self.scheduler.tick() if r[0] in ("routine", "phone_fallback") or r[0].startswith("daily")]
    return Rig()


def routine(db, owner, title="Water the plants", at="09:00", **more):
    row = dict(title=title, detail="Back porch too.", starts=str(DAY), at=at, cycle="daily", mine=True, minutes=5) | more
    db.edit_routine(owner, 0, row, True)
    return db.routines(owner)[-1]


def nine(day):
    return int(datetime(2027, 3, day, 9, tzinfo=ZoneInfo("America/Chicago")).timestamp())


def test_without_a_phone_nothing_changes(rig, db):
    routine(db, rig.owner)
    assert rig.tick(2027, 3, 3, 9, 0)[0][2] == "Routine reminder"
    assert [u for u, _ in rig.ntfy] == ["https://ntfy.example/mine"] and "Cache" not in rig.ntfy[0][1]


def test_a_phone_that_is_not_ready_changes_nothing(rig, db):
    routine(db, rig.owner)
    [card] = [c for c in rig.sync(ready=False)["cards"] if c["title"] == "Water the plants"][:1]
    assert rig.sync(ready=False, holding=[card["key"]])["active"] is False
    rig.tick(2027, 3, 3, 9, 0)
    assert len(rig.ntfy) == 1


def test_fetching_is_not_holding(rig, db):
    """The reply that carried a card may never have arrived."""
    routine(db, rig.owner)
    assert not any(c["held"] for c in rig.sync()["cards"])
    rig.tick(2027, 3, 3, 9, 0)
    assert len(rig.ntfy) == 1
    [left] = [c for c in rig.adopt() if c["title"] == "Water the plants"]
    assert left["at"] == nine(4)                            # ntfy sent today's, so only tomorrow's remains


def test_held_and_shown_is_sent_once_by_the_phone(rig, db, clock):
    routine(db, rig.owner)
    card = min((c for c in rig.adopt() if c["title"] == "Water the plants"), key=lambda c: c["at"])
    assert card["at"] == nine(3) and card["held"] and card["channel"] == "reminder" and card["until"] - card["at"] == 1200
    assert rig.tick(2027, 3, 3, 9, 0)[0][2] == "On the phone"
    rig.sync(shown=[card["key"]])
    assert rig.tick(2027, 3, 3, 9, 30) == [] and rig.ntfy == []


def test_no_word_from_the_phone_falls_back_exactly_once(rig, db):
    routine(db, rig.owner)
    rig.adopt()
    rig.tick(2027, 3, 3, 9, 0)
    assert rig.tick(2027, 3, 3, 9, 19) == []
    assert rig.tick(2027, 3, 3, 9, 20)[0][0] == "phone_fallback"
    assert rig.tick(2027, 3, 3, 9, 21) == []
    [(url, headers)] = rig.ntfy
    # Not queued for an offline phone, which may have shown it already. Says nothing private.
    assert url.endswith("/mine") and headers["Cache"] == "no" and headers["Title"] == "A reminder for today"
    assert [c["at"] for c in rig.sync()["cards"] if c["title"] == "Water the plants"] == [nine(4)]


def test_a_finished_or_removed_reminder_never_falls_back(rig, db):
    a, b = routine(db, rig.owner), routine(db, rig.owner, "Feed the cat")
    rig.adopt()
    rig.tick(2027, 3, 3, 9, 0)
    db.mark_routine(rig.owner, a["id"], DAY, True)
    db.remove_routine(rig.owner, b["id"])
    assert rig.tick(2027, 3, 3, 9, 25) == [] and rig.ntfy == []


def test_turning_the_phone_off_hands_reminders_back(rig, db):
    routine(db, rig.owner)
    rig.adopt()
    rig.sync(ready=False)
    assert rig.tick(2027, 3, 3, 9, 0)[0][2] == "Routine reminder"


def test_a_lost_phone_can_be_released_on_the_web(rig, db):
    routine(db, rig.owner)
    rig.adopt()
    assert "Your phone delivers" in rig.web.get("/today/places").text
    rig.web.post("/today/phone/release")
    rig.tick(2027, 3, 3, 9, 0)
    assert len(rig.ntfy) == 1


def test_only_the_newest_phone_delivers(rig, db):
    routine(db, rig.owner)
    rig.adopt()
    assert rig.sync(phone=OTHER, since=2)["active"] is True
    old = rig.sync(since=1)
    assert old["active"] is False and not any(c["held"] for c in old["cards"])
    rig.sync(ready=False, since=1)                       # the old one cannot switch the new one off
    assert delivery.device(db, rig.owner)["id"] == OTHER


def test_a_moved_time_is_a_new_card(rig, db):
    r = routine(db, rig.owner)
    old = {c["key"] for c in rig.adopt()}
    db.edit_routine(rig.owner, r["id"], {k: r[k] for k in ("title", "detail", "starts", "cycle", "minutes")}
                    | dict(at="10:00", mine=True), True)
    fresh = {c["key"] for c in rig.adopt()}
    assert not old & fresh
    assert rig.tick(2027, 3, 3, 9, 25) == [] and rig.ntfy == []
    assert rig.tick(2027, 3, 3, 10, 0)[0][2] == "On the phone"


def test_a_shared_topic_is_never_silenced_by_one_phone(rig, db, settings, clock):
    db.upsert_user("Robin", "planner", "robin@example.org")
    shared = dataclasses.replace(settings, daily_ntfy_url="https://ntfy.example/daily")
    routine(db, rig.owner)
    assert not delivery.personal(db, shared, rig.owner)
    assert delivery.timed(db, shared, rig.owner, clock()) == []
    assert not delivery.phone_has(db, shared, 0, DAY, "09:00", clock())
    assert delivery.daily_owner(db, shared) == 0


def test_daily_reading_moves_too_and_is_not_worth_a_late_buzz(rig, db):
    daily.save_schedule(db, {"Morning": "07:15"})
    card = min((c for c in rig.adopt() if c["channel"] == "scripture"), key=lambda c: c["at"])
    verse = daily.reading(DAY, daily.SLOTS[0])
    assert verse.text in card["body"] and "(WEB)" in card["title"]
    assert rig.tick(2027, 3, 3, 7, 15)[0][2] == "On the phone"
    assert rig.tick(2027, 3, 3, 8, 30) == [] and rig.ntfy == []


def test_a_chore_waits_for_protected_time_but_pickup_does_not(rig, db):
    routine(db, rig.owner, "Fold laundry", "14:00")
    routine(db, rig.owner, "Pick up the kids", "14:30")
    db.book_time(rig.owner, 0, family.blocks(kind="Family", title="At the park", day=str(DAY), at="13:00", until="15:00",
                 coverage="Not needed", helper="", alternate="", detail="", alert=False, repeat="once"))
    cards = {c["title"]: c for c in sorted(rig.adopt(), key=lambda c: -c["at"])}
    assert cards["Fold laundry"]["at"] - cards["Pick up the kids"]["at"] == 40 * 60
    assert cards["Pick up the kids"]["urgent"]
    assert rig.tick(2027, 3, 3, 14, 0)[0][2] == "On the phone" and rig.ntfy == []


def test_buttons_are_safe_to_repeat_and_late_ones_do_not_touch_today(rig, db, clock):
    r = routine(db, rig.owner)
    card = min((c for c in rig.adopt() if c["title"] == "Water the plants"), key=lambda c: c["at"])
    press = dict(id="1" * 32, key=card["key"], do="done")
    for _ in range(2):
        assert rig.sync(presses=[press])["results"] == {"1" * 32: "ok"}
    assert db.routines(rig.owner)[-1]["done_on"] == str(DAY)
    rig.sync(presses=[dict(id="2" * 32, key=card["key"], do="undo")])
    assert db.routines(rig.owner)[-1]["done_on"] is None
    db.mark_routine(rig.owner, r["id"], date(2027, 3, 4), True)
    clock.set(2027, 3, 4, 8, 0)
    rig.sync(presses=[dict(id="3" * 32, key=card["key"], do="done")])
    assert db.routines(rig.owner)[-1]["done_on"] == "2027-03-04"
    clock.set(2027, 3, 9, 8, 0)
    assert rig.sync(presses=[dict(id="4" * 32, key=card["key"], do="done")])["results"] == {"4" * 32: "expired"}


def test_undone_on_the_web_still_reminds(rig, db):
    r = routine(db, rig.owner)
    key = min((c for c in rig.adopt() if c["title"] == "Water the plants"), key=lambda c: c["at"])["key"]
    rig.sync(presses=[dict(id="1" * 32, key=key, do="done")])
    db.mark_routine(rig.owner, r["id"], DAY, False)
    assert key in {c["key"] for c in rig.adopt() if c["held"]}


def test_skip_today_is_quiet_everywhere(rig, db):
    routine(db, rig.owner)
    key = min((c for c in rig.adopt() if c["title"] == "Water the plants"), key=lambda c: c["at"])["key"]
    rig.sync(presses=[dict(id="1" * 32, key=key, do="skip")])
    assert key not in {c["key"] for c in rig.sync()["cards"]}
    assert rig.tick(2027, 3, 3, 9, 0)[0][2] == "On the phone" and rig.ntfy == []


def test_tomorrow_moves_a_follow_up_once(rig, db):
    db.save_entry(rig.owner, 0, dict(person="", topic="Follow up", body="Ask about the recital", pinned=False,
                                     remind=f"{DAY}T18:00", alert=True, saved=str(DAY)))
    key = next(c["key"] for c in rig.adopt() if c["title"] == "Follow up")
    for n in "12":
        rig.sync(presses=[dict(id=n * 32, key=key, do="tomorrow")])
    assert db.notebook(rig.owner)[0]["remind"] == "2027-03-04T18:00"


def test_quick_notes_land_once_and_preferences_wait_for_approval(rig, db):
    notes = [dict(id=str(n) * 32, kind=k, text=f"{k} text") for n, k in enumerate(("thought", "moment", "preference", "task"), 1)]
    rig.sync(notes=notes)
    rig.sync(notes=notes)
    assert sorted((n["topic"], n["body"]) for n in db.notebook(rig.owner)) == [
        ("Interest", "preference text"), ("Little moment", "moment text"), ("Remember", "thought text")]
    assert [i["title"] for i in db.daily_items(rig.owner, DAY)] == ["task text"]


def test_rejects_places_strangers_and_pages(rig, db):
    device = dict(id=PHONE, ready=True, since=1)
    assert rig.web.post(URL, json=dict(device=device)).status_code == 403
    for extra in (dict(lat=1.0), dict(arrived="work"), dict(shown=["home"])):
        assert rig.web.post(URL, json=dict(device=device, **extra), headers=APP).status_code == 422
    other = db.upsert_user("Robin", "planner", "robin@example.org")
    routine(db, rig.owner)
    key = rig.adopt()[0]["key"]
    assert db.card(other, key) is None and db.request_result(other, "1" * 32) is None


def private(rig, tmp_path, clock, **more):
    day = dict(meals=[dict(slot="dinner", title="Tacos")], events=[dict(title="Practice", all_day=False, start="18:00", end="19:00")])
    path = tmp_path / "today.json"
    path.write_text(json.dumps(dict(as_of=clock().isoformat(), zone="America/Chicago", days={str(DAY): day},
                                    groceries=2, items=["Oat milk", "Lemons"])))
    return dataclasses.replace(rig.app_settings, auth="tailscale", care_enabled=True, context_owner=str(rig.owner),
                               context_file=str(path), **more)


def spots(db, settings, owner, now):
    from saturday import day_context
    return {c["ref"]["id"] if c["ref"]["kind"] == "place" else "pickup": c
            for c in delivery.placed(db, settings, owner, now, day_context.read(settings, owner, now), {})}


def test_place_cards_follow_the_real_day(rig, db, clock, tmp_path):
    routine(db, rig.owner, "Pick up the kids", "16:30")
    routine(db, rig.owner, "Dishes", "20:00")
    clock.set(2027, 3, 3, 12, 0)
    cards = spots(db, private(rig, tmp_path, clock), rig.owner, clock())
    assert cards["pickup"]["when"] == "leave:work" and cards["pickup"]["urgent"]
    assert cards["home"]["body"] == "Supper is Tacos. Still open: Dishes."
    assert cards["shop"]["body"] == "Oat milk\nLemons"
    assert cards["kind"]["when"] == "arrive:home"          # no budget known, so it costs nothing
    db.mark_routine(rig.owner, db.routines(rig.owner)[0]["id"], DAY, True)
    db.mark_routine(rig.owner, db.routines(rig.owner)[1]["id"], DAY, True)
    clock.set(2027, 3, 3, 19, 30)                          # the family file is now too old to use
    assert set(spots(db, private(rig, tmp_path, clock), rig.owner, clock())) <= {"kind", "shop"}


def test_kindness_spends_only_what_is_known_to_be_there(rig, db, clock, tmp_path):
    budget = tmp_path / "budget.json"
    row = dict(purpose="gifts", as_of=clock().isoformat(), available_minor=4000, currency="USD",
               period_start="2027-03-01", period_end_exclusive="2027-04-01")
    settings = private(rig, tmp_path, clock, budget_file=str(budget))
    budget.write_text(json.dumps(row))
    card = spots(db, settings, rig.owner, clock())["kind"]
    assert card["when"] == "arrive:shop" and "40" not in card["body"]
    budget.write_text(json.dumps(dict(row, available_minor=300)))
    assert spots(db, settings, rig.owner, clock())["kind"]["when"] == "arrive:home"


# --- evidence ---------------------------------------------------------------------------------


def errand(db, owner, text, key="c" * 32):
    db.sync_place_reminders(owner, [dict(key=key, place="Corner market", text=text)], [], 200)


def say(db, clock, owner, text, review=False, key="1" * 32):
    hear(db, clock(), HeardBatch(owner=owner, finished=[dict(key=key, text=text, at=int(clock().timestamp()), review=review)]))


def test_speech_only_asks_until_the_rule_is_on(rig, db, clock):
    errand(db, rig.owner, "Get lemons")
    say(db, clock, rig.owner, "got the lemons")
    assert rig.sync()["checks"] == dict(ask=[dict(key="c" * 32, title="Get lemons", why="You mentioned it to Listener")], finished=[])
    rig.sync(presses=[dict(id="1" * 32, key="c" * 32, do="wrong")])
    say(db, clock, rig.owner, "got the lemons")            # the same clip is read again
    assert rig.sync()["checks"]["ask"] == [] and len(db.place_reminders(rig.owner)) == 1


def test_a_rule_finishes_clear_evidence_and_undo_sticks(rig, db, clock):
    assert rig.sync()["rules"] == dict(errand=False, fuel=False)
    rig.sync(rules=dict(errand=True))
    errand(db, rig.owner, "Get lemons")
    say(db, clock, rig.owner, "got the lemons")
    assert db.place_reminders(rig.owner) == []
    [row] = rig.sync()["checks"]["finished"]
    rig.sync(presses=[dict(id="1" * 32, key=row["key"], do="undo")])
    say(db, clock, rig.owner, "got the lemons")
    assert len(db.place_reminders(rig.owner)) == 1 and rig.sync()["checks"] == dict(ask=[], finished=[])


@pytest.mark.parametrize("said,review,left,asked", [
    ("got the lemons", True, 2, 1),               # someone else was talking: ask
    ("got the lemon cake mix", False, 2, 1),      # contains the word, but is not the thing
    ("picked up the lemons", False, 1, 0),        # clear
    ("got the milk", False, 2, 0),
    ("got the soil", False, 2, 0),
])
def test_weak_or_unrelated_speech_never_finishes(rig, db, clock, said, review, left, asked):
    rig.sync(rules=dict(errand=True))
    errand(db, rig.owner, "Lemons")
    errand(db, rig.owner, "Return the library books", "d" * 32)
    say(db, clock, rig.owner, said, review)
    assert (len(db.place_reminders(rig.owner)), len(rig.sync()["checks"]["ask"])) == (left, asked)


def test_two_possible_matches_are_a_guess(rig, db, clock):
    rig.sync(rules=dict(errand=True))
    errand(db, rig.owner, "Milk")
    errand(db, rig.owner, "Oat milk", "d" * 32)
    say(db, clock, rig.owner, "got the oat milk and bread")
    assert len(db.place_reminders(rig.owner)) == 2 and rig.sync()["checks"]["ask"] == []
    say(db, clock, rig.owner, "got the oat milk", key="2" * 32)
    assert [r["text"] for r in db.place_reminders(rig.owner)] == ["Milk"]


def test_fuel_needs_a_fuel_purchase_and_a_fuel_reminder(rig, db, clock, tmp_path):
    path = tmp_path / "fuel.json"
    settings = dataclasses.replace(rig.app_settings, fuel_file=str(path), context_owner=str(rig.owner))
    evidence.set_rules(db, rig.owner, dict(fuel=True))
    errand(db, rig.owner, "Pay the gas bill")
    errand(db, rig.owner, "Fill up the van", "d" * 32)

    def write(**data):
        path.write_text(json.dumps(data))
        return evidence.fuel(db, settings, rig.owner, clock())

    assert evidence.fuel(db, rig.app_settings, rig.owner, clock()) == "off"
    assert evidence.fuel(db, settings, rig.owner, clock()) == "unavailable"
    now = clock().isoformat()
    assert write(as_of=now, fuel=[], merchant="x") == "unavailable"
    assert write(as_of="2027-02-27T06:00:00-06:00", fuel=[str(DAY)]) == "unavailable"
    assert write(as_of=now, fuel=["2027-03-02"]) == "ok" and not db.evidence(rig.owner)   # before the reminder
    assert write(as_of=now, fuel=[str(DAY)]) == "ok"       # the same day, so it could have been earlier
    assert [e["key"] for e in db.evidence(rig.owner)] == ["d" * 32] and len(db.place_reminders(rig.owner)) == 2
    clock.set(2027, 3, 4, 12, 0)
    assert write(as_of=clock().isoformat(), fuel=["2027-03-04"]) == "ok"
    assert [r["text"] for r in db.place_reminders(rig.owner)] == ["Pay the gas bill"]
