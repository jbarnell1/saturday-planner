import hashlib
import sqlite3
from contextlib import nullcontext
from dataclasses import replace
from datetime import UTC, date, datetime
from unittest.mock import MagicMock

from commonplace import guide, refresh
from commonplace.knowledge import OBSERVATIONS, brief
from commonplace.memory import Moment, save_moment
from saturday import care
from saturday.companion import HeardBatch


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


def test_finished_errands_read_only_the_owners_span(monkeypatch):
    c = sqlite3.connect(":memory:")
    c.executescript("""
    create table voice_done(segment_id,start_char,chars,review);
    create table segments(id,speaker_id,transcript_id,text);
    create table speakers(id,is_self,status,do_not_profile);
    create table transcripts(id,chunk_id);
    create table chunks(id,device,seq);
    create table devices(device_id,active);
    insert into devices values('p',1);
    insert into chunks values(4,'p',1800000000000);
    insert into transcripts values(3,4);
    insert into speakers values(2,1,'enrolled',0);
    insert into segments values(1,2,3,'Family chatter. I got the lemons');
    insert into voice_done values(1,18,14,0);""")
    monkeypatch.setenv("CP_DEVICE", "p")
    monkeypatch.setattr(refresh, "readonly", lambda _: nullcontext(c))
    monkeypatch.setattr(refresh.time, "time", lambda: 1800000060)
    [row] = refresh.finished_errands("2027-01-01T00:00:00+00:00")
    assert (row["text"], row["at"], row["review"]) == ("got the lemons", 1800000000, False)
    sent = []
    monkeypatch.setattr(refresh, "run", lambda args, stdin="": sent.append(stdin))
    refresh.pass_places(1, "2027-01-01T00:00:00+00:00")       # there is no voice_places table here
    assert HeardBatch.model_validate_json(sent[0]).finished[0].text == "got the lemons"
    c.execute("update speakers set do_not_profile=1")
    assert refresh.finished_errands("2027-01-01T00:00:00+00:00") == []


def test_a_moment_keeps_its_digest_and_a_preference_is_filed_as_one():
    class Conn:
        def __init__(self):
            self.rows = []

        def execute(self, sql, args=()):
            self.rows.append((sql, args))
            return self

        def fetchone(self):
            return dict(name="saturday")

    c = Conn()
    save_moment(c, Moment(entry=1, day="2027-03-01", body="Pancakes"), date(2027, 3, 2))
    old = hashlib.sha256(b'{"entry":1,"day":"2027-03-01","person":"","body":"Pancakes"}').hexdigest()
    assert c.rows[-1][1][2] == "Moments" and c.rows[-1][1][-1] == old
    save_moment(c, Moment(entry=1, day="2027-03-01", body="Pancakes", kind="preference"), date(2027, 3, 2))
    assert c.rows[-1][1][2] == "Preferences" and c.rows[-1][1][-1] != old
