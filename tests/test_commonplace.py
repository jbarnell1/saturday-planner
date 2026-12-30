import io
import zipfile
from dataclasses import replace
from datetime import date, timedelta
from uuid import uuid4

from fastapi.testclient import TestClient

from commonplace import api, portal, refresh
from commonplace.knowledge import brief, vault
from saturday import commonplace
from saturday.web import create_app


def test_owner_only_and_offline(settings, db, clock):
    owner = db.upsert_user("Reader", "planner", "reader@example.test")
    db.upsert_user("Other", "planner", "other@example.test")
    config = replace(
        settings,
        auth="tailscale",
        context_owner=str(owner),
        commonplace_socket="/missing",
        commonplace_url="https://library.example.test/",
    )
    client = TestClient(create_app(config, db=db, clock=clock), headers={"Tailscale-User-Login": "reader@example.test"})
    assert client.get("/today").status_code == 200
    response = client.get("/commonplace", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == config.commonplace_url
    assert "no-store" in response.headers["cache-control"]
    assert "Open Commonplace" in client.get("/notebook").text
    assert "Open Commonplace" not in client.get("/notebook", headers={"Tailscale-User-Login": "other@example.test"}).text
    assert client.get("/commonplace/export").status_code == 404
    assert client.post("/commonplace", data={"action": "pause"}).status_code == 405
    assert client.get("/commonplace", headers={"Tailscale-User-Login": "other@example.test"}).status_code == 404
    for bad in (dict(demo=True), dict(auth="none"), dict(context_owner="")):
        assert not commonplace.enabled(replace(config, **bad), dict(role="planner", id=owner))


def test_saturday_emits_only_dated_categories(monkeypatch, settings, db, user, clock):
    client = TestClient(create_app(settings, db=db, clock=clock))
    d = clock().date()
    client.post("/notebook/save", data=dict(topic="Little moment", body="Private story"))
    client.post("/notebook/save", data=dict(body="Private reminder", day=str(d), at="12:40"))
    client.post("/notebook/save", data=dict(body="Last day", day=str(d + timedelta(days=14)), at="23:00"))

    def query(sql, params):
        with db.conn() as conn:
            return [tuple(row) for row in conn.execute(sql, params)]

    monkeypatch.setattr(refresh, "planner_query", query)
    rows, _ = refresh.saturday(d, user["id"])
    assert rows == [(str(d), "follow"), (str(d + timedelta(days=14)), "follow")]
    assert refresh.saturday(d, -1)[0] == []


def test_context_and_literal_export():
    d = date(2026, 1, 2)
    facts = [dict(source="saturday", code="Family", day=d), dict(source="buoy", code="free", day=d)]
    assert "costs nothing" in brief(facts, d)["message"]
    assert not brief(facts, d, True)
    assert not brief(facts, d + timedelta(days=1))
    a, b = str(uuid4()), str(uuid4())
    notes = [
        dict(id=key, title="../a", body="![](https://example.test)\n<script>", day=d, topic="Home", due=None)
        for key in (a, b)
    ]
    with zipfile.ZipFile(io.BytesIO(vault(notes, [dict(a=a, b=b)]))) as z:
        assert "Weeks/2026-W01.md" in z.namelist()
        assert all(".." not in path for path in z.namelist())
        page = z.read(f"Notes/{a}.md").decode()
        assert "    ![]" in page and "    <script>" in page and f"[[{b}]]" in page


def test_separate_app_identity_and_scope(monkeypatch):
    origin = "https://library.example.test:1234"
    monkeypatch.setenv("CP_LOGIN", "person@example.test")
    monkeypatch.setenv("CP_ORIGIN", origin)
    monkeypatch.setenv("CP_KEEPER_URL", "https://docs.example.test/docs/")
    for invalid in ("javascript:alert(1)", "http://example.test/", "https://x@y/", "https://x/?private", "https://["):
        monkeypatch.setenv("CP_LISTENER_URL", invalid)
        assert "listener" not in portal.source_links()
    d = date(2026, 1, 1)
    monkeypatch.setattr(
        api,
        "home",
        lambda: dict(
            today=d,
            week=d,
            notes=[
                dict(id="a", title="<script>private</script>", body="example", topic="Ideas", day=d, due=d, version=1)
            ],
            rows=[dict(source="keeper", label="Maintenance due", origin="Doc Keeper", day=d)],
            links=[],
            sources=[
                dict(name="keeper", label="Doc Keeper", enabled=True, fresh=True, stamp="09:30"),
                dict(name="listener", label="Listener", enabled=True, fresh=True, stamp="09:30"),
                dict(name="buoy", label="Buoy", enabled=True, fresh=False, stamp="08:00"),
            ],
            topics=["Ideas"],
            paused=False,
            tip=None,
        ),
    )
    calls = []
    monkeypatch.setattr(api, "change", calls.append)
    client = TestClient(portal.portal, base_url=origin)
    monkeypatch.setattr(api, "health", lambda: {"ok": True})
    assert client.get("/healthz").status_code == 403
    assert client.get("/").status_code == 403
    assert client.get("/export", headers={"Tailscale-User-Login": "other@example.test"}).status_code == 403
    client.headers["Tailscale-User-Login"] = "person@example.test"
    assert client.get("/healthz").json() == {"ok": True}
    response = client.get("/")
    assert "no-store" in response.headers["cache-control"]
    assert "&lt;script&gt;private" in response.text
    assert response.text.count('href="https://docs.example.test/docs/" rel="noreferrer"') == 2
    assert "2/3 current" in response.text and "1 current item" in response.text
    assert "Nothing to show" in response.text and "Unavailable" in response.text
    assert client.post("/", data={"action": "pause"}).status_code == 403
    assert not calls
    assert (
        client.post("/", headers={"origin": origin}, data={"action": "pause"}, follow_redirects=False).status_code
        == 303
    )
    assert len(calls) == 1
    assert client.get("/v1/home").status_code == 404
    brief_client = TestClient(portal.reader)
    assert brief_client.get("/v1/home").status_code == 404
    assert brief_client.post("/v1/change", json={"action": "pause"}).status_code == 404
    assert brief_client.get("/v1/export").status_code == 404
