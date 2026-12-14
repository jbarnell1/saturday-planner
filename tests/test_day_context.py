"""Private snapshot, deliberately separate from outing and household data."""

import dataclasses
import json
from datetime import UTC, timedelta

import pytest
from fastapi.testclient import TestClient

from saturday import day_context, ics
from saturday.web import create_app


@pytest.fixture
def source(settings, clock, db, tmp_path):
    owner = db.upsert_user("Reader", "planner", "reader@example.test")
    file = tmp_path / "context.json"
    config = dataclasses.replace(settings, auth="tailscale", context_owner=str(owner), context_file=str(file))
    today = clock().date()
    data = {
        "zone": settings.tz_name,
        "as_of": clock().isoformat(),
        "days": {
            str(today): {
                "events": [{"title": "Garden club", "all_day": False, "start": "16:00", "end": "17:00"}],
                "meals": [{"slot": "Dinner", "title": "Private noodles"}],
                "tip": "Prepare the vegetables before leaving.",
            },
            str(today + timedelta(days=1)): {
                "events": [{"title": "Art fair", "all_day": True}], "meals": []
            },
        },
        "groceries": 2,
        "items": ["<b>Apricots</b>", "Private beans"],
    }
    file.write_text(json.dumps(data))
    return config, owner, file, data


def test_only_named_planner_sees_private_snapshot(source, db, clock):
    config, owner, file, data = source
    other = db.upsert_user("Other", "planner", "other@example.test")
    client = TestClient(create_app(config, db=db, clock=clock), headers={"Tailscale-User-Login": "reader@example.test"})
    response = client.get("/today")
    assert "no-store" in response.headers["Cache-Control"]
    for word in ("Garden club", "16:00 to 17:00", "Private noodles", "Art fair", "All day",
                 "Prepare the vegetables", "2 open", "&lt;b&gt;Apricots&lt;/b&gt;"):
        assert word in response.text
    assert "<b>Apricots</b>" not in response.text
    for url in ("/", "/plan", "/settings", "/review", "/notebook", "/learned", "/reflect"):
        html = client.get(url).text
        assert "Garden club" not in html and "Private noodles" not in html and "Private beans" not in html
    assert "Garden club" not in ics.build_feed(db, config.tz)
    other_page = client.get("/today", headers={"Tailscale-User-Login": "other@example.test"})
    assert other_page.status_code == 200 and "At home today" not in other_page.text
    assert day_context.read(config, other, clock()) is None
    for options in (dict(auth="none"), dict(demo=True), dict(context_owner=""), dict(context_file="")):
        assert day_context.read(dataclasses.replace(config, **options), owner, clock()) is None
    assert file.read_text() == json.dumps(data)
    assert not db.daily_items(owner, clock().date())


def test_bad_stale_and_future_data_do_not_break_today(source, clock):
    config, owner, file, data = source
    unavailable = {"unavailable": True}
    for minutes in (-360, -400, 1):
        stamp = (clock().astimezone(UTC) + timedelta(minutes=minutes)).isoformat()
        file.write_text(json.dumps(dict(data, as_of=stamp)))
        assert day_context.read(config, owner, clock()) == unavailable
    for change in (dict(days={}), dict(zone="UTC"), dict(groceries=True), dict(items=["1", "2", "3"]),
                   dict(as_of="2027-03-03"), dict(days={str(clock().date()): {"events": [{}], "meals": []}})):
        file.write_text(json.dumps(dict(data, **change)))
        assert day_context.read(config, owner, clock()) == unavailable
    for entry in ("bad data", " " * 131073, "null"):
        file.write_text(entry)
        assert day_context.read(config, owner, clock()) == unavailable
    file.unlink()
    assert day_context.read(config, owner, clock()) == unavailable


def test_partial_refresh_hides_failed_source(source, clock):
    config, owner, file, data = source
    file.write_text(json.dumps(dict(data, missing=["events", "groceries"])))
    result = day_context.read(config, owner, clock())
    assert result["groceries"] is None and not result["shopping"]
    assert result["days"][0]["events"] == [] and result["days"][0]["meals"]
