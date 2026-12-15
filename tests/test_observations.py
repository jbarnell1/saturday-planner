import sqlite3
from contextlib import nullcontext
from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import MagicMock

from commonplace import guide, refresh
from commonplace.knowledge import OBSERVATIONS, brief
from saturday import care


def test_only_current_topics_cross_the_boundary(monkeypatch):
    c = sqlite3.connect(":memory:")
    c.executescript("""
    create table noticing_people(person,since_ms);
    create table noticing_hits(segment,person,topic,day,expires);
    create table noticing_blocks(topic);
    create table segments(id,speaker_id,transcript_id);
    create table speakers(id,status,do_not_profile);
    create table transcripts(id,chunk_id);
    create table chunks(id,device,seq);
    create table devices(device_id,active);
    insert into devices values('p',1);
    insert into chunks values(4,'p',1800000000000);
    insert into transcripts values(3,4);
    insert into speakers values(2,'enrolled',0);
    insert into segments values(1,2,3);
    insert into noticing_people values(2,0);
    insert into noticing_hits values(1,2,'paint','2027-01-15','2027-01-17');
    insert into noticing_hits values(1,2,'private words','2027-01-15','2027-01-17');
    """)
    monkeypatch.setenv("CP_DEVICE", "p")
    monkeypatch.setattr(refresh, "readonly", lambda _: nullcontext(c))
    stamp = datetime(2027, 1, 15, tzinfo=UTC)

    def read():
        return refresh.observations(stamp.date(), stamp.isoformat())

    assert read() == [("2027-01-15", "noticed_paint")]
    for sql in ("update devices set active=0", "update speakers set do_not_profile=1",
                "delete from noticing_people", "update segments set speaker_id=7",
                "update noticing_hits set expires='2027-01-14'", "insert into noticing_blocks values('paint')",
                "update chunks set device='other'", "update noticing_people set since_ms=1900000000000"):
        c.execute("savepoint test")
        c.execute(sql)
        assert not read()
        c.execute("rollback to test")


def test_observation_is_private_and_optional(monkeypatch, clock, settings, db):
    assert set(guide.QUIET_IDEAS) == set(OBSERVATIONS)
    now = clock()
    data = [dict(source="listener", code="noticed_paint", day=now.date())]
    assert brief(data, now.date()) is None
    c = MagicMock()
    c.execute.return_value.fetchall.return_value = []
    digest, _, _ = guide.inputs(c, data, now)
    c.execute.return_value.fetchone.return_value = dict(choice="noticed_paint", fingerprint=digest)
    suggestion = guide.current(c, data, now)
    assert suggestion["passive"]
    assert guide.current(c, [], now) is None
    owner = db.upsert_user("Owner", "planner", "reader@example.test")
    cfg = replace(settings, auth="tailscale", context_owner=str(owner), care_enabled=True)
    monkeypatch.setattr(care.commonplace, "summary", lambda *_: dict(guide=suggestion))
    selected = care.live_idea(db, cfg, now)
    assert "paint" in selected["detail"] and selected["passive"]
    assert not care.can_prompt(db, cfg, now)
    assert not db.notebook(owner)
