"""Place reminders sync with one owner's phone. No location ever reaches the server."""

import dataclasses

import pytest
from fastapi.testclient import TestClient

from saturday.companion import HeardBatch, hear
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


def spoken(n, text="Get lemons", place="the store", review=False):
    return dict(key=f"{n:032x}", place=place, text=text, review=review)


def listen(db, clock, owner, *rows):
    return hear(db, clock(), HeardBatch(owner=owner, rows=list(rows)))


def test_spoken_reminder_syncs_once_and_repeats_are_dropped(client, db, clock, user):
    assert listen(db, clock, user["id"], spoken(1)) == 1
    assert listen(db, clock, user["id"], spoken(1), spoken(2, "get LEMONS", "The store")) == 0
    [row] = sync(client).json()["reminders"]
    sync(client, done=[row["key"]])
    assert listen(db, clock, user["id"], spoken(1), spoken(3)) == 0      # just finished: not again
    assert sync(client).json() == {"reminders": []}


def test_unsure_ones_never_reach_the_phone_until_kept(client, db, clock, user):
    listen(db, clock, user["id"], spoken(1, review=True), spoken(2, "Buy soil", review=True))
    assert sync(client).json() == {"reminders": []}
    assert "Check these" in client.get("/today/places").text
    client.post(f"/today/places/{1:032x}/keep")
    client.post(f"/today/places/{2:032x}/done")
    assert [r["text"] for r in sync(client).json()["reminders"]] == ["Get lemons"]
    assert client.post(f"/today/places/{2:032x}/keep").status_code == 404
    assert "Check these" not in client.get("/today/places").text


def test_a_flood_waits_for_a_check_and_old_checks_leave(client, db, clock, user):
    listen(db, clock, user["id"], *[spoken(i, f"Item {i}") for i in range(1, 9)])
    assert len(sync(client).json()["reminders"]) == 5
    assert client.get("/today/places").text.count("/keep") == 3
    clock.set(2027, 3, 20, 6, 0)
    assert "/keep" not in client.get("/today/places").text


def test_heard_only_for_a_planner(db, clock):
    assert listen(db, clock, 999, spoken(1)) == 0


def test_an_older_table_gains_the_new_columns(tmp_path):
    import sqlite3

    from saturday.db import DB
    path = tmp_path / "old.db"
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE place_reminders (owner INTEGER, key TEXT, place TEXT, text TEXT, created_at TEXT, "
              "done_at TEXT, PRIMARY KEY(owner,key))")
    c.execute("INSERT INTO place_reminders VALUES (1,'k','Library','Books','2027-01-01T00:00:00Z',NULL)")
    c.commit()
    c.close()
    assert DB(path).place_reminders(1)[0]["review"] == 0


def test_refresh_reads_only_the_owners_two_phrases(monkeypatch):
    import sqlite3
    from contextlib import nullcontext

    from commonplace import refresh
    said = "Family chatter. Remind me to get lemons next time I'm at the store"
    c = sqlite3.connect(":memory:")
    c.executescript("""
    create table voice_places(segment_id,start_char,chars,place_start,place_chars,review);
    create table segments(id,speaker_id,transcript_id,text);
    create table speakers(id,is_self,status,do_not_profile);
    create table transcripts(id,chunk_id);
    create table chunks(id,device,seq);
    create table devices(device_id,active);
    insert into devices values('p',1);
    insert into chunks values(4,'p',1800000000000);
    insert into transcripts values(3,4);
    insert into speakers values(2,1,'enrolled',0);""")
    c.execute("insert into segments values(1,2,3,?)", [said])
    c.execute("insert into voice_places values(1,?,10,?,9,0)", [said.index("get"), said.index("the store")])
    monkeypatch.setenv("CP_DEVICE", "p")
    monkeypatch.setattr(refresh, "readonly", lambda _: nullcontext(c))
    monkeypatch.setattr(refresh.time, "time", lambda: 1800000060)
    [row] = refresh.heard_places("2027-01-01T00:00:00+00:00")
    assert (row["text"], row["place"], row["review"]) == ("Get lemons", "the store", False)
    HeardBatch(owner=1, rows=[row])
    for sql in ("update devices set active=0", "update speakers set do_not_profile=1", "update speakers set is_self=0",
                "update chunks set device='other'", "update chunks set seq=1700000000000"):
        c.execute("savepoint t")
        c.execute(sql)
        assert refresh.heard_places("2027-01-01T00:00:00+00:00") == []
        c.execute("rollback to t")
