import json
import time
from datetime import UTC, datetime, timedelta

from commonplace import chat_bridge, memory, recall, refresh


def test_deliberate_saves(monkeypatch):
    now = datetime.now(UTC)
    connected = (now - timedelta(minutes=5)).isoformat()
    data = [{"title": "  A  garden  ", "stamp": int(now.timestamp() * 1000)},
            {"title": "Before enabling", "stamp": int(now.timestamp()) - 700},
            {"title": "https://example.test/private", "stamp": int(now.timestamp())}]
    monkeypatch.setattr(refresh, "run", lambda *args: json.dumps(data))
    items, ready = refresh.bookmarks("owner@example.test", connected, now)
    assert ready and len(items) == 1
    draft = memory.Capture(**items[0])
    assert draft.body == "A garden" and draft.valid("karakeep", now.date())
    assert not draft.valid("listener", now.date())
    assert not draft.valid("karakeep", now.date() + timedelta(days=8))


def test_content_free_chat(tmp_path):
    file = tmp_path / "health.json"
    assert chat_bridge.service_status("listener", file) == "unknown"
    file.write_text(json.dumps({"listener": "transcript text", "as_of": time.time()}))
    assert chat_bridge.service_status("listener", file) == "unknown"
    file.write_text(json.dumps({"listener": True, "as_of": time.time() - 901}))
    assert chat_bridge.service_status("listener", file) == "unknown"
    file.write_text(json.dumps({"listener": True, "as_of": time.time()}))
    assert chat_bridge.service_status("listener", file) == "healthy"


def test_only_dated_links():
    notes = [dict(id="a", topic="People", related=["b", "c"]),
             dict(id="b", topic="Moments", day="2026-05-10"),
             dict(id="c", topic="Moments", day="2026-05-10")]
    assert not recall.patterns(notes)
    notes[1]["day"] = "2026-05-12"
    pattern, = recall.patterns(notes)
    assert pattern["count"] == 2 and pattern["evidence"][0]["id"] == "b"
