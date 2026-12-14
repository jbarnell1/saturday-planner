"""Calendar routines belong to one planner. Only an explicit hold changes the outing schedule."""

import dataclasses
import json
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from saturday import ics, routines
from saturday.notify import Notifier
from saturday.scheduler import Scheduler
from saturday.web import create_app

DAY = date(2027, 3, 3)
ROOT = "/today/routines"
ROW = dict(title="Water the herbs", starts=DAY.isoformat(), cycle="weekly", detail="Check the basil", at="08:15",
           mine=True, minutes=10)


@pytest.fixture
def client(settings, db, clock):
    return TestClient(create_app(settings, db=db, clock=clock))


@pytest.mark.parametrize(("start", "cycle", "yes", "no"), [
    ("2027-01-01", "daily", "2027-01-02", "2026-12-31"),
    ("2027-12-31", "weekly", "2028-01-07", "2028-01-08"),
    ("2027-12-31", "fortnightly", "2028-01-14", "2028-01-07"),
    ("2027-01-09", "monthly", "2027-02-13", "2027-02-06"),
    ("2027-01-30", "monthly", "2027-02-27", "2027-02-20"),
    ("2027-01-05", "monthday", "2027-02-05", "2027-02-02"),
    ("2027-01-31", "monthday", "2027-02-28", "2027-03-28"),
    ("2028-01-31", "monthday", "2028-02-29", "2028-02-28"),
    ("2027-12-30", "days:3", "2028-01-02", "2028-01-03"),
    ("2028-02-27", "days:3", "2028-03-01", "2028-02-29"),
    ("2028-02-29", "yearly", "2029-02-28", "2032-02-28"),
])
def test_calendar_dates(start, cycle, yes, no):
    row = dict(ROW, starts=start, cycle=cycle)
    assert routines.occurs(row, date.fromisoformat(start))
    assert routines.occurs(row, date.fromisoformat(yes))
    assert not routines.occurs(row, date.fromisoformat(no))


def test_interval_and_all_day_end_to_end(client, db, user, clock):
    form = dict(ROW, cycle="interval", interval="3", alert=True)
    assert "Routine saved" in client.post(ROOT + "/save", data=form).text
    [item] = db.routines(user["id"])
    assert item["cycle"] == "days:3"
    editor = client.get(ROOT + f"?edit={item['id']}").text
    assert 'value="interval" selected' in editor and "Every 3 days" in editor
    assert [len(d["rows"]) for d in routines.agenda([item], DAY)["days"]] == [1, 0, 0, 1, 0, 0, 1]
    for day in (3, 4, 6, 9):
        clock.set(2027, 3, day, 8, 15)
        assert routines.due_alerts(db, clock()) == (["08:15"] if day != 4 else [])
    all_day = dict(ROW, item=item["id"], at="", cycle="monthday")
    assert "Alerts are available" in client.post(ROOT + "/save", data=dict(all_day, alert=True)).text
    assert "Monthly on day 3" in client.post(ROOT + "/save", data=all_day).text
    clock.set(2027, 4, 3, 8, 15)
    assert "All day" in client.get("/today").text
    assert not routines.due_alerts(db, clock())
    assert routines.parse_file(json.dumps([dict(ROW, cycle="days:12", at="")]).encode())[0]["at"] == ""


@pytest.mark.parametrize("cycle", ["interval", "days:0", "days:1", "days:366", "days:3.5", "days:abc"])
def test_bad_intervals(cycle):
    with pytest.raises(ValueError):
        routines.validate(dict(ROW, cycle=cycle))


def test_effort_counts_only_entered_estimates():
    rows = [dict(ROW, cycle="daily"), dict(ROW, mine=False, minutes=30), dict(ROW, minutes=0)]
    agenda = routines.agenda(rows, DAY)
    assert (agenda["mine"], agenda["total"]) == (70, 100)
    assert [len(d["rows"]) for d in agenda["days"]] == [2, 1, 1, 1, 1, 1, 1]


def test_add_edit_finish_undo_repeat_remove(client, db, user, clock):
    assert "Routine saved" in client.post(ROOT + "/save", data=ROW).text
    item = db.routines(user["id"])[0]["id"]
    assert "unique title" in client.post(ROOT + "/save", data=ROW).text
    assert 'name="item"' in client.get(ROOT + f"?edit={item}").text
    client.post(ROOT + "/save", data=dict(ROW, item=item, title="Water plants"))
    assert "Water plants" in client.get("/today").text

    def mark(done):
        return client.post(f"{ROOT}/{item}/mark", data={"done": done, "day": DAY.isoformat()}).text

    assert "Undo Water plants" in mark(True)
    assert "Complete Water plants" in mark(False)
    mark(True)
    clock.set(2027, 3, 4, 7, 0)
    assert "Water plants" not in client.get("/today").text
    clock.set(2027, 3, 10, 7, 0)
    assert "Complete Water plants" in client.get("/today").text
    assert "refreshed list" in mark(True)
    client.post(f"{ROOT}/{item}/remove")
    assert not db.routines(user["id"])


def test_owner_scope_and_shared_surfaces(client, db, user, settings):
    private = dict(ROW, title="Organize the stamp album", detail="Start with the green binder")
    db.import_routines(user["id"], [private])
    item = db.routines(user["id"])[0]["id"]
    assert "no-store" in client.get(ROOT).headers["cache-control"]
    assert private["title"] in client.get(ROOT).text
    assert private["detail"] in client.get("/today").text
    for path in ("/", "/plan", "/learned", "/settings"):
        assert private["title"] not in client.get(path).text
    assert private["title"] not in ics.build_feed(db, settings.tz)
    other = db.upsert_user("Other", "planner", "other@example.test")
    client.cookies.set("sat_dev_user", str(other))
    assert private["title"] not in client.get(ROOT).text
    assert private["detail"] not in client.get("/today").text
    assert client.get(ROOT + f"?edit={item}").status_code == 404
    client.post(ROOT + "/save", data=dict(ROW, item=item, title="Someone else"))
    client.post(f"{ROOT}/{item}/mark", data={"done": True, "day": DAY.isoformat()})
    client.post(f"{ROOT}/{item}/remove")
    [saved] = db.routines(user["id"])
    assert saved["title"] == private["title"] and not saved["done_on"]
    member = next(u for u in db.users() if u["role"] == "household")
    client.cookies.set("sat_dev_user", str(member["id"]))
    assert client.get(ROOT).status_code == 403
    assert client.post(ROOT + "/hold", data={"day": "2027-03-06"}).status_code == 403
    assert client.post(ROOT + "/save", data=ROW).status_code == 403


def test_import_is_opt_in_atomic_and_repeatable(settings, db, clock, client):
    def upload(c, rows):
        return c.post(ROOT + "/import", files={"file": ("list.json", json.dumps(rows), "application/json")})

    assert upload(client, [ROW]).status_code == 403
    owner = db.upsert_user("Reader", "planner", "reader@example.test")
    signed = TestClient(create_app(dataclasses.replace(settings, auth="tailscale"), db=db, clock=clock),
                        headers={"Tailscale-User-Login": "reader@example.test"})
    for bad in ({"alert": True}, {"owner": 1}, {"mine": 1}, {"minutes": -1}, {"starts": "bad"}, {"at": "27:00"}):
        assert 'role="alert"' in upload(signed, [ROW, dict(ROW, **bad)]).text
        assert not db.routines(owner)
    assert "Added 1" in upload(signed, [ROW]).text
    assert "Skipped 1" in upload(signed, [dict(ROW, detail="New")]).text
    [saved] = db.routines(owner)
    assert not saved["alert"] and saved["detail"] == ROW["detail"]
    assert not db.blackouts(DAY.isoformat()) or all(b["reason"] != "Reserved" for b in db.blackouts())
    for data in (b"{}", b"not JSON", b" " * 65537):
        with pytest.raises(ValueError):
            routines.parse_file(data)


def test_holds_are_explicit_generic_and_do_not_overwrite_plans(client, db, user):
    sat = DAY + timedelta(days=3)
    db.import_routines(user["id"], [dict(ROW, cycle="monthly", starts=sat.isoformat())])
    planner = client.app.state.planner
    assert "Water the herbs" in client.get(ROOT).text
    assert "Saturday reserved" not in client.get("/").text
    assert "Choose an upcoming" in client.post(ROOT + "/hold", data={"day": DAY.isoformat()}).text
    for _ in range(2):
        client.post(ROOT + "/hold", data={"day": sat.isoformat()})
    holds = [b for b in db.blackouts() if b["date"] == sat.isoformat()]
    assert len(holds) == 1 and holds[0]["reason"] == "Reserved"
    assert "Saturday reserved" in client.get("/").text and "Saturday reserved" in client.get("/today").text
    assert not planner.generate(sat).options
    client.post("/settings/blackout", data={"delete": holds[0]["id"]})
    assert planner.generate(sat).options
    assert "Review the existing plan" in client.post(ROOT + "/hold", data={"day": sat.isoformat()}).text
    assert planner.options(sat)


def test_generic_reminder_deduplication_quiet_hours_and_no_text(client, db, clock, settings, user):
    jobs = client.app.state.jobs
    config = dataclasses.replace(settings, daily_ntfy_url="https://example.test/daily", ntfy_url="https://example.test/week")
    sent = []
    jobs.notifier = Notifier(db, config, lambda url, body, headers: sent.append((url, body.decode(), headers)))
    assert "Alerts are available" in client.post(ROOT + "/save", data=dict(ROW, at="23:00", alert=True)).text
    for title in ("Water the herbs", "Repot basil"):
        client.post(ROOT + "/save", data=dict(ROW, title=title, alert=True))
    client.post(ROOT + "/save", data=dict(ROW, title="Unclaimed", alert=True, mine=False, at="08:16"))
    clock.set(2027, 3, 3, 8, 14)
    assert routines.due_alerts(db, clock()) == []
    clock.set(2027, 3, 3, 8, 18)
    assert routines.due_alerts(db, clock()) == ["08:15"]
    Scheduler(jobs).tick()
    Scheduler(jobs).tick()
    pushes = [msg for msg in sent if msg[0] == config.daily_ntfy_url]
    assert len(pushes) == 1 and pushes[0][1] == "Open Today to check your list."
    assert "basil" not in str(db.notifications()) + str(db.job_runs())
    clock.set(2027, 3, 3, 8, 25)
    assert not routines.due_alerts(db, clock())
    clock.set(2027, 3, 10, 8, 15)
    for r in db.routines(user["id"]):
        db.mark_routine(user["id"], r["id"], clock().date(), True)
    assert not routines.due_alerts(db, clock())
