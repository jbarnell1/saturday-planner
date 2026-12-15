"""Personal workflows, scoped data, calendar semantics, and optional integrations."""

import dataclasses
import json
from datetime import date, timedelta

import pytest
from conftest import response, text
from fastapi.testclient import TestClient

from saturday import daily, family, ics
from saturday.config import load
from saturday.notify import Notifier
from saturday.scheduler import Scheduler
from saturday.web import create_app

DAY = date(2027, 3, 3)
NOTE = dict(person="Reader", topic="Interest", body="Wants to learn hand lettering", pinned=True,
            day=DAY.isoformat(), at="09:05", alert=True)
BLOCK = dict(kind="Date", title="Walk around the lake", day=DAY.isoformat(), at="17:00", until="18:15",
             coverage="Needed", helper="First volunteer", alternate="Other volunteer", detail="Bring the picnic",
             alert=True, repeat="once")
PROMPT = dict(gesture="Time", audience="partner", moment=family.MOMENTS[1])


@pytest.fixture
def client(settings, db, clock):
    return TestClient(create_app(settings, db=db, clock=clock))


@pytest.mark.parametrize("url", ["/notebook", "/time", "/review", "/reflect", "/today", "/today/routines"])
def test_private_pages(client, db, url):
    page = client.get(url)
    assert page.status_code == 200 and "no-store" in page.headers["cache-control"]
    member = next(u for u in db.users() if u["role"] == "household")
    client.cookies.set("sat_dev_user", str(member["id"]))
    assert client.get(url, follow_redirects=False).status_code in (403, 303)
    assert client.post("/notebook/save", data=NOTE).status_code == 403
    assert client.post("/time/save", data=BLOCK).status_code == 403
    assert client.post("/today/suggest", data=PROMPT).status_code == 403
    assert client.post("/today/inventory").status_code == 403


def test_no_cross_account_access_or_shared_content(client, user, db, settings):
    client.post("/notebook/save", data=NOTE)
    client.post("/time/save", data=BLOCK)
    entry = db.notebook(user["id"])[0]
    block = db.family_time(user["id"], DAY, DAY)[0]
    assert entry["body"] in client.get("/today").text and block["title"] in client.get("/today").text
    for page in (client.get(url).text for url in ("/", "/plan", "/learned", "/settings")):
        assert entry["body"] not in page and block["title"] not in page
    assert entry["body"] not in ics.build_feed(db, settings.tz)
    other = db.upsert_user("Other", "planner", "second@example.test")
    client.cookies.set("sat_dev_user", str(other))
    for url in ("/notebook", "/time", "/review", "/reflect", "/today"):
        html = client.get(url).text
        assert entry["body"] not in html and block["title"] not in html
    for url in (f"/notebook?edit={entry['id']}", f"/time?note={entry['id']}", f"/time?edit={block['id']}"):
        assert client.get(url).status_code == 404
    assert client.post("/notebook/save", data=dict(NOTE, item=entry["id"])).status_code == 404
    assert client.post("/time/save", data=dict(BLOCK, item=block["id"])).status_code == 404
    assert client.post(f"/notebook/{entry['id']}/action", data={"action": "delete"}).status_code == 404
    assert client.post(f"/time/{block['id']}/action", data={"action": "delete"}).status_code == 404
    assert client.post("/today/suggest", data=dict(PROMPT, note=entry["id"])).status_code == 404
    assert db.entry(user["id"], entry["id"]) == entry and db.block(user["id"], block["id"]) == block


def test_notebook_follow_through(client, user, db, clock):
    page = client.post("/notebook/save", data=NOTE)
    assert "Note saved" in page.text and NOTE["body"] in page.text
    [entry] = db.notebook(user["id"])
    item = entry["id"]
    action = f"/notebook/{item}/action"
    assert NOTE["body"] in client.post("/notebook/search", data={"query": "LETTERING"}).text
    assert NOTE["body"] not in client.post("/notebook/search", data={"query": "badminton"}).text
    assert NOTE["body"] in client.get(f"/time?note={item}").text
    client.post(action, data={"action": "pin"})
    client.post(action, data={"action": "snooze"})
    assert NOTE["body"] not in client.get("/today").text
    clock.set(2027, 3, 4, 8)
    assert NOTE["body"] in client.get("/today").text
    client.post(action, data={"action": "done"})
    assert NOTE["body"] not in client.get("/today").text
    assert NOTE["body"] in client.get("/notebook").text
    client.post(action, data={"action": "undo"})
    edited = client.post("/notebook/save", data=dict(NOTE, item=item, topic="Prayer", body="A <story>"))
    assert "A &lt;story&gt;" in edited.text and "A &lt;story&gt;" in client.get("/reflect").text
    client.post(action, data={"action": "delete"})
    assert db.notebook(user["id"]) == []


def test_little_moments_are_private_and_quiet(client, user, db, clock):
    owner = user["id"]
    moment = dict(topic=family.MOMENT_TOPIC, body="A cloud shaped like a teapot")
    client.post("/notebook/save", data=dict(body="Buy a teapot"))
    page = client.post("/notebook/save", data=moment)
    assert page.url.query == b"view=moments" and "Moment saved." in page.text
    assert "no-store" in page.headers["cache-control"]
    assert moment["body"] in page.text and "Buy a teapot" not in page.text
    for phrase in ("Plan time", "Find a thoughtful way", 'name="pinned"', 'name="day"', 'name="alert"'):
        assert phrase not in page.text
    entry = db.notebook(owner)[0]
    item = entry["id"]
    action = f"/notebook/{item}/action"
    assert entry["person"] == "" and not entry["remind"] and not entry["pinned"]
    assert moment["body"] in client.get("/notebook").text
    for url in ("/today", "/review", "/notebook?view=reminders", "/notebook?view=pinned"):
        assert moment["body"] not in client.get(url).text
    for verb in ("pin", "snooze", "undo", "done"):
        assert client.post(action, data=dict(action=verb)).status_code == 400
    for bad in (dict(pinned=True), dict(day=str(DAY)), dict(alert=True)):
        assert "without pins" in client.post("/notebook/save", data=dict(moment, item=item, **bad)).text
    assert client.get(f"/time?note={item}").status_code == 404
    assert client.post("/today/suggest", data=dict(PROMPT, note=item)).status_code == 404
    clock.set(2027, 3, 5, 10)
    assert "Edit moment" in client.get(f"/notebook?edit={item}").text
    client.post("/notebook/save", data=dict(moment, item=item, person="Robin"))
    assert db.entry(owner, item)["saved"] == entry["saved"]
    for needle in ("ROBIN", "teapot"):
        result = client.post("/notebook/search", data=dict(view="moments", query=needle))
        assert moment["body"] in result.text and "Buy a teapot" not in result.text
    other = db.upsert_user("Other", "planner", "other@example.test")
    client.cookies.set("sat_dev_user", str(other))
    assert moment["body"] not in client.get("/notebook?view=moments").text
    assert client.post(action, data={"action": "restore"}).status_code == 404
    assert client.post("/notebook/save", data=dict(moment, item=item)).status_code == 404
    client.cookies.set("sat_dev_user", str(owner))
    assert "Moment deleted." in client.post(action, data=dict(action="delete")).text
    assert not db.entry(owner, item)


def test_move_a_memory_without_losing_reminders(client, user, db):
    owner = user["id"]
    note = dict(body="A funny little dance", topic="Remember")
    assert "Keep as a moment" in client.post("/notebook/save", data=note).text
    [entry] = db.notebook(owner)
    item = entry["id"]
    action = f"/notebook/{item}/action"
    assert "Saved to Little moments" in client.post(action, data=dict(action="keep")).text
    assert db.entry(owner, item) == dict(entry, topic=family.MOMENT_TOPIC)
    assert client.post("/notebook/save", data=dict(NOTE, item=item)).status_code == 404
    client.post(action, data=dict(action="restore"))
    assert db.entry(owner, item) == entry
    for extra in (dict(pinned=True), dict(day=str(DAY), alert=True)):
        client.post("/notebook/save", data=dict(note, item=item, **extra))
        before = db.entry(owner, item)
        assert client.post(action, data=dict(action="keep")).status_code == 409
        assert db.entry(owner, item) == before


def test_pinned_reminder_sleeps_until_tomorrow(client, user, db, clock):
    client.post("/notebook/save", data=NOTE)
    [entry] = db.notebook(user["id"])
    client.post(f"/notebook/{entry['id']}/action", data={"action": "snooze"})
    assert NOTE["body"] not in client.get("/today").text
    clock.set(2027, 3, 4, 9)
    assert NOTE["body"] in client.get("/today").text


def test_quick_suggestions_stay_short():
    for moment in family.MOMENTS[:2]:
        for gesture, audiences in daily.IDEAS.items():
            for who in audiences:
                ideas = family.suggestions(gesture, who, moment, DAY)
                assert ideas and "ten minutes" not in str(ideas) and "half hour" not in str(ideas)


def test_form_errors_keep_drafts_and_old_blocks_are_accessible(client, user, db, clock):
    response = client.post("/notebook/save", data=dict(NOTE, at="23:00"))
    assert NOTE["body"] in response.text and NOTE["body"] not in str(response.headers)
    client.post("/time/save", data=BLOCK)
    response = client.post("/time/save", data=dict(BLOCK, title="A different plan", repeat="weekly"))
    assert "overlap" in response.text and 'value="A different plan"' in response.text
    assert 'value="weekly" selected' in response.text and BLOCK["alternate"] in response.text
    clock.set(2027, 4, 4, 10)
    assert BLOCK["title"] in client.get("/time").text
    [row] = db.family_time(user["id"], DAY, DAY)
    client.post(f"/time/{row['id']}/action", data={"action": "delete"})
    assert BLOCK["title"] not in client.get("/time").text


@pytest.mark.parametrize("invalid", [dict(topic="Bogus"), dict(body="  "), dict(body="x"*2001),
                                    dict(at="23:00"), dict(day=""), dict(at="9AM"), dict(day="invalid")])
def test_bad_notes_do_not_save(client, db, user, invalid):
    assert 'role="alert"' in client.post("/notebook/save", data={**NOTE, **invalid}).text
    assert not db.notebook(user["id"])


def test_time_series_coverage_and_atomic_overlap(client, user, db):
    assert "Time saved" in client.post("/time/save", data=dict(BLOCK, repeat="weekly", coverage="Confirmed")).text
    rows = db.family_time(user["id"], DAY, DAY + timedelta(days=50))
    assert [r["day"] for r in rows] == ["2027-03-03", "2027-03-10", "2027-03-17", "2027-03-24"]
    assert [r["helper"] for r in rows] == [BLOCK["helper"], BLOCK["alternate"]] * 2
    assert [r["coverage"] for r in rows] == ["Confirmed", "Needed", "Needed", "Needed"]
    assert "overlap" in client.post("/time/save", data=dict(BLOCK, repeat="fortnightly")).text
    assert len(db.family_time(user["id"], DAY, DAY + timedelta(days=50))) == 4
    client.post(f"/time/{rows[1]['id']}/action", data=dict(action="confirm"))
    assert db.block(user["id"], rows[1]["id"])["coverage"] == "Confirmed"
    assert client.post(f"/time/{rows[1]['id']}/action", data=dict(action="done")).status_code == 400
    moved = dict(BLOCK, item=rows[0]["id"], day="2027-03-05", kind="Creative", coverage="I’ve got it")
    client.post("/time/save", data=moved)
    row = db.block(user["id"], rows[0]["id"])
    assert row["helper"] == "" and row["day"] == moved["day"]
    client.post(f"/time/{row['id']}/action", data={"action": "delete"})
    assert not db.block(user["id"], row["id"])


def test_monthly_time_and_alert_input():
    blocks = family.blocks(**dict(BLOCK, repeat="monthly", day="2027-05-29"))
    assert [b["day"] for b in blocks] == ["2027-05-29", "2027-06-26", "2027-07-31"]
    for bad in (dict(at="22:05", until="23:00"), dict(until="16:00"), dict(day="x"), dict(repeat="invalid")):
        with pytest.raises(ValueError):
            family.blocks(**{**BLOCK, **bad})


def test_followups_and_time_share_one_generic_alert(client, user, db, settings, clock):
    client.post("/notebook/save", data=NOTE)
    client.post("/time/save", data=dict(BLOCK, at="09:05", until="10:00"))
    sent = []
    jobs = client.app.state.jobs
    jobs.notifier = Notifier(db, dataclasses.replace(settings, daily_ntfy_url="https://example.test/private"),
                             lambda url, data, headers: sent.append((data, headers)))
    clock.set(2027, 3, 3, 9, 6)
    Scheduler(jobs).tick()
    Scheduler(jobs).tick()
    assert len(sent) == 1 and sent[0][0] == b"Open Today to check your list."
    log = str(sent) + str(db.notifications()) + str(db.job_runs())
    assert NOTE["body"] not in log and BLOCK["title"] not in log and BLOCK["helper"] not in log


def test_reference_and_pause_leave_outings_alone(client, db, clock, settings):
    jobs = client.app.state.jobs
    sent = []
    config = dataclasses.replace(settings, daily_ntfy_url="https://example.test/reading")
    jobs.notifier = Notifier(db, config, lambda url, body, headers: sent.append(body.decode()))
    form = dict(enable_Morning="yes", Morning="09:05", reference_only="yes", pause="yes")
    client.post("/today/schedule", data=form)
    client.post("/notebook/save", data=NOTE)
    clock.set(2027, 3, 3, 9, 6)
    Scheduler(jobs).tick()
    assert not sent and "Paused today" in client.get("/reflect").text
    clock.set(2027, 3, 4, 9, 6)
    Scheduler(jobs).tick()
    verse = daily.reading(clock().date(), daily.SLOTS[0])
    assert sent == [f"{verse.reference} (WEB)"]


def test_personal_routes_dont_fall_back(client, db, clock, user, tmp_path):
    owner = user["id"]
    config = load({"SAT_ENV_FILE": str(tmp_path / "none"), "SAT_DAILY_NTFY_URL": "https://example.test/shared",
                   f"SAT_REMINDER_NTFY_URL_{owner}": "https://example.test/first/",
                   f"SAT_REMINDER_NTFY_TOKEN_{owner}": "test-token"})
    sent = []
    jobs = client.app.state.jobs
    jobs.notifier = Notifier(db, config, lambda url, body, headers: sent.append((url, headers)))
    client.post("/notebook/save", data=NOTE)
    other = db.upsert_user("Another", "planner", "new@example.test")
    db.save_entry(other, 0, family.note(clock(), **dict(NOTE, at="09:06")))
    clock.set(2027, 3, 3, 9, 6)
    Scheduler(jobs).tick()
    Scheduler(jobs).tick()
    [(url, headers)] = sent
    assert url == "https://example.test/first" and headers["Authorization"] == "Bearer test-token"
    assert "test-token" not in str(db.job_runs()) + str(db.notifications())


def test_assistant_is_only_an_explicit_selector(settings, db, user, clock, fake):
    api = fake([response(text("2")), response(text("9999"))])
    client = TestClient(create_app(settings, db=db, clock=clock, claude_client=api))
    client.post("/notebook/save", data=NOTE)
    note = db.notebook(user["id"])[0]["id"]
    data = dict(PROMPT, note=note)
    assert "Selected locally" in client.post("/today/suggest", data=data).text and not api.requests
    data["use_ai"] = True
    html = client.post("/today/suggest", data=data).text
    assert "Selected by Claude" in html and NOTE["body"] in html
    assert family.suggestions(**PROMPT, day=DAY)[2][0] in html
    [request] = api.requests
    assert "tools" not in request and NOTE["body"] not in str(request) and NOTE["person"] not in str(request)
    assert "Local suggestion" in client.post("/today/suggest", data=data).text
    db.set_setting("api_cap", 0)
    assert "Local suggestion" in client.post("/today/suggest", data=data).text
    assert client.post("/today/suggest", data=dict(data, moment="unlisted")).status_code == 400
    assert len(api.requests) == 2 and not db.daily_items(user["id"], DAY)


def test_starter_inventory_and_review_credit(client, db, user, clock):
    client.post("/today/inventory")
    client.post("/today/inventory")
    rows = db.routines(user["id"])
    assert len(rows) == 8 and all(not r["mine"] and not r["alert"] for r in rows)
    row = next(r for r in rows if r["cycle"] == "daily")
    client.post("/today/routines/save", data=dict(row, item=row["id"], minutes=15, mine=True, alert=False))
    path = f"/today/routines/{row['id']}/mark"
    for _ in range(2):
        client.post(path, data=dict(day=DAY.isoformat(), done=True))
    assert "15 min checked off" in client.get("/review").text
    clock.set(2027, 3, 4, 12)
    client.post(path, data=dict(day="2027-03-04", done=True))
    assert "30 min checked off" in client.get("/review").text
    client.post(path, data=dict(day="2027-03-04", done=False))
    assert "15 min checked off" in client.get("/review").text


def test_scripture_and_prayer_are_distinct(client):
    assert len(daily.VERSES) == len(daily.PRACTICE) == 16
    for verse in daily.VERSES:
        assert daily.PRACTICE[verse.reference]
    page = client.get("/reflect").text
    for slot in daily.SLOTS:
        reading = daily.reading(DAY, slot)
        assert reading.text in page and daily.PRACTICE[reading.reference] in page
    assert daily.PRAYERS[DAY.weekday()][1] in page


def test_departure_steps_are_scoped_and_clashes_are_visible(client, db, user):
    planner = client.app.state.planner
    sat = planner.this_saturday()
    planner.generate(sat)
    plan = planner.decide(planner.options(sat)[0]["id"], user["id"])
    assert "Out the door" in client.get("/today").text
    client.post("/time/save", data=dict(BLOCK, day=sat.isoformat(), at="07:00", until="15:00"))
    assert "Overlaps a planned outing" in client.get("/time").text
    client.post("/today/pack", data=dict(plan_id=plan["id"], index=0, done=True))
    assert family.departure(db, user["id"], plan)["steps"][0]["done"]
    assert not family.departure(db, user["id"] + 1, plan)["steps"][0]["done"]
    assert "changed" in client.post("/today/pack", data=dict(plan_id=0, index=0, done=True)).text


def test_budget_reader_rejects_stale_ambiguous_or_wrong_data(tmp_path, clock):
    path = tmp_path / "balances.json"
    base = dict(purpose="gifts", available_minor=790, period_start="2027-03-01",
                period_end_exclusive="2027-04-01", currency="USD", as_of=clock().isoformat())

    def read(payload):
        path.write_text(json.dumps(payload))
        return family.budget(str(path), clock(), "gifts", DAY)

    assert read(base)["available"] == 7.9
    path.write_text(json.dumps(base) + " " * 65537)
    assert family.budget(str(path), clock(), "gifts", DAY) == {"unavailable": True}
    assert read(dict(base, available_minor=-25))["available"] == -0.25
    for value in ([base, base], [], dict(base, purpose="family_outings"), dict(base, available_minor=True),
                  dict(base, currency="EUR"), dict(base, as_of="2027-03-01T09:00:00Z"),
                  dict(base, as_of="2027-04-01T00:00:00Z"), dict(base, period_end_exclusive=DAY.isoformat())):
        assert read(value) == {"unavailable": True}
    assert family.budget("", clock(), "gifts", DAY) == {}


def test_emerging_weekend_plans_are_visible_when_reserving(client):
    client.post("/time/save", data=dict(BLOCK, day="2027-03-06", kind="Solo"))
    assert BLOCK["title"] in client.get("/today/routines").text
    assert BLOCK["title"] not in client.get("/").text


def test_configured_budget_is_read_only_and_separates_gifts(settings, db, clock, tmp_path):
    path = tmp_path / "summary.json"
    app = create_app(dataclasses.replace(settings, budget_file=str(path)), db=db, clock=clock)
    client = TestClient(app)
    row = dict(currency="USD", period_start="2027-03-01", period_end_exclusive="2027-04-01", as_of=clock().isoformat())
    outing = dict(row, purpose="family_outings", available_minor=2100)
    path.write_text(json.dumps(outing))
    page = client.get("/today?gesture=Gifts").text
    assert "$21 available" in page and "$150 left" in page and "Gift budget unavailable" in page
    assert "Stay under" not in page
    balances = json.dumps([outing, dict(row, purpose="gifts", available_minor=740)])
    path.write_text(balances)
    assert "Stay under $7.40" in client.get("/time").text
    assert "$7.40" not in client.get("/").text and path.read_text() == balances


def test_prefix_links_on_personal_pages(settings, db, clock):
    app = create_app(dataclasses.replace(settings, base_path="/app"), db=db, clock=clock)
    client = TestClient(app, root_path="/app", follow_redirects=False)
    for url in ("/today", "/notebook", "/review", "/reflect", "/time", "/today/routines", "/plan"):
        page = client.get(url).text
        assert 'href="/app/notebook"' in page and 'href="/app/static/family.css' in page
        assert 'action="/today' not in page and 'href="/time' not in page
