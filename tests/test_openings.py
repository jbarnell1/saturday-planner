from dataclasses import replace
from datetime import datetime, timedelta

from saturday.openings import proposals


def test_openings(settings, db):
    owner = db.upsert_user("Reader", "planner", "reader@example.test")
    cfg = replace(settings, auth="tailscale", context_owner=str(owner), care_enabled=True,
                  date_helpers="First|Second")
    now = datetime(2026, 12, 14, 16)
    context = dict(days=[dict(day=now.date()+timedelta(days=i), events=[]) for i in range(7)])
    def ideas():
        return {r["kind"]: r for r in proposals(db, cfg, owner, now, context)}

    proposed = ideas()
    assert proposed["Creative"]["at"] == "19:00"
    assert proposed["Date"]["coverage"] == "Needed"
    assert proposed["Date"]["helper"] != proposed["Date"]["alternate"]
    assert proposed["Solo"]["until"] == "11:00"
    assert proposed["Child"]["day"] == "2026-12-20"
    assert not proposals(db, cfg, owner, now, dict(context, missing=["events"]))
    assert not proposals(db, cfg, owner + 1, now, context)
    assert not db.family_time(owner, now.date(), now.date()+timedelta(days=6))
    context["days"][1]["events"] = [dict(when="18:00 to 18:55")]
    context["days"][5]["events"] = [dict(when="All day")]
    result = ideas()
    assert "Solo" not in result and "Date" not in result
    assert result["Creative"]["day"] == "2026-12-17"
