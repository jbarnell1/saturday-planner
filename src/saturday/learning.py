"""Learning, in three layers a person can read and correct.

1. The event log (db.events): every option shown, with its context, and what became of it.
2. Stats computed here in code. Claude reads them through get_stats and never computes them.
3. Learned notes: short plain sentences with their evidence. Some come from the pattern
   finders below, some from Claude through the memory tool, some from "remember" in chat.

The rules that keep it honest live here too: a note needs three supporting events before it
counts, a deleted note is not re-learned from the same evidence, every change is logged with
undo, and pinned notes belong to the person who pinned them.
"""

from __future__ import annotations

import re
from collections import defaultdict

from .db import DB, now, slug
from .rules import Rules

ACCEPTED = {"accepted", "done", "swapped"}
DECLINED = {"turned_down", "rerolled", "not_chosen", "skipped"}
DIMENSIONS = ["category", "town", "cost_band", "temp_band", "week_of_month", "equipment"]
MACHINE = {"reflection", "claude"}


# --- stats -----------------------------------------------------------------------------------


def stats(db: DB, since: str | None = None) -> dict[str, list[dict]]:
    """Acceptance rate and average rating by category, town, cost band, temperature band, week
    of the month and equipment."""
    ratings = {
        p["id"]: [r for r in (p["rating_kids"], p["rating_adults"]) if r]
        for p in db.plans("status = 'done'")
    }
    table: dict[str, dict[str, dict]] = {d: defaultdict(lambda: {"shown": 0, "accepted": 0, "ratings": []})
                                         for d in DIMENSIONS}
    for event in db.events(since):
        if event["kind"] in {"surprise"} or event["outcome"] not in ACCEPTED | DECLINED:
            continue
        attrs = event["attrs"] or {}
        for dimension in DIMENSIONS:
            value = attrs.get(dimension)
            if value in (None, ""):
                value = "none" if dimension == "equipment" else None
            if value is None:
                continue
            cell = table[dimension][str(value)]
            cell["shown"] += 1
            if event["outcome"] in ACCEPTED:
                cell["accepted"] += 1
            if event["outcome"] == "done":
                cell["ratings"].extend(ratings.get(event["plan_id"], []))
    out: dict[str, list[dict]] = {}
    for dimension, cells in table.items():
        rows = []
        for value, cell in cells.items():
            rated = cell["ratings"]
            rows.append({
                "value": value, "shown": cell["shown"], "accepted": cell["accepted"],
                "rate": round(cell["accepted"] / cell["shown"], 2) if cell["shown"] else None,
                "avg_rating": round(sum(rated) / len(rated), 2) if rated else None, "rated": len(rated),
            })
        out[dimension] = sorted(rows, key=lambda r: (-r["shown"], r["value"]))
    return out


def turn_down_counts(db: DB) -> dict[str, int]:
    rows = db.all("SELECT reason, COUNT(*) AS n FROM events WHERE reason IS NOT NULL "
                  "AND outcome IN ('turned_down', 'rerolled', 'skipped') GROUP BY reason")
    return {r["reason"]: r["n"] for r in rows}


# --- notes: create, edit, pin, delete, undo ----------------------------------------------------


def _status(evidence_count: int, pinned: bool, rules: Rules) -> str:
    if pinned:
        return "pinned"
    return "active" if evidence_count >= rules.note_min_evidence else "tentative"


def _snapshot(note: dict | None) -> dict | None:
    if note is None:
        return None
    keep = ["text", "key", "effect", "evidence_count", "evidence", "first_seen", "last_seen", "status",
            "edited_by", "deleted_at", "path"]
    return {k: note.get(k) for k in keep}


def _log(db: DB, note_id: int, who: str, action: str, before: dict | None, after: dict | None) -> None:
    db.insert("note_changes", note_id=note_id, at=now(), who=who, action=action, before=before, after=after)


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) > 2}


def similar(a: str, b: str) -> bool:
    wa, wb = _words(a), _words(b)
    return bool(wa and wb) and len(wa & wb) / len(wa | wb) >= 0.5


def blocked_by_deletion(db: DB, rules: Rules, *, text: str, key: str | None,
                        evidence: list[int]) -> dict | None:
    """The note a person deleted that this one would bring back. A deleted note may return only
    on fresh evidence: enough supporting events that the deleted note never counted."""
    for old in db.all("SELECT * FROM notes WHERE status = 'deleted'"):
        if old["edited_by"] in MACHINE:
            continue
        same = (key is not None and old["key"] == key) or (key is None and similar(old["text"], text))
        if not same:
            continue
        fresh = [e for e in evidence if e not in set(old["evidence"] or [])]
        if key is None:
            # A free-text note carries no event list, so count what has happened since.
            fresh = db.all("SELECT id FROM events WHERE outcome != 'shown' AND outcome_at > ?",
                           [old["deleted_at"] or now()])
        if len(fresh) < rules.note_min_evidence:
            return old
    return None


def add_note(db: DB, rules: Rules, text: str, who: str, *, key: str | None = None,
             effect: dict | None = None, evidence: list[int] | None = None,
             evidence_count: int | None = None, pinned: bool = False, path: str | None = None,
             first_seen: str | None = None, last_seen: str | None = None) -> int:
    evidence = evidence or []
    count = evidence_count if evidence_count is not None else len(evidence)
    today = now()[:10]
    note_id = db.insert(
        "notes", text=text.strip(), key=key, effect=effect, evidence_count=count, evidence=evidence,
        first_seen=first_seen or today, last_seen=last_seen or today,
        status=_status(count, pinned, rules), edited_by=who, created_at=now(), path=path,
    )
    if not path:
        db.update("notes", note_id, path=f"/memories/notes/{note_id}-{slug(text)[:40]}.md")
    _log(db, note_id, who, "create", None, _snapshot(db.note(note_id)))
    return note_id


def edit_note(db: DB, rules: Rules, note_id: int, who: str, *, text: str | None = None,
              evidence_count: int | None = None, evidence: list[int] | None = None,
              effect: dict | None = None, last_seen: str | None = None) -> None:
    before = db.note(note_id)
    if not before or before["status"] == "deleted":
        return
    fields: dict = {"edited_by": who}
    if text is not None:
        fields["text"] = text.strip()
    if evidence is not None:
        fields["evidence"] = evidence
        fields["evidence_count"] = len(evidence)
    if evidence_count is not None:
        fields["evidence_count"] = evidence_count
    if effect is not None:
        fields["effect"] = effect
    if last_seen is not None:
        fields["last_seen"] = last_seen
    count = fields.get("evidence_count", before["evidence_count"])
    fields["status"] = _status(count, before["status"] == "pinned", rules)
    db.update("notes", note_id, **fields)
    _log(db, note_id, who, "edit", _snapshot(before), _snapshot(db.note(note_id)))


def set_pinned(db: DB, rules: Rules, note_id: int, who: str, pinned: bool) -> None:
    before = db.note(note_id)
    if not before or before["status"] == "deleted":
        return
    db.update("notes", note_id, status=_status(before["evidence_count"], pinned, rules), edited_by=who)
    _log(db, note_id, who, "pin" if pinned else "unpin", _snapshot(before), _snapshot(db.note(note_id)))


def delete_note(db: DB, note_id: int, who: str) -> None:
    before = db.note(note_id)
    if not before or before["status"] == "deleted":
        return
    db.update("notes", note_id, status="deleted", deleted_at=now(), edited_by=who)
    _log(db, note_id, who, "delete", _snapshot(before), _snapshot(db.note(note_id)))


def undo(db: DB, change_id: int, who: str) -> bool:
    """Put a note back the way it was before one change."""
    change = db.one("SELECT * FROM note_changes WHERE id = ? AND undone = 0", [change_id])
    if not change:
        return False
    if change["action"] == "create":
        db.run("DELETE FROM notes WHERE id = ?", [change["note_id"]])
    elif change["before"]:
        db.update("notes", change["note_id"], **change["before"])
    db.update("note_changes", change_id, undone=1)
    db.insert("note_changes", note_id=change["note_id"], at=now(), who=who,
              action=f"undo {change['action']}", before=change["after"], after=change["before"], undone=1)
    return True


# --- pattern finders: reflection without Claude ------------------------------------------------


def _round_up(value: float, step: int) -> int:
    return int(-(-value // step) * step)


def find_patterns(db: DB, since: str | None = None) -> list[dict]:
    """Patterns in the event log that are plain enough for code to see. Each is a candidate
    note: a key, a sentence, the ranking effect and the events behind it."""
    declined = [e for e in db.events(since)
                if e["reason"] and e["outcome"] in {"turned_down", "rerolled", "skipped"}]
    by_reason: dict[str, list[dict]] = defaultdict(list)
    for event in declined:
        by_reason[event["reason"]].append(event)
    found: list[dict] = []

    def add(key: str, text: str, when: dict, delta: float, events: list[dict]) -> None:
        if len(events) >= 2:
            found.append({
                "key": key, "text": text, "effect": {"when": when, "delta": delta},
                "evidence": [e["id"] for e in events],
                "first_seen": min(e["at"] for e in events)[:10], "last_seen": max(e["at"] for e in events)[:10],
            })

    cold = [e for e in by_reason["too_cold"] if (e["attrs"] or {}).get("setting") == "outdoor"]
    temps = [e["attrs"]["feels_like"] for e in cold if e["attrs"].get("feels_like") is not None]
    limit = _round_up(max(temps) + 1, 5) if temps else 45
    add("too_cold:outdoor", f"Outdoor plans under {limit}°F get turned down",
        {"setting": "outdoor", "feels_like_lt": limit}, -2.0, cold)

    far = [e for e in by_reason["too_far"] if (e["attrs"] or {}).get("drive")]
    if far:
        drive = min(e["attrs"]["drive"] for e in far)
        add("too_far", f"Plans {drive} minutes away or more get turned down as too far",
            {"drive_gt": drive - 1}, -2.0, far)

    pricey = [e for e in by_reason["too_expensive"] if (e["attrs"] or {}).get("cost") is not None]
    if pricey:
        cost = min(e["attrs"]["cost"] for e in pricey)
        add("too_expensive", f"Plans of ${cost:.0f} or more get turned down as too expensive",
            {"cost_gt": cost - 0.01}, -2.0, pricey)

    tired = [e for e in by_reason["kids_too_tired"] if (e["attrs"] or {}).get("kind") == "nap_stretch"]
    add("kids_too_tired:nap_stretch", "Nap-stretch days get turned down when the kids are tired",
        {"kind": "nap_stretch"}, -1.0, tired)

    for reason, label in (("not_in_the_mood", "not in the mood"), ("done_recently", "done recently")):
        by_category: dict[str, list[dict]] = defaultdict(list)
        for event in by_reason[reason]:
            category = (event["attrs"] or {}).get("category")
            if category:
                by_category[category].append(event)
        for category, events in by_category.items():
            add(f"{reason}:{category}", f"{category.capitalize()} outings get turned down as {label}",
                {"category": category}, -1.0, events)

    liked: dict[str, list[dict]] = defaultdict(list)
    plans = {p["id"]: p for p in db.plans("status = 'done'")}
    for event in db.events(since):
        plan = plans.get(event["plan_id"])
        category = (event["attrs"] or {}).get("category")
        if event["outcome"] != "done" or not plan or not category:
            continue
        scores = [r for r in (plan["rating_kids"], plan["rating_adults"]) if r]
        if scores and sum(scores) / len(scores) >= 2.5:
            liked[category].append(event)
    for category, events in liked.items():
        add(f"liked:{category}", f"{category.capitalize()} outings rate well", {"category": category}, 1.0, events)
    return found


def reflect(db: DB, rules: Rules, since: str | None = None, who: str = "reflection") -> list[str]:
    """Update the learned notes from the pattern finders. Returns what changed, in words."""
    changed: list[str] = []
    for pattern in find_patterns(db, since):
        existing = db.one("SELECT * FROM notes WHERE key = ? AND status != 'deleted'", [pattern["key"]])
        if existing:
            evidence = sorted(set(existing["evidence"] or []) | set(pattern["evidence"]))
            if evidence == sorted(existing["evidence"] or []):
                continue
            owned_by_person = existing["status"] == "pinned" or existing["edited_by"] not in MACHINE
            edit_note(db, rules, existing["id"], who if not owned_by_person else existing["edited_by"],
                      text=None if owned_by_person else pattern["text"], evidence=evidence,
                      effect=None if owned_by_person else pattern["effect"], last_seen=pattern["last_seen"])
            changed.append(f"Updated: {pattern['text']} ({len(evidence)} events)")
            continue
        blocker = blocked_by_deletion(db, rules, text=pattern["text"], key=pattern["key"],
                                      evidence=pattern["evidence"])
        evidence = pattern["evidence"]
        if blocker:
            continue
        deleted = db.one("SELECT * FROM notes WHERE key = ? AND status = 'deleted' ORDER BY id DESC",
                         [pattern["key"]])
        if deleted and deleted["edited_by"] not in MACHINE:
            # Coming back on fresh evidence only: the old events stay with the deleted note.
            evidence = [e for e in evidence if e not in set(deleted["evidence"] or [])]
        add_note(db, rules, pattern["text"], who, key=pattern["key"], effect=pattern["effect"],
                 evidence=evidence, first_seen=pattern["first_seen"], last_seen=pattern["last_seen"])
        changed.append(f"New: {pattern['text']} ({len(evidence)} events)")
    return changed


def remember(db: DB, rules: Rules, text: str, who: str) -> int:
    """Something said with "remember" becomes a pinned note at once."""
    return add_note(db, rules, text, who, pinned=True)
