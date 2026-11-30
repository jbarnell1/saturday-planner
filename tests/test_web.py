"""The pages, through the real app with the demo seed. Sign-in, roles and the full week."""

from __future__ import annotations

import dataclasses
from datetime import date
from html import unescape
from urllib.parse import parse_qs, quote_plus, urlparse

import pytest
from fastapi.testclient import TestClient

from saturday.plans import route_url
from saturday.web import create_app

SAT = date(2027, 3, 6)


@pytest.fixture
def app(settings, db, clock):
    return create_app(settings, db=db, clock=clock)


@pytest.fixture
def client(app):
    return TestClient(app, follow_redirects=True)


def as_household(client, db):
    sam = next(u for u in db.users() if u["role"] == "household")
    client.cookies.set("sat_dev_user", str(sam["id"]))
    return sam


def test_every_page_renders_for_the_planner(client):
    for path in ["/", "/plan", "/plan?date=2027-03-10", "/ideas", "/ideas?status=verify", "/ideas?status=inbox",
                 "/ideas?town=Cedar+Bend&role=kids&cost=free&month=3&visited=no", "/add", "/surprise", "/learned",
                 "/settings", "/healthz", "/manifest.webmanifest", "/sw.js", "/api/status"]:
        response = client.get(path)
        assert response.status_code == 200, (path, response.text[:300])


def test_the_whole_week_from_options_to_wrap_up(client, db, clock, app):
    planner = app.state.planner
    assert "Plan coming by Thursday" in client.get("/").text
    page = client.post("/plan/generate", data={"date": SAT.isoformat()}).text
    assert "Approve this one" in page and "Claude was not used: no API key is set" in page
    assert "Budget left" in page and "$150" in page
    options = planner.options(SAT)
    assert len(options) == 2

    page = client.post(f"/plan/{options[0]['id']}/decide").text
    assert "Confirm hours" in page
    plan = planner.current(SAT)
    assert plan["status"] == "decided"
    # Discussed is refused until every stop's hours are confirmed.
    assert "Confirm the hours" in client.post(f"/plan/{plan['id']}/discuss").text
    assert "Plan coming by Thursday" in client.get("/").text
    for stop in plan["stops"]:
        if stop["idea_id"]:
            client.post(f"/stop/{stop['id']}/confirm", data={"confirmed": "1"})
    page = client.post(f"/plan/{plan['id']}/discuss").text
    assert "on the household page now" in page

    home = client.get("/").text
    assert "Leave" in home and plan["stops"][0]["name"] in home and "Plan coming" not in home

    clock.set(2027, 3, 7, 9, 0)
    assert "Wrap up" in client.get("/").text
    page = client.post(f"/wrapup/{plan['id']}", data={"actual_cost": "21.50", "rating_kids": "3",
                                                     "rating_adults": "2", "repeat": "yes", "note": "Good one"}).text
    assert "Logged" in page
    done = db.plan(plan["id"])
    assert done["status"] == "done" and done["actual_cost"] == 21.5 and done["rating_kids"] == 3
    assert planner.counters(date(2027, 3, 13)).spent == 21.5


def test_a_route_link_carries_every_stop_in_order_and_no_starting_point():
    stops = [
        {"idea_id": 1, "name": "Maple Falls Zoo", "address": "100 Zoo Rd, Maple Falls", "town": "Maple Falls"},
        {"idea_id": None, "name": "Lunch out", "address": "", "town": "Maple Falls"},
        {"idea_id": 2, "name": "Tin Cup | Coffee", "address": "", "town": "Maple Falls"},
        {"idea_id": 3, "name": "Front Street shops", "address": "", "town": "Cedar Bend"},
    ]
    query = parse_qs(urlparse(route_url(stops, {1: "place-zoo", 2: "place-cup", 3: "place-shops"})).query)
    assert query == {
        "api": ["1"], "travelmode": ["driving"],
        "waypoints": ["Maple Falls Zoo, 100 Zoo Rd, Maple Falls|Tin Cup   Coffee, Maple Falls"],
        "waypoint_place_ids": ["place-zoo|place-cup"],
        "destination": ["Front Street shops, Cedar Bend"], "destination_place_id": ["place-shops"],
    }, "no origin: Maps starts from where the phone is, and a stop that is not a place is left out"

    partly = parse_qs(urlparse(route_url(stops, {1: "place-zoo"})).query)
    assert "waypoint_place_ids" not in partly and "destination_place_id" not in partly, "one ID per stop, or none"
    assert partly["waypoints"] == query["waypoints"]

    one = route_url(stops[:1])
    assert one.startswith("https://www.google.com/maps/dir/?api=1&destination=Maple+Falls+Zoo") and "waypoints" not in one
    assert route_url(stops[1:2]) is None and route_url([]) is None


def test_the_plan_and_the_household_page_link_to_the_whole_route(client, db, app):
    planner = app.state.planner
    client.post("/plan/generate", data={"date": SAT.isoformat()})
    assert "Open route in Google Maps" not in client.get("/plan").text, "not on options still on the table"
    client.post(f"/plan/{planner.options(SAT)[0]['id']}/decide")
    plan = planner.current(SAT)
    first = next(s for s in plan["stops"] if s["idea_id"])
    db.update_idea(first["idea_id"], place_id="place-first")
    page = client.get("/plan").text
    assert "Open route in Google Maps" in page
    link = unescape(page.split('class="btn ghost route" href="')[1].split('"')[0])
    assert link.startswith("https://www.google.com/maps/dir/?api=1&") and quote_plus(first["name"]) in link
    for stop in plan["stops"]:
        if stop["idea_id"]:
            client.post(f"/stop/{stop['id']}/confirm", data={"confirmed": "1"})
    client.post(f"/plan/{plan['id']}/discuss")
    as_household(client, db)
    home = client.get("/").text
    assert "Open route in Google Maps" in home and 'target="_blank" rel="noopener"' in home


def test_household_role_sees_only_the_discussed_plan_and_cannot_plan(client, db, app):
    planner = app.state.planner
    planner.generate(SAT)
    as_household(client, db)
    home = client.get("/").text
    assert "Plan coming by Thursday" in home and "Open planning" not in home
    assert client.get("/plan").status_code == 403
    assert client.get("/settings").status_code == 403
    assert client.get("/ideas").status_code == 403
    assert client.get("/learned").status_code == 403
    option = planner.options(SAT)[0]
    assert client.post(f"/plan/{option['id']}/decide").status_code == 403
    assert planner.current(SAT) is None
    assert client.post("/plan/chat", data={"date": SAT.isoformat(), "text": "hi"}).status_code == 403
    assert client.get("/surprise").status_code == 200 and client.get("/add").status_code == 200


def test_household_can_be_allowed_to_see_options(client, db, app):
    db.set_setting("household_sees_options", True)
    app.state.planner.generate(SAT)
    as_household(client, db)
    page = client.get("/plan").text
    assert "Approve this one" not in page and "Re-roll" not in page and "Leave home" in page


def test_quick_add_saves_an_idea_from_four_fields(client, db):
    as_household(client, db)
    page = client.post("/add", data={"name": "Paper Moon Toy Shop", "town": "Cedar Bend",
                                     "url": "https://example.com/toys", "role": "both"}).text
    assert "Saved Paper Moon Toy Shop" in page
    idea = next(i for i in db.ideas() if i["name"] == "Paper Moon Toy Shop")
    assert (idea["town"], idea["role"], idea["url"], idea["source"]) == ("Cedar Bend", "both", "https://example.com/toys", "manual")
    assert idea["cost"] is None and idea["drive_minutes"] == 33
    assert idea["created_by"] == next(u for u in db.users() if u["role"] == "household")["id"]


def test_reroll_turn_down_and_swap_from_the_page(client, db, app):
    planner = app.state.planner
    planner.generate(SAT)
    first, second = planner.options(SAT)
    assert "Here is a different one" in client.post(f"/plan/{first['id']}/reroll").text
    assert "feeds what the planner learns" in client.post(f"/plan/{second['id']}/turn-down",
                                                            data={"reason": "too_far"}).text
    event = next(e for e in db.events() if e["plan_id"] == second["id"])
    assert (event["outcome"], event["reason"]) == ("turned_down", "too_far")
    option = planner.options(SAT)[0]
    page = client.get(f"/plan/{option['id']}/swap/0").text
    assert "Use this" in page or "Nothing else fits" in page


def test_surprise_me_page_logs_accept_and_skip(client, db, clock):
    clock.set(2027, 3, 6, 10, 0)
    page = client.post("/surprise", data={"mode": "now"}).text
    assert "Let's go" in page or "Let&#39;s go" in page
    event = db.events()[-1]
    assert event["kind"] == "surprise"
    client.post(f"/surprise/{event['id']}/accepted")
    assert db.events()[-1]["outcome"] == "accepted"
    client.post("/surprise", data={"mode": "now", "skip_event": str(event["id"]), "exclude": ""})
    assert db.events()[-1]["kind"] == "surprise" and db.events()[-1]["id"] != event["id"]


def test_settings_change_a_house_rule_without_a_code_change(client, db, app):
    page = client.post("/settings/rules", data={"group": "Budget", "monthly_budget": "120", "count_gas": "0",
                                                "gas_per_drive_minute": "0.12", "children_pay": "1",
                                                "lunch_cost": "35", "cheap_threshold": "10",
                                                "pass_save_threshold": "10"}).text
    assert "Budget saved" in page
    assert app.state.planner.rules().monthly_budget == 120
    assert app.state.planner.counters(SAT).budget_left == 120
    bad = client.post("/settings/rules", data={"group": "Outing window", "home_by": "25:99"}).text
    assert "not a time" in bad
    assert app.state.planner.rules().home_by == "13:00"


def test_blackout_dates_are_added_in_settings_and_shape_the_month(client, db, app):
    client.post("/settings/blackout", data={"date": "2027-03-20", "reason": "Birthday party", "effect": "no_outing"})
    assert app.state.planner.counters(SAT).nap_stretch_limit == 1
    assert "Birthday party" in client.get("/plan?date=2027-03-20").text
    assert app.state.planner.generate(date(2027, 3, 20)).options == []


def test_learned_notes_page_edits_pins_deletes_and_undoes(client, db):
    client.post("/learned/add", data={"text": "The kids love trains"})
    note = db.notes()[0]
    assert note["status"] == "pinned" and note["edited_by"] == "Alex"
    client.post(f"/learned/{note['id']}/edit", data={"text": "The kids love trains and buses"})
    assert db.note(note["id"])["text"].endswith("buses")
    client.post(f"/learned/{note['id']}/delete")
    assert db.notes() == []
    change = next(c for c in db.note_changes() if c["action"] == "delete")
    client.post(f"/learned-undo/{change['id']}")
    assert len(db.notes()) == 1
    assert "Changelog" in client.get("/learned").text


def test_idea_edit_verify_and_inbox_approval(client, db, clock):
    idea = db.idea_by_key("state-history-museum")
    assert idea["verified_on"] is None
    client.post(f"/ideas/{idea['id']}/action", data={"do": "verify"})
    assert db.idea(idea["id"])["verified_on"] == "2027-03-03"
    client.post(f"/ideas/{idea['id']}", data={"name": idea["name"], "town": "Maple Falls", "role": "both",
                                              "setting": "indoor", "cost": "22", "minutes": "100",
                                              "hours": "Tue-Sat 09:00-17:00; Sun 13:00-17:00", "months": ["4", "5"]})
    saved = db.idea(idea["id"])
    assert saved["cost"] == 22 and saved["months"] == "4,5" and saved["hours"]["sun"] == ["13:00", "17:00"]
    assert "Hours:" in client.post(f"/ideas/{idea['id']}", data={"name": "x", "hours": "whenever"}).text
    inbox = db.add_idea(name="Found Online", town="Cedar Bend", role="kids", status="inbox", source="discovered")
    assert "Approve into the bank" in client.get(f"/ideas/{inbox}").text
    client.post(f"/ideas/{inbox}/action", data={"do": "approve"})
    assert db.idea(inbox)["status"] == "active"


def test_calendar_feed_needs_its_token(client, db):
    from saturday.ics import feed_token
    assert client.get("/calendar.ics").status_code == 403
    response = client.get(f"/calendar.ics?token={feed_token(db)}")
    assert response.status_code == 200 and response.text.startswith("BEGIN:VCALENDAR")


def test_local_sign_in_setup_login_and_logout(settings, db, clock):
    app = create_app(dataclasses.replace(settings, auth="local"), db=db, clock=clock)
    client = TestClient(app, follow_redirects=True)
    assert "Set up the planner" in client.get("/").text
    assert "at least 8" in client.post("/setup", data={"name": "Alex", "identity": "alex", "password": "short"}).text
    page = client.post("/setup", data={"name": "Alex", "identity": "alex", "password": "correct horse"}).text
    assert "You are the planner" in page
    client.post("/logout")
    assert "Sign in" in client.get("/plan").text
    assert "do not match" in client.post("/login", data={"identity": "alex", "password": "wrong"}).text
    client.post("/login", data={"identity": "alex", "password": "correct horse"})
    assert client.get("/plan").status_code == 200
    assert client.post("/setup", data={"name": "Eve", "identity": "eve", "password": "another pass"}).status_code == 403


def test_tailscale_sign_in_trusts_the_identity_header_and_refuses_strangers(settings, db, clock):
    app = create_app(dataclasses.replace(settings, auth="tailscale"), db=db, clock=clock)
    client = TestClient(app, follow_redirects=True)
    assert client.get("/").status_code == 403
    assert client.get("/", headers={"Tailscale-User-Login": "stranger@example.com"}).status_code == 403
    db.upsert_user("Alex", "planner", "alex@example.com")
    assert client.get("/plan", headers={"Tailscale-User-Login": "alex@example.com"}).status_code == 200
    db.upsert_user("Sam", "household", "sam@example.com")
    assert client.get("/plan", headers={"Tailscale-User-Login": "sam@example.com"}).status_code == 403
    assert client.get("/", headers={"Tailscale-User-Login": "SAM@example.com"}).status_code == 200


def test_pages_work_under_a_path_prefix(settings, db, clock):
    app = create_app(dataclasses.replace(settings, base_path="/saturday"), db=db, clock=clock)
    client = TestClient(app, follow_redirects=False, root_path="/saturday")
    page = client.get("/").text
    assert 'href="/saturday/static/app.css' in page and 'href="/saturday/plan"' in page
    response = client.post("/plan/generate", data={"date": SAT.isoformat()})
    assert response.status_code == 303 and response.headers["location"].startswith("/saturday/plan?date=")
    assert client.get("/manifest.webmanifest").json()["scope"] == "/saturday/"
