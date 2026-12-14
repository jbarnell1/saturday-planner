import io
import zipfile
from dataclasses import replace
from datetime import date, timedelta
from uuid import uuid4

from fastapi.testclient import TestClient

from commonplace.knowledge import TOPICS, brief, vault
from saturday import commonplace
from saturday.web import create_app


def test_owner_only_and_offline(settings, db, clock, monkeypatch):
    owner = db.upsert_user("Reader", "planner", "reader@example.test")
    db.upsert_user("Other", "planner", "other@example.test")
    config = replace(settings, auth="tailscale", context_owner=str(owner), commonplace_socket="/missing")
    client = TestClient(create_app(config, db=db, clock=clock), headers={"Tailscale-User-Login": "reader@example.test"})
    assert client.get("/today").status_code == 200
    assert client.get("/commonplace").status_code == 503
    for path in ("/commonplace", "/commonplace/export"):
        assert client.get(path, headers={"Tailscale-User-Login": "other@example.test"}).status_code == 404
    for bad in (dict(demo=True), dict(auth="none"), dict(context_owner="")):
        assert not commonplace.enabled(replace(config, **bad), dict(role="planner", id=owner))
    calls = []

    def service(settings, route, payload=None):
        calls.append(route)
        return dict(
            notes=[
                dict(
                    id="123",
                    title="<script>private</script>",
                    body="hello",
                    day="2026-01-01",
                    due=None,
                    topic="Home",
                    version=1,
                )
            ],
            topics=TOPICS,
            links=[],
            rows=[],
            sources=[],
            week="2026-01-01",
            today="2026-01-02",
            tip=None,
            paused=False,
        )

    monkeypatch.setattr(commonplace, "call", service)
    response = client.get("/commonplace")
    assert "no-store" in response.headers["cache-control"]
    assert "&lt;script&gt;private" in response.text
    assert (
        client.post("/commonplace", data={"action": "pause"}, headers={"Origin": "https://bad.invalid"}).status_code
        == 403
    )
    assert calls == ["home"]
    assert (
        client.post(
            "/commonplace", data={"action": "pause"}, headers={"Origin": "http://testserver"}, follow_redirects=False
        ).status_code
        == 303
    )
    assert calls == ["home", "change"]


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
