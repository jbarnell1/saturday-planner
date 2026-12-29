"""Place reminders sync with one owner's phone. No location ever reaches the server."""

import dataclasses

import pytest
from fastapi.testclient import TestClient

from saturday.web import create_app

URL = "/api/companion/sync"
APP = {"X-Saturday-Companion": "1"}
A, B = "a" * 32, "b" * 32
ROW = dict(key=A, place="Corner market", text="Lemons and pasta")


@pytest.fixture
def client(settings, db, clock):
    return TestClient(create_app(settings, db=db, clock=clock))


def sync(client, **body):
    return client.post(URL, json=body, headers=APP)


def test_round_trip_is_repeatable_and_finished_stays_finished(client):
    assert sync(client, add=[ROW]).json() == {"reminders": [ROW]}
    assert sync(client, add=[ROW]).json() == {"reminders": [ROW]}   # a lost reply is retried
    assert sync(client, done=[A]).json() == {"reminders": []}
    assert sync(client, add=[ROW]).json() == {"reminders": []}      # a late retry cannot reopen it


def test_added_and_finished_offline_in_one_go(client):
    assert sync(client, add=[ROW], done=[A]).json() == {"reminders": []}


def test_web_page_and_phone_share_the_list(client):
    client.post("/today/places/add", data=dict(place=" Corner  market ", text="Oat milk"))
    [row] = sync(client).json()["reminders"]
    assert (row["place"], row["text"]) == ("Corner market", "Oat milk")
    html = client.get("/today/places")
    assert "Oat milk" in html.text and html.headers["cache-control"] == "private, no-store"
    client.post(f"/today/places/{row['key']}/done")
    assert sync(client).json() == {"reminders": []}


@pytest.mark.parametrize("bad", [
    dict(ROW, lat=1.0), dict(ROW, key="short"), dict(ROW, text=""), dict(ROW, text="x" * 201),
    dict(ROW, place="a\x00b"),
])
def test_rejects_coordinates_and_malformed_rows(client, db, user, bad):
    assert sync(client, add=[bad]).status_code in (400, 422)
    assert db.place_reminders(user["id"]) == []


def test_a_web_page_cannot_post_without_the_app_header(client):
    assert client.post(URL, json={"add": [ROW]}).status_code == 403


def test_limit_is_all_or_nothing(client, db, user):
    rows = [dict(ROW, key=f"{i:032x}") for i in range(200)]
    assert len(sync(client, add=rows).json()["reminders"]) == 200
    assert sync(client, add=[ROW], done=[]).status_code == 409
    assert len(sync(client, add=[ROW], done=[rows[0]["key"]]).json()["reminders"]) == 200


def test_owner_scoped_and_planner_only(settings, db, clock, user):
    db.update("users", user["id"], identity="alex@example.org")
    db.upsert_user("Second", "planner", "second@example.org")
    db.upsert_user("House", "household", "house@example.org")
    app = TestClient(create_app(dataclasses.replace(settings, auth="tailscale"), db=db, clock=clock))

    def as_(who, body):
        return app.post(URL, json=body, headers={**APP, **({"Tailscale-User-Login": who} if who else {})})

    assert as_("alex@example.org", {"add": [ROW]}).status_code == 200
    assert as_("second@example.org", {"done": [A]}).json() == {"reminders": []}
    assert as_("alex@example.org", {}).json() == {"reminders": [ROW]}
    assert as_("house@example.org", {}).status_code == 403
    assert as_("", {}).status_code == 403
