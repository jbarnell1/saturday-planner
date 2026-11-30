"""First-run setup: home base, drive times, the questionnaire. Lookup services are stand-ins."""

from __future__ import annotations

import dataclasses
import io
import json
import urllib.error
import urllib.parse
from datetime import date

import pytest
from conftest import response, text, tool_use
from fastapi.testclient import TestClient

from saturday import engine, setup
from saturday.claude import Claude
from saturday.db import DB
from saturday.geo import Geo, GeoError, padded
from saturday.rules import Rules
from saturday.web import create_app

PLACES = {
    "maple falls": ("Maple Falls", 41.600, -93.600),
    "cedar bend": ("Cedar Bend", 41.900, -93.200),
    "port ashby": ("Port Ashby", 41.200, -92.500),
}
SECONDS = {(41.9, -93.2): 28 * 60 + 10, (41.2, -92.5): 61 * 60, (41.6, -93.6): 0}


class FakeMaps:
    """Stands in for Nominatim and Valhalla: answers by URL, and records what was asked."""

    def __init__(self):
        self.urls: list[str] = []
        self.headers: list[dict] = []

    def __call__(self, url: str, headers: dict):
        self.urls.append(url)
        self.headers.append(headers)
        if "/search?" in url:
            query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["q"][0].lower()
            hit = next((v for k, v in PLACES.items() if k in query), None)
            if not hit:
                return []
            return [{"name": hit[0], "display_name": f"{hit[0]}, Story County, Iowa, United States",
                     "lat": str(hit[1]), "lon": str(hit[2]), "addresstype": "city"}]
        ask = json.loads(urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["json"][0])
        to = ask["locations"][1]
        seconds = SECONDS.get((round(to["lat"], 3), round(to["lon"], 3)))
        if seconds is None:
            return {"error_code": 442, "error": "No path could be found for input", "status_code": 400}
        return {"trip": {"summary": {"time": float(seconds), "length": 20.0}}}


@pytest.fixture
def maps():
    return FakeMaps()


@pytest.fixture
def empty():
    return DB(":memory:")


@pytest.fixture
def geo(settings, maps):
    return Geo(settings, fetch=maps)


def test_finding_a_town_sends_only_its_name_and_rounds_the_location(geo, maps):
    found = geo.find("Maple Falls, Iowa")
    assert found == [{"name": "Maple Falls", "label": "Maple Falls, Story County, Iowa, United States",
                      "lat": 41.6, "lon": -93.6, "kind": "city"}]
    assert maps.urls[0].startswith("https://nominatim.openstreetmap.org/search?q=Maple+Falls%2C+Iowa&format=jsonv2")
    assert maps.headers[0]["User-Agent"].startswith("saturday-planner/")


def test_drive_minutes_come_back_in_order_with_none_where_no_road_goes(geo, maps):
    minutes = geo.drive_minutes((41.6, -93.6), [(41.9, -93.2), (10.0, 10.0), (41.2, -92.5)])
    assert minutes == [28, None, 61]
    assert len(maps.urls) == 3, "one route per town"
    assert maps.urls[0].startswith("https://valhalla1.openstreetmap.de/route?json=")
    ask = json.loads(urllib.parse.parse_qs(urllib.parse.urlparse(maps.urls[0]).query)["json"][0])
    assert ask == {"locations": [{"lat": 41.6, "lon": -93.6}, {"lat": 41.9, "lon": -93.2}],
                   "costing": "auto", "units": "miles", "directions_type": "none"}
    assert maps.headers[0]["X-Client-Id"] == "saturday-planner"


def test_the_home_town_itself_is_no_drive_and_is_not_asked_about(geo, maps):
    assert geo.drive_minutes((41.6, -93.6), [(41.6, -93.6)]) == [0]
    assert maps.urls == []


def test_a_place_too_far_to_route_is_none_and_a_real_refusal_is_an_error(settings):
    def refuse(code):
        def fetch(url, headers):
            body = io.BytesIO(json.dumps({"error_code": code, "status_code": 400}).encode())
            raise urllib.error.HTTPError(url, 400, "Bad Request", {}, body)
        return fetch
    assert Geo(settings, fetch=refuse(154)).drive_minutes((41.6, -93.6), [(21.3, -157.9)]) == [None]
    with pytest.raises(GeoError, match="answered 400"):
        Geo(settings, fetch=refuse(100)).drive_minutes((41.6, -93.6), [(41.9, -93.2)])


def test_a_margin_can_be_added_and_no_drive_is_shorter_than_the_floor():
    assert padded(60, 15, 10) == 69 and padded(0, 15, 10) == 10 and padded(None, 15, 10) is None
    assert padded(60, 0, 10) == 60, "no margin unless the household sets one"


def test_lookups_can_be_switched_off(settings, maps):
    off = Geo(dataclasses.replace(settings, nominatim_url="", valhalla_url=""), fetch=maps)
    with pytest.raises(GeoError, match="switched off"):
        off.find("Maple Falls")
    with pytest.raises(GeoError, match="switched off"):
        off.drive_minutes((1, 1), [(2, 2)])
    assert maps.urls == []


def test_setting_home_on_an_empty_install_makes_it_the_in_town_base(empty, geo):
    found = setup.set_home(empty, geo, "Maple Falls, Iowa")
    rules = Rules(empty.settings())
    assert (rules.home_town, rules.home_lat, rules.home_lon) == ("Maple Falls", 41.6, -93.6)
    assert rules.in_town_regions == ["Maple Falls"]
    home = empty.town("Maple Falls")
    assert home["drive"] == 10 and home["drive_source"] == "computed", "never less than the floor"
    assert found["updated"] == 1


def test_adding_a_town_finds_it_and_works_out_the_drive(empty, geo):
    setup.set_home(empty, geo, "Maple Falls")
    town = setup.add_town(empty, geo, "Cedar Bend, Iowa")
    assert town["drive"] == 28, "the plain drive, with no margin by default"
    port = setup.add_town(empty, geo, "Port Ashby", region="Port Ashby metro", in_town=False)
    assert port["region"] == "Port Ashby metro" and empty.town("Port Ashby")["drive"] == 61
    empty.set_setting("drive_padding_percent", 15)
    setup.recompute_drives(empty, geo, Rules(empty.settings()))
    assert empty.town("Cedar Bend")["drive"] == 33, "a margin the household set is added"
    with pytest.raises(setup.SetupError, match="Nothing was found"):
        setup.add_town(empty, geo, "Nowhere At All")


def test_a_drive_time_a_person_typed_is_never_recomputed(db, geo, settings, clock):
    setup.set_home(db, geo, "Maple Falls")
    db.upsert_town("Cedar Bend", lat=41.9, lon=-93.2)
    client = TestClient(create_app(settings, db=db, clock=clock), follow_redirects=True)
    client.post("/settings/town", data={"name": "Cedar Bend", "region": "Cedar Bend", "drive": "45"})
    assert db.town("Cedar Bend")["drive_source"] == "person"
    result = setup.recompute_drives(db, geo, Rules(db.settings()))
    assert db.town("Cedar Bend")["drive"] == 45
    assert "Larkspur" in result["missing"], "towns with no location are named, not guessed"


def test_drive_times_from_a_seed_file_are_kept_unless_replacing_is_asked_for(db, geo, planner):
    typed, at_home = db.town("Cedar Bend")["drive"], db.town("Maple Falls")["drive"]
    db.upsert_town("Cedar Bend", lat=41.9, lon=-93.2)
    found = setup.set_home(db, geo, "Maple Falls")
    assert db.town("Cedar Bend")["drive"] == typed != 28 and found["kept"] >= 1
    assert db.town("Maple Falls")["drive"] == at_home != 10, "the seed's own time for the home town stays too"
    library = next(i for i in planner.world().ideas.values() if i.name == "Cedar Bend Public Library")
    assert library.drive == typed

    result = setup.recompute_drives(db, geo, Rules(db.settings()), replace=True)
    assert db.town("Cedar Bend")["drive"] == 28 and db.town("Cedar Bend")["drive_source"] == "computed"
    assert result["kept"] == 0
    library = next(i for i in planner.world().ideas.values() if i.name == "Cedar Bend Public Library")
    assert library.drive == 28, "ideas plan on the worked-out drive"


def test_the_setup_page_offers_to_replace_typed_drive_times_and_keeps_them_otherwise(db, settings, clock, maps):
    app = create_app(settings, db=db, clock=clock)
    app.state.geo._fetch = maps
    client = TestClient(app, follow_redirects=True)
    typed = db.town("Cedar Bend")["drive"]
    assert 'name="replace"' not in client.get("/start").text, "nothing to offer while no typed town has a location"
    db.upsert_town("Cedar Bend", lat=41.9, lon=-93.2)
    assert "Replace the drive times already typed in (1) with worked-out ones" in client.get("/start").text
    page = client.post("/start/home", data={"q": "Maple Falls, Iowa"}).text
    assert "Kept the 2 drive times already typed in." in page, "the town's and the home town's own"
    assert db.town("Cedar Bend")["drive"] == typed
    page = client.post("/start/drives", data={"replace": "1"}).text
    assert "Drive times worked out for 2 towns." in page and db.town("Cedar Bend")["drive"] == 28


def test_the_family_form_keeps_first_names_roles_and_birth_months_only(empty):
    count = setup.set_family(empty, [{"name": " Alex ", "role": "adult", "born": ""},
                                     {"name": "Riley", "role": "child", "born": "2021-09"},
                                     {"name": "", "role": "child", "born": "2023-01"}])
    assert count == 2
    assert Rules(empty.settings()).family == [{"name": "Alex", "role": "adult"},
                                              {"name": "Riley", "role": "child", "born": "2021-09-01"}]
    with pytest.raises(setup.SetupError, match="at least one"):
        setup.set_family(empty, [])


def test_equipment_presets_carry_their_season_and_weather_limits(empty):
    assert setup.add_equipment(empty, preset="bikes") == "Bikes"
    bikes = empty.equipment()[0]
    assert bikes["months"] == "3,4,5,6,7,8,9,10,11" and bikes["min_feels_like"] == 50 and bikes["travels"] == 0
    assert setup.add_equipment(empty, name="Scooters") == "Scooters"
    with pytest.raises(setup.SetupError, match="already listed"):
        setup.add_equipment(empty, preset="bikes")


def test_the_checklist_knows_what_is_needed_and_what_is_optional(empty, settings, geo):
    steps = {s["key"]: s for s in setup.progress(empty, settings, Rules(empty.settings()))}
    assert [k for k, s in steps.items() if s["needed"]] == ["family", "home", "ideas"]
    assert not any(s["done"] for s in steps.values())
    setup.set_family(empty, [{"name": "Alex", "role": "adult"}])
    setup.set_home(empty, geo, "Maple Falls")
    setup.mark(empty, "passes")
    for n in range(5):
        empty.add_idea(name=f"Place {n}", town="Maple Falls", role="kids", cost=0)
    after = setup.progress(empty, settings, Rules(empty.settings()))
    assert setup.is_complete(after)
    assert {s["key"] for s in after if s["done"]} >= {"family", "home", "ideas", "passes"}


def test_a_new_household_can_go_from_nothing_to_a_plan(settings, clock, maps, empty):
    app = create_app(settings, db=empty, clock=clock)
    app.state.geo._fetch = maps
    empty.upsert_user("Alex", "planner", "alex")
    client = TestClient(app, follow_redirects=True)
    assert "Finish setting up" in client.get("/").text
    page = client.get("/start").text
    assert "A few questions, once" in page and "0 of 9 done" in page

    page = client.post("/start/family", data={"name": ["Alex", "Sam", "Riley"], "role": ["adult", "adult", "child"],
                                              "born": ["", "", "2021-09"]}).text
    assert "Saved 3 people." in page
    assert "Home is Maple Falls" in client.post("/start/home", data={"q": "Maple Falls, Iowa"}).text
    assert "28 minutes from home" in client.post("/start/town", data={"name": "Cedar Bend, Iowa"}).text
    assert "Nothing was found" in client.post("/start/town", data={"name": "Atlantis"}).text
    client.post("/start/rhythm", data={"monthly_budget": "120", "home_by": "12:30"})
    assert Rules(empty.settings()).monthly_budget == 120
    assert "not a time" in client.post("/start/rhythm", data={"home_by": "25:00"}).text
    assert "Added Bikes" in client.post("/start/equipment", data={"preset": "bikes"}).text
    client.post("/settings/pass", data={"name": "Zoo membership", "next": "start", "held": "1"})
    client.post("/start/skip/people")
    assert client.post("/start/skip/family").status_code == 404, "a needed step cannot be skipped"

    for name, role, town in [("Maple Falls Zoo", "kids", "Maple Falls"), ("Library", "kids", "Maple Falls"),
                             ("Tin Cup Coffee", "adults", "Maple Falls"), ("Nature Center", "kids", "Cedar Bend"),
                             ("Front Street shops", "adults", "Cedar Bend")]:
        empty.add_idea(name=name, role=role, town=town, cost=0, hours={"default": ["08:00", "18:00"]})
    page = client.get("/start").text
    assert "You are set up" in page and "Finish setting up" not in client.get("/").text

    saturday = date(2027, 3, 6)
    options = engine.propose(app.state.planner.world(), saturday).options
    assert options and options[0].leave >= 8 * 60 and options[0].home <= 12 * 60 + 30
    assert any(s.town == "Cedar Bend" for o in engine.ranked(app.state.planner.world(), saturday, "saturday", "nap_safe")
               for s in o.stops), "the town added in setup is plannable at its worked-out drive"


def test_setup_is_for_the_planner_only(settings, clock, db):
    client = TestClient(create_app(settings, db=db, clock=clock), follow_redirects=True)
    sam = next(u for u in db.users() if u["role"] == "household")
    client.cookies.set("sat_dev_user", str(sam["id"]))
    assert client.get("/start").status_code == 403
    assert client.post("/start/home", data={"q": "Maple Falls"}).status_code == 403
    assert "Finish setting up" not in client.get("/").text


def test_filling_the_idea_bank_searches_by_kind_and_files_to_the_inbox(planner, db, settings, fake):
    client = fake([
        response(tool_use("save_idea", {"name": "Riverbend Children's Museum", "town": "Cedar Bend", "role": "kids",
                                        "category": "museum", "url": "https://example.org/rcm",
                                        "notes": "Hands-on rooms for under sixes."})),
        response(text("Filed 1 place.")),
    ])
    out = Claude(planner, settings, client=client).discover(seed=True)
    assert out["used"] and out["found"] == 1
    prompt = client.requests[0]["messages"][0]["content"]
    assert "starting a list of places" in prompt and "children's museums" in prompt
    assert [t["name"] for t in client.requests[0]["tools"]] == ["save_idea", "web_search"]
    assert client.requests[0]["tools"][1]["max_uses"] == 10
    filed = db.ideas(["inbox"])
    assert [i["name"] for i in filed] == ["Riverbend Children's Museum"] and filed[0]["status"] == "inbox"


def test_a_zip_is_found_as_its_town(settings):
    def fetch(url, headers):
        return [{"name": "50999", "display_name": "50999, Maple Falls, Story County, Iowa, United States",
                 "lat": "41.6", "lon": "-93.6", "addresstype": "postcode"}]
    assert Geo(settings, fetch=fetch).find("50999")[0]["name"] == "Maple Falls"
