import sqlite3
from contextlib import nullcontext
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from commonplace import memory, portal, recall, refresh
from saturday import care, commonplace, family
from saturday.web import create_app


def test_only_selected_moments_cross_the_boundary(settings, db, clock, monkeypatch):
    owner = db.upsert_user("Owner", "planner", "owner@example.test")
    other = db.upsert_user("Other", "planner", "other@example.test")
    config = replace(settings, auth="tailscale", context_owner=str(owner), commonplace_socket="/local/api.sock",
                     commonplace_url="https://library.example.test")
    client = TestClient(create_app(config, db=db, clock=clock), headers={"Tailscale-User-Login": "owner@example.test"})
    calls = []
    monkeypatch.setattr(commonplace, "copy_moment", lambda s, u, e: calls.append(e["id"]) or True)
    client.post("/notebook/save", data=dict(topic=family.MOMENT_TOPIC, body="A new song"))
    [entry] = db.notebook(owner)
    item = entry["id"]
    url = f"/notebook/{item}/action"
    assert "Copy saved moment" in client.get(f"/notebook?edit={item}").text
    assert client.post(url, data={"action": "copy"}).status_code == 403
    client.headers["sec-fetch-site"] = "same-origin"
    client.headers["Tailscale-User-Login"] = "other@example.test"
    assert client.post(url, data={"action": "copy"}).status_code == 404
    client.post("/notebook/save", data=dict(topic=family.MOMENT_TOPIC, body="Someone else"))
    [theirs] = db.notebook(other)
    assert client.post(f"/notebook/{theirs['id']}/action", data={"action": "copy"}).status_code == 403
    assert not calls
    client.headers["Tailscale-User-Login"] = "owner@example.test"
    assert "Moment copied" in client.post(url, data={"action": "copy"}).text
    assert calls == [item] and db.entry(owner, item) == entry


def test_narrow_sockets_and_draft_types():
    inbox = TestClient(portal.inbox)
    assert inbox.get("/v1/home").status_code == 404
    assert inbox.get("/v1/brief").status_code == 404
    assert inbox.post("/v1/moments", json={"text": "unapproved"}).status_code == 422
    assert TestClient(portal.reader).post("/v1/moments").status_code == 404
    d = date(2027, 4, 5)
    draft = memory.Capture(day=d, kind="preference", body="An evening walk")
    assert draft.valid("listener", d) and not draft.valid("keeper", d)
    assert not draft.valid("listener", d + timedelta(days=2))
    assert draft.key() == memory.Capture(day=d, kind="preference", body="AN EVENING WALK").key()
    assert memory.Capture(day=d, kind="purchase", item=1).valid("keeper", d)
    assert not memory.Capture(day=d, kind="purchase", item=1, body="private").valid("keeper", d)


def test_private_voice_capture_scope(monkeypatch):
    c = sqlite3.connect(":memory:")
    c.executescript("""
    create table voice_memories(segment_id,start_char,chars,kind);
    create table segments(id,transcript_id,speaker_id,text);
    create table speakers(id,is_self,status,do_not_profile);
    create table devices(device_id,active);
    create table transcripts(id,chunk_id);
    create table chunks(id,device,seq);
    insert into voice_memories values(1,14,11,'moment');
    insert into segments values(1,2,3,'Save a memory Bright moon and other words');
    insert into speakers values(3,1,'enrolled',0);
    insert into devices values('test',1);
    insert into transcripts values(2,4);
    insert into chunks values(4,'test',1800000000000);
    """)
    monkeypatch.setenv("CP_DEVICE", "test")
    monkeypatch.setattr(refresh.time, "time", lambda: 1800000030)
    monkeypatch.setattr(refresh, "readonly", lambda _: nullcontext(c))
    start = datetime.fromtimestamp(1799999990, UTC)
    [row] = refresh.voice_memories(start.isoformat())
    assert row["body"] == "Bright moon"
    assert not refresh.voice_memories((start + timedelta(minutes=1)).isoformat())
    for sql in ("update devices set active=0", "update speakers set do_not_profile=1",
                "insert into segments values(9,2,NULL,'someone else')", "update chunks set device='other'",
                "update speakers set status='unknown'", "update chunks set seq=seq-86400000"):
        c.execute("savepoint test")
        c.execute(sql)
        assert not refresh.voice_memories(start.isoformat())
        c.execute("rollback to test")


def test_private_recall_ranks_approved_links_only(monkeypatch):
    data = dict(notes=[dict(id="a", title="Robin", topic="People", day="2026-01-02", body="A friend"),
                       dict(id="b", title="Lake", topic="Preferences", day="2026-01-03", body="An evening walk"),
                       dict(id="c", title="Unrelated", topic="Home", day="2026-03-01", body="not relevant")],
                captures=[dict(body="Robin draft")], rows=[], links=[dict(a="a", b="b")])
    results = recall.retrieve(data, "What does Robin like?")
    assert [r["label"] for r in results] == ["Robin", "Lake"]
    assert "draft" not in str(results)
    monkeypatch.setattr(recall, "generate", lambda q, records: dict(answer="A walk", sources=[2]))
    answer, refs = recall.ask(data, "Robin")
    assert answer == "A walk" and refs == [results[1]]
    monkeypatch.setattr(recall, "generate", lambda q, records: dict(answer="Unsupported", sources=[9]))
    assert "Unsupported" not in recall.ask(data, "Robin")[0]
    assert recall.ask(data, "unfindable")[1] == []


@pytest.mark.parametrize("host", ["https://example.test", "https://gpu.ts.net/?x", "http://gpu.ts.net"])
def test_no_public_fallback(monkeypatch, host):
    monkeypatch.setenv("CP_GPU", host)
    with pytest.raises(ValueError):
        recall.generate("question", [])


def test_flags_adapt_existing_plans_and_pause():
    now = datetime(2027, 3, 4, 14)
    def choose(**flags):
        return care.focus(now, [], [], [], None, flags, ("Fallback", "Example"))

    assert "free walk" in choose(free=True)["detail"]
    assert "short outing" in choose(light=True)["detail"]
    assert not choose(paused=True, free=True)
    assert "free walk" not in choose()["detail"]


@pytest.mark.parametrize("source,code", [("buoy", "free"), ("selfkept", "light")])
def test_personal_flags_distinguish_missing_data_from_no_signal(monkeypatch, source, code):
    day = date(2027, 3, 4)
    for result in ("waiting", "no", "yes", "unknown"):
        def query(args, sql, response=result):
            assert "READ ONLY" in sql and "ROLLBACK" in sql
            return response

        monkeypatch.setattr(refresh, "run", query)
        if result == "unknown":
            with pytest.raises(ValueError):
                refresh.personal(source, day, "example@example.test")
        else:
            rows, _, ready = refresh.personal(source, day, "example@example.test")
            assert ready == (result != "waiting")
            assert rows == ([(str(day), code)] if result == "yes" else [])


def test_budget_guidance_only_for_the_owner(settings, db, clock, monkeypatch):
    owner = db.upsert_user("Owner", "planner", "owner@example.test")
    db.upsert_user("Other", "planner", "guest@example.test")
    config = replace(settings, auth="tailscale", context_owner=str(owner), commonplace_socket="/local/api.sock")
    monkeypatch.setattr(commonplace, "summary", lambda s, u: {"free": True} if commonplace.enabled(s, u) else None)
    client = TestClient(create_app(config, db=db, clock=clock), headers={"Tailscale-User-Login": "owner@example.test"})
    assert "Explore free outings" in client.get("/time").text
    assert "Browse free places" in client.get("/today").text
    client.headers["Tailscale-User-Login"] = "guest@example.test"
    assert "Explore free outings" not in client.get("/time").text
    assert "Browse free places" not in client.get("/today").text
