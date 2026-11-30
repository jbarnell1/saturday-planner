"""Drive times from Google Maps: asked when the world is built, used, and never stored."""

from __future__ import annotations

import dataclasses
import io
import json
import urllib.error
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from saturday.plans import Planner
from saturday.routes import MASK, URL, Routes
from saturday.rules import Rules
from saturday.web import create_app

TIMES = {"place-0": 52.4, "place-1": 71, "place-2": 18}


class FakeGoogle:
    """Stands in for computeRoutes: minutes by place ID, None where no road goes. A place in
    `unknown` is refused as an invalid ID; `refuse` refuses every request with that status;
    `limit` answers that many requests and then says the day's quota is used."""

    def __init__(self, minutes: dict[str, float | None], refuse: int = 0, unknown: tuple[str, ...] = (),
                 limit: int | None = None):
        self.minutes, self.refuse, self.unknown, self.limit = dict(minutes), refuse, set(unknown), limit
        self.asked: list[str] = []
        self.bodies: list[dict] = []
        self.headers: dict = {}
        self.url = ""

    def _error(self, url: str, code: int, message: str):
        text = json.dumps({"error": {"code": code, "message": message}})
        return urllib.error.HTTPError(url, code, "refused", {}, io.BytesIO(text.encode()))

    def __call__(self, method: str, url: str, headers: dict, body: dict | None):
        place = body["destination"]["placeId"]
        self.asked.append(place)
        self.bodies.append(body)
        self.headers, self.url = headers, url
        if self.refuse:
            raise self._error(url, self.refuse, "Permission denied on the service.")
        if self.limit is not None and len(self.asked) > self.limit:
            raise self._error(url, 429, "Quota exceeded.")
        if place in self.unknown:
            raise self._error(url, 400, f'Place ID "{place}" is invalid.')
        minutes = self.minutes.get(place)
        return {} if minutes is None else {"routes": [{"duration": f"{int(minutes * 60)}s"}]}


@pytest.fixture
def linked(db):
    """Three ideas out of town and one in town, each matched to a Google place."""
    rules = Rules(db.settings())
    ideas = db.ideas(["active"])
    away = [i for i in ideas if i["region"] not in rules.in_town_regions and i["drive"] is None][:3]
    near = next(i for i in ideas if i["region"] in rules.in_town_regions)
    for n, idea in enumerate([*away, near]):
        db.update_idea(idea["id"], place_id=f"place-{n}")
    assert len(away) == 3
    return {"away": away, "near": near}


def make(db, settings, clock, google, key="test-maps-key"):
    with_key = dataclasses.replace(settings, maps_key=key)
    return Planner(db, with_key, clock=clock, routes=Routes(db, with_key, fetch=google, now=clock))


def test_matched_places_out_of_town_plan_on_googles_drive(db, settings, clock, linked):
    google = FakeGoogle(TIMES)
    planner = make(db, settings, clock, google)
    world = planner.world(warm=False)
    a, b, c = linked["away"]
    assert [world.ideas[i["id"]].drive for i in (a, b, c)] == [52, 71, 18]
    assert world.ideas[linked["near"]["id"]].drive == linked["near"]["drive_minutes"], "in town keeps the town's time"

    assert sorted(google.asked) == ["place-0", "place-1", "place-2"], "one request for each place, and no other"
    assert google.url == URL
    assert google.headers["X-Goog-Api-Key"] == "test-maps-key" and google.headers["X-Goog-FieldMask"] == MASK
    body = next(b for b in google.bodies if b["destination"] == {"placeId": "place-0"})
    assert body == {"origin": {"location": {"latLng": {"latitude": 41.6, "longitude": -93.6}}},
                    "destination": {"placeId": "place-0"}, "travelMode": "DRIVE",
                    "routingPreference": "TRAFFIC_UNAWARE"}, "the home town's location and a place ID, nothing else"


def test_googles_answer_is_never_written_to_the_database(db, settings, clock, linked):
    def kept():
        return {"ideas": db.all("SELECT id, drive, places FROM ideas"), "towns": db.all("SELECT * FROM towns"),
                "settings": db.settings()}
    before = kept()
    planner = make(db, settings, clock, FakeGoogle(TIMES))
    planner.world(warm=False)
    assert kept() == before
    usage = db.all("SELECT * FROM api_usage WHERE job = 'routes'")
    assert len(usage) == 1 and usage[0]["searches"] == 3 and planner.routes.asked_this_month() == 3, \
        "how many were asked is counted, and that is all"


def test_a_drive_time_typed_on_the_idea_wins(db, settings, clock, linked):
    typed = linked["away"][0]
    db.update_idea(typed["id"], drive=40)
    google = FakeGoogle(TIMES)
    world = make(db, settings, clock, google).world(warm=False)
    assert world.ideas[typed["id"]].drive == 40 and "place-0" not in google.asked


def test_the_answer_is_held_in_memory_for_a_while_and_then_asked_again(db, settings, clock, linked):
    google = FakeGoogle(TIMES)
    planner = make(db, settings, clock, google)
    planner.world(warm=False)
    clock.now += timedelta(hours=5)
    planner.world(warm=False)
    assert len(google.asked) == 3
    clock.now += timedelta(hours=2)
    google.minutes["place-0"] = 55
    assert planner.world(warm=False).ideas[linked["away"][0]["id"]].drive == 55
    assert len(google.asked) == 6
    db.update_idea(linked["near"]["id"], place_id=None)
    planner.world(warm=False)
    assert len(google.asked) == 6, "a change that does not alter what is asked does not ask again"
    db.update_idea(linked["away"][2]["id"], place_id="place-9")
    planner.world(warm=False)
    assert len(google.asked) == 9, "a newly matched place does"


def test_a_place_with_no_road_keeps_the_towns_time(db, settings, clock, linked):
    world = make(db, settings, clock, FakeGoogle({**TIMES, "place-1": None})).world(warm=False)
    a, b, _ = linked["away"]
    assert world.ideas[a["id"]].drive == 52 and world.ideas[b["id"]].drive == b["drive_minutes"]


def test_a_place_id_google_no_longer_knows_is_left_out_and_the_rest_still_work(db, settings, clock, linked):
    planner = make(db, settings, clock, FakeGoogle(TIMES, unknown=("place-1",)))
    world = planner.world(warm=False)
    a, b, c = linked["away"]
    assert [world.ideas[i["id"]].drive for i in (a, b, c)] == [52, b["drive_minutes"], 18]
    assert planner.routes.problem == "" and planner.routes.working()


def test_when_google_refuses_planning_falls_back_and_says_why(db, settings, clock, linked):
    google = FakeGoogle({}, refuse=403)
    planner = make(db, settings, clock, google)
    world = planner.world(warm=False)
    assert all(world.ideas[i["id"]].drive == i["drive_minutes"] for i in linked["away"])
    assert "Enable the Routes API" in planner.routes.problem and not planner.routes.working()
    planner.world(warm=False)
    assert len(google.asked) == 3, "it is left alone for an hour"
    assert planner.routes.asked_this_month() == 0, "a refused request is not counted"
    clock.now += timedelta(minutes=61)
    google.refuse, google.minutes = 0, dict(TIMES)
    assert planner.world(warm=False).ideas[linked["away"][0]["id"]].drive == 52
    assert planner.routes.problem == "" and planner.routes.working()


def test_when_the_days_quota_runs_out_partway_the_answers_so_far_are_used(db, settings, clock, linked):
    google = FakeGoogle(TIMES, limit=2)
    planner = make(db, settings, clock, google)
    world = planner.world(warm=False)
    drives = [world.ideas[i["id"]].drive for i in linked["away"]]
    towns = [i["drive_minutes"] for i in linked["away"]]
    assert sum(1 for d, t in zip(drives, towns, strict=True) if d != t) == 2, "two answers used, one town time"
    assert planner.routes.problem.startswith("1 of 3 places could not be asked about. Google's limit for today")
    assert planner.routes.working() and planner.routes.asked_this_month() == 2
    planner.world(warm=False)
    assert len(google.asked) == 3, "and it does not keep asking"


def test_it_is_off_without_a_key_a_home_or_the_setting_and_at_the_cap(db, settings, clock, linked):
    google = FakeGoogle(TIMES)
    assert make(db, settings, clock, google, key="").routes.available() == (False, "no Google Maps key is set")
    planner = make(db, settings, clock, google)
    db.set_setting("google_drive_times", False)
    assert planner.routes.available()[1] == "drive times from Google Maps are switched off"
    db.set_setting("google_drive_times", True)
    lat = db.settings()["home_lat"]
    db.set_setting("home_lat", None)
    assert planner.routes.available()[1] == "the home town is not set"
    db.set_setting("home_lat", lat)
    db.set_setting("routes_monthly_cap", 0)
    assert "lookups are used" in planner.routes.available()[1]
    assert planner.routes.drives() == {} and google.asked == []
    db.set_setting("routes_monthly_cap", 2)
    assert len(planner.routes.drives()) == 2 and len(google.asked) == 2, "never more than the month has left"


def test_a_margin_and_the_floor_apply_to_googles_times_too(db, settings, clock, linked):
    db.set_setting("drive_padding_percent", 10)
    world = make(db, settings, clock, FakeGoogle({"place-0": 50, "place-1": 71, "place-2": 4})).world(warm=False)
    a, _, c = linked["away"]
    assert world.ideas[a["id"]].drive == 55 and world.ideas[c["id"]].drive == 10


def test_the_pages_say_where_the_drive_times_come_from(db, settings, clock, linked):
    with_key = dataclasses.replace(settings, maps_key="test-maps-key")
    app = create_app(with_key, db=db, clock=clock)
    google = FakeGoogle(TIMES)
    app.state.planner.routes._fetch = google
    client = TestClient(app, follow_redirects=True)
    client.post("/plan/generate", data={"date": app.state.planner.this_saturday().isoformat()})
    assert "Drive times to matched places out of town: Google Maps." in client.get("/plan").text
    assert "asked from Google Maps when plans are worked on, and never saved" in client.get("/settings").text
    google.refuse = 403
    clock.now += timedelta(hours=7)
    assert "Drive times to matched places out of town" not in client.get("/plan").text
    page = client.get("/settings").text
    assert "Drive times from Google Maps: Google Maps refused the request. Enable the Routes API" in page
