"""The daily list belongs to a planner. Only public reflections can leave the app."""

import dataclasses
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from saturday import daily
from saturday.config import load
from saturday.db import DB
from saturday.notify import Notifier
from saturday.scheduler import Scheduler
from saturday.web import create_app

DAY = date(2027, 3, 3)


@pytest.fixture
def client(settings, db, clock):
    return TestClient(create_app(settings, db=db, clock=clock))


def test_today_has_local_readings_suggestions_and_the_outing_budget(client, clock):
    response = client.get("/today")
    assert "no-store" in response.headers["cache-control"]
    assert "$150 left" in response.text
    assert "SAT_DAILY_NTFY_URL" in response.text
    assert client.get("/manifest.webmanifest").json()["start_url"] == "/today"
    assert "Plan coming by" in client.get("/").text
    seen = set()
    for hour, slot in zip((7, 12, 17), daily.SLOTS, strict=True):
        clock.set(2027, 3, 3, hour)
        body = client.get("/today").text
        verse = daily.reading(DAY, slot)
        seen.add(verse.reference)
        assert verse.text in body and verse.reference in body and "WEB" in body
        assert daily.suggestion(DAY, slot)[0] in body
        assert daily.suggestion(DAY, slot, 1)[0] in client.get("/today?idea=1").text
    assert len(seen) == 3


def test_all_gesture_types_are_selectable_for_partner_and_kids(client):
    for gesture, audiences in daily.IDEAS.items():
        for person, choices in audiences.items():
            params = {"gesture": gesture, "audience": person}
            page = client.get("/today", params=params)
            assert page.status_code == 200
            title, detail = daily.suggestion(DAY, daily.SLOTS[0], gesture=gesture, audience=person)
            assert title in page.text and detail in page.text
            assert title not in client.get("/today", params={**params, "idea": 1}).text
            assert all(len(action) <= 180 for _, action in choices)
    assert client.get("/today?audience=someone").status_code == 400
    assert client.get("/today?gesture=unknown").status_code == 400


def test_even_one_slot_a_day_rotates_through_every_gesture():
    expected = {pair for audiences in daily.IDEAS.values() for choices in audiences.values() for pair in choices}
    assert len(expected) == 40
    for slot in daily.SLOTS:
        assert {daily.suggestion(DAY + timedelta(days=i), slot) for i in range(len(expected))} == expected


def test_personal_list_is_scoped_by_sign_in_and_role(client, db, user):
    client.post("/today/add", data={"title": "Personal promise"})
    item = db.daily_items(user["id"], DAY)[0]
    assert "Personal promise" not in client.get("/").text
    assert "Personal promise" not in client.get("/learned").text
    other = db.upsert_user("Second", "planner", "second@example.test")
    client.cookies.set("sat_dev_user", str(other))
    assert "Personal promise" not in client.get("/today").text
    for action in ("remove", "done", "undo"):
        client.post(f"/today/items/{item['id']}", data={"action": action, "day": DAY.isoformat()})
    assert db.daily_items(user["id"], DAY) == [item]

    member = next(u for u in db.users() if u["role"] == "household")
    client.cookies.set("sat_dev_user", str(member["id"]))
    assert client.get("/today").url.path == "/"
    assert client.post("/today/add", data={"title": "test"}).status_code == 403
    assert client.post("/today/schedule").status_code == 403
    assert client.post(f"/today/items/{item['id']}", data={"action": "done", "day": DAY.isoformat()}).status_code == 403


def test_repeat_once_undo_stale_page_and_future_reminder(client, db, user, clock):
    for title, repeat in [("Kitchen", True), ("Laundry", False), ("Keep this", False)]:
        client.post("/today/add", data={"title": title, "kind": "Chore", "repeat": repeat})
    client.post("/today/add", data={"title": "Upcoming", "starts": "2027-03-04"})
    rows = db.daily_items(user["id"], DAY)
    assert len(rows) == 4

    def change(index, action, day=DAY):
        return client.post(f"/today/items/{rows[index]['id']}", data={"day": day.isoformat(), "action": action}).text

    assert "no longer available" in change(3, "done")
    assert "Undo Kitchen" in change(0, "done")
    assert "Complete Kitchen" in change(0, "undo")
    change(0, "done")
    change(1, "done")
    clock.set(2027, 3, 4, 0, 1)
    assert "day changed" in change(0, "done")
    body = client.get("/today").text
    assert "Complete Kitchen" in body and "Laundry" not in body
    assert "Complete Upcoming" in body and "Complete Keep this" in body
    assert "Kitchen" not in change(0, "remove", clock().date())


def test_make_a_gift_personal_and_move_it_to_friday(client, db, user, clock):
    item = db.add_daily_item(user["id"], "A playlist", "Family", DAY)
    path = f"/today/items/{item}"
    data = {"day": DAY.isoformat(), "action": "save", "title": "Songs from our first road trip", "starts": "2027-03-05"}
    assert 'role="alert"' in client.post(path, data={**data, "title": "  "}).text
    assert 'role="alert"' in client.post(path, data={**data, "starts": "2027-03-02"}).text
    assert not db.revise_daily_item(user["id"] + 1, item, DAY, "New", DAY)
    page = client.post(path, data=data).text
    assert "Songs from our first road trip" in page and "Complete Songs" not in page
    clock.set(2027, 3, 5, 7, 15)
    assert "Complete Songs from our first road trip" in client.get("/today").text


def test_reject_bad_values_and_keep_html_as_text(client, db, user):
    for data in [{"title": " "}, {"title": "a" * 181}, {"kind": "x"}, {"starts": "2027-02-28"}]:
        assert 'role="alert"' in client.post("/today/add", data={"title": "test", **data}).text
    assert not db.daily_items(user["id"], DAY)
    assert "&lt;b&gt;" in client.post("/today/add", data={"title": "<b>gift</b>"}).text


def test_personal_list_survives_restart(tmp_path):
    path = tmp_path / "daily.sqlite3"
    db = DB(path)
    owner = db.upsert_user("A", "planner", "a")
    db.add_daily_item(owner, "Wash towels", "Chore", DAY)
    assert DB(path).daily_items(owner, DAY)[0]["title"] == "Wash towels"


def test_daily_settings_validate_and_can_turn_off(client, db):
    assert daily.schedule(db) == {}
    client.post("/today/schedule", data={"enable_Morning": "yes", "Morning": "06:30", "Evening": "19:30"})
    assert daily.schedule(db) == {"Morning": "06:30"}
    for invalid in ("12:35", "10", "07:01:22", "bad", ""):
        result = client.post("/today/schedule", data={"enable_Morning": "yes", "Morning": invalid})
        assert "Check the time" in result.text
        assert daily.schedule(db) == {"Morning": "06:30"}
    client.post("/today/schedule")
    assert daily.schedule(db) == {}


def test_three_slots_are_separate_from_outing_push(client, db, user, settings, clock):
    sent = []
    config = dataclasses.replace(settings, ntfy_url="https://example.test/week", ntfy_token="week",
                                 daily_ntfy_url="https://example.test/day", daily_ntfy_token="day",
                                 public_url="https://example.test/app")
    jobs = client.app.state.jobs
    jobs.notifier = Notifier(db, config, lambda url, body, headers: sent.append((url, body.decode(), headers)))
    db.add_daily_item(user["id"], "Private text", "Reminder", DAY)
    scheduler = Scheduler(jobs)
    clock.set(2027, 3, 3, 7, 15)
    scheduler.tick()
    assert all("daily" not in n["kind"] for n in db.notifications())
    daily.save_schedule(db, {s.name: s.default for s in daily.SLOTS})
    for hour, minute in [(7, 16), (12, 30), (17, 59)]:
        clock.set(2027, 3, 3, hour, minute)
        scheduler.tick()
        assert Scheduler(jobs).tick() == []
    pushes = [s for s in sent if s[0] == config.daily_ntfy_url]
    assert len(pushes) == 3
    for slot, (_, body, headers) in zip(daily.SLOTS, pushes, strict=True):
        assert daily.reading(DAY, slot).text in body and "Private text" not in body
        assert daily.suggestion(DAY, slot)[1] in body
        assert headers["Click"] == "https://example.test/app/today"
        assert headers["Authorization"] == "Bearer day"
    assert all("WEB" not in body for url, body, _ in sent if url == config.ntfy_url)
    clock.set(2027, 3, 4, 7, 45)
    assert daily.due(db, clock()) is None
    clock.set(2027, 3, 4, 23, 10)
    assert daily.due(db, clock()) is None


def test_no_daily_topic_never_falls_back_to_outings(settings, db, client):
    jobs = client.app.state.jobs
    jobs.notifier = Notifier(db, dataclasses.replace(settings, ntfy_url="https://example.test/week"),
                             lambda *_: pytest.fail("sent to outings"))
    jobs.daily_prompt(DAY, daily.SLOTS[0])
    assert db.notifications()[0]["sent"] == 0


def test_topic_config_and_prefix(settings, db, clock, tmp_path):
    config = load({"SAT_ENV_FILE": str(tmp_path / "none"), "SAT_DAILY_NTFY_URL": "https://example.test/day/"})
    assert config.daily_ntfy_url == "https://example.test/day"
    app = create_app(dataclasses.replace(settings, base_path="/app"), db=db, clock=clock)
    client = TestClient(app, root_path="/app", follow_redirects=False)
    body = client.get("/today").text
    assert 'action="/app/today/add"' in body and 'href="/app/static/today.css' in body
    assert client.get("/manifest.webmanifest").json()["start_url"] == "/app/today"
    assert client.post("/today/add", data={"title": "Test"}).headers["location"] == "/app/today#list"
