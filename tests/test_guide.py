import re
from dataclasses import replace
from datetime import date, datetime, timedelta

from fastapi.testclient import TestClient

from commonplace import journal, recall
from saturday import care
from saturday.notify import Notifier
from saturday.web import create_app


def test_journal_scopes_people_year_and_anniversaries():
    today = date(2026, 12, 14)
    notes = [dict(id="p", topic="People", title="Robin", day=today),
             dict(id="x", topic="Sayings", day=today),
             dict(id="a", topic="Moments", day=today.replace(year=2025)),
             dict(id="b", topic="Moments", day=today.replace(year=2024))]
    data = dict(notes=notes, links=[dict(a="p", b=k) for k in ("a", "b")], today=today)
    view = journal.arrange(data, "p", 2025, True)
    assert view["entries"] == [notes[2]]
    assert view["anniversary"] == notes[2:]
    assert journal.arrange(data, "p", book=True)["entries"] == notes[2:][::-1]


def test_recall_excludes_expired_before_local_embedding(monkeypatch):
    today = date(2026, 12, 14)
    note = dict(id="a", day=today, title="Robin", topic="People", body="A blue ceramic mug", related=[])
    other = dict(note, id="b", topic="Ideas", body="Robin likes hot drinks")
    expired = dict(note, id="c", title="Outdated", until_day=today-timedelta(days=1))
    data = dict(today=today, notes=[note, other, expired], rows=[], links=[dict(a="a", b="b")])
    monkeypatch.setenv("CP_EMBED", "test")

    def embed(path, payload):
        assert path == "/api/embed" and "Outdated" not in str(payload)
        return {"embeddings": [[1, 0], [1, 0], [0, 1]]}

    monkeypatch.setattr(recall, "local", embed)
    assert [r["anchor"] for r in recall.retrieve(data, "coffee", True)] == ["#n-a", "#n-b"]
    assert recall.suggestions(other, [note, other]) == [("a", "Mentioned here")]
    assert recall.suggestions(note, [dict(note, id="new")]) == [("new", "Possible duplicate")]


def test_feedback_is_scoped_and_rejects_stale_card(db, clock, settings):
    owner = db.upsert_user("Reader", "planner", "reader@example.test")
    cfg = replace(settings, auth="tailscale", context_owner=str(owner), care_enabled=True)
    client = TestClient(create_app(cfg, db=db, clock=clock), headers={"Tailscale-User-Login": "reader@example.test"})
    selected = care.live_idea(db, cfg, clock())
    page = client.get("/today")
    assert re.search('name="key" value="' + selected["key"] + '"', page.text)
    form = dict(period=f"{clock().date()}:Morning", key=selected["key"], action="wrong")
    assert client.post("/today/feedback", data=form).status_code == 403
    client.headers["sec-fetch-site"] = "same-origin"
    client.post("/today/feedback", data=dict(form, key="stale"))
    assert care.can_prompt(db, cfg, clock())
    client.post("/today/feedback", data=form)
    assert not care.can_prompt(db, cfg, clock())
    assert not care.tailor(db, owner, clock()+timedelta(days=13), selected)
    assert care.tailor(db, owner, clock()+timedelta(days=14), selected)
    assert care.tailor(db, owner+1, clock(), selected)
    assert not db.notebook(owner)
    client.post("/today/feedback", data=dict(action="reset"))
    assert not care.preferences(db, owner, clock())


def test_explicit_childcare_and_timing():
    now = datetime(2026, 12, 14, 10)
    event = dict(title="Babysitter available", when="12:30 to 14:00")
    household = {"days": [dict(day=now.date(), events=[event])]}
    guide = {"guide": {"key": "skip"}}

    def choose():
        return care.focus(now, [], [], [], household, guide, ("Idea", "Details"))

    assert choose()["link"] == "/time#book"
    event["title"] = "Babysitter unavailable"
    assert choose() is None
    block = dict(day=str(now.date()), at="12:00", until="12:30", finished=False)
    assert not care.clashes([block], household)[0]["calendar_clash"]
    block["until"] = "13:00"
    assert care.clashes([block], household)[0]["calendar_clash"]


def test_quiet_digest_avoids_extra_pushes(settings, db):
    sent = []
    cfg = replace(settings, care_enabled=True, ntfy_url="https://example.test")
    n = Notifier(db, cfg, lambda *args: sent.append(args))
    for kind in ("inbox", "wrapup", "summary"):
        assert n.send(kind, "Update")
    assert not sent and not db.notifications(unread_only=True)
    assert n.send("plan", "Options ready")
    assert len(sent) == 1
