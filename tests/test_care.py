import sqlite3
from contextlib import nullcontext
from dataclasses import replace
from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from commonplace import refresh
from commonplace.knowledge import brief
from saturday import care, daily
from saturday.notify import Notifier
from saturday.web import create_app


def test_owner_and_quiet(settings, db, clock):
    owner = db.upsert_user("Reader", "planner", "reader@example.test")
    db.upsert_user("Other", "planner", "other@example.test")
    cfg = replace(settings, auth="tailscale", context_owner=str(owner), care_enabled=True)
    client = TestClient(create_app(cfg, db=db, clock=clock), headers={"Tailscale-User-Login": "reader@example.test"})
    page = client.get("/today")
    assert "I’ve got this" in page.text and "no-store" in page.headers["cache-control"]
    assert "I’ve got this" not in client.get("/today", headers={"Tailscale-User-Login": "other@example.test"}).text
    assert care.can_prompt(db, cfg, clock())
    day = clock().date()
    client.post("/today/quiet", data={"period": f"{day}:Morning"})
    assert "Enjoy the moment" in client.get("/today").text
    assert not care.can_prompt(db, cfg, clock())
    clock.set(2027, 3, 3, 13, 0)
    assert not care.can_prompt(db, cfg, clock())  # no reason to interrupt
    assert "I’ve got this" in client.get("/today").text
    assert "creative evening" in client.get("/review").text
    assert daily.current_slot(clock()).name == "Afternoon"
    n = Notifier(db, cfg)
    assert n.send("daily", "Reading", dedupe="sample")
    assert not n.send("daily", "Reading", dedupe="sample")
    assert not db.notifications(unread_only=True)


def test_windows_and_completion(clock):
    r = {"title": "Pick up the kids", "id": 2, "done_on": None, "at": "16:30"}

    def choose(hour, minute, **kw):
        clock.set(2027, 3, 3, hour, minute)
        return care.focus(clock(), [r], [], [], kw.get("day"), kw.get("library"), ("Default", "Detail"))

    assert choose(15, 54)["title"] == "Default"
    assert choose(16, 5)["link"] == "#routine-2"
    assert choose(16, 31)["title"] == "Default"
    r["done_on"] = "2027-03-03"
    assert choose(16, 5)["title"] == "Default"
    assert not choose(12, 0, day={"days": [{"events": [{"when": "11:50 to 13:00"}]}]})
    assert not choose(15, 0, library={"paused": True})
    assert not choose(23, 1)
    r["title"] = "Wash dishes"
    tip = {"tip": {"action": "dishes", "message": "Finish dishes", "why": "Marked"}}
    assert choose(12, 0, library=tip)["title"] == "Default"
    r["done_on"] = None
    assert choose(12, 0, library=tip)["title"] == "Follow through"


def test_source_tips_for_upcoming_plans_only():
    now = datetime(2027, 3, 3, 10, tzinfo=refresh.ZONE)
    day = now.date()
    block = dict(day=str(day), kind="Family", at="12:00", until="14:00", finished=False)
    facts = [dict(source="saturday", code="Family", day=day), dict(source="buoy", code="free", day=day)]

    def choose(when, blocks):
        return care.focus(when, [], blocks, [], None, {"tip": brief(facts, day)}, ("Default", "Example"))

    assert choose(now, [block])["link"] == "/time"
    assert choose(now, [])["title"] == "Default"
    assert choose(now, [dict(block, finished=True)])["title"] == "Default"
    assert choose(now.replace(hour=15), [block])["title"] == "Default"
    facts[:] = [dict(source="keeper", code="maintenance", day=day)]
    assert choose(now, [block])["link"] == "/commonplace#week"
    assert choose(now.replace(hour=13), [block])["title"] == "Default"


def test_private_promise_lifecycle(monkeypatch):
    db = sqlite3.connect(":memory:")
    db.executescript("""
        create table intents(transcript_id,speaker_id,owner,kind,confidence,status,closed_at,
                             close_suggested,synced_at,action,due_at);
        create table transcripts(id,chunk_id);
        create table chunks(id,marked,device,seq);
        create table segments(transcript_id,speaker_id);
        create table speakers(id,is_self,do_not_profile,status);
        insert into speakers values(1,1,0,'enrolled');
        insert into segments values(1,1);
        insert into transcripts values(1,1);
        insert into intents values(1,1,'me','task',.95,'pending',null,0,null,'bedtime private phrase',null);
    """)
    now = datetime(2027, 3, 3, 15, 30, tzinfo=refresh.ZONE)
    day = now.date()
    db.execute("insert into chunks values(1,1,'test',?)", (int(now.timestamp()*1000),))
    monkeypatch.setenv("CP_DEVICE", "test")
    monkeypatch.setattr(refresh, "readonly", lambda _: nullcontext(db))
    monkeypatch.setattr(refresh.time, "time", lambda: now.timestamp())

    def run():
        return refresh.listener(day, 1)[0]

    assert run() == [(str(day), "bedtime")]
    rows = [{"source": "listener", "code": "bedtime", "day": day}]
    assert "private phrase" not in str(brief(rows, day))
    assert not brief(rows, day, True) and not brief(rows, day + timedelta(days=1))
    for sql in ["update chunks set marked=0", "update intents set status='done'",
                "insert into segments values(1,2)", "update speakers set do_not_profile=1",
                "update intents set confidence=.5", "update intents set action='already did dishes'",
                "update intents set synced_at=1", "update chunks set device='other'",
                "update intents set action='unrecognized'", "update chunks set seq=seq-86400000"]:
        db.execute("savepoint test")
        db.execute(sql)
        assert not run(), sql
        db.execute("rollback to test")
    db.execute("update chunks set seq=seq-86400000")
    db.execute("update intents set due_at=?", ((now + timedelta(minutes=4)).isoformat(),))
    assert refresh.listener(day, 1) == ([(str(day), "bedtime")], 240)
    db.execute("update intents set due_at=?", (now.isoformat(),))
    assert not run()
