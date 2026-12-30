"""Whether an errand is finished. Being there proves nothing, so a visit is never evidence.

A tap finishes a reminder at once. Two other things can suggest that one is finished: the owner
saying so to Listener, or a fuel purchase for a fuel reminder. They raise a quiet question. With
a rule switched on, clear evidence that fits exactly one reminder finishes it, with an undo.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

RULES = ("errand", "fuel")                 # both start off
UNDO_DAYS = 2
FUEL = re.compile(r"\b(?:gas|gasoline|petrol|fuel|diesel|fill(?:ed)? up|"
                  r"fill(?:ed)? (?:up )?the (?:tank|car|van|truck))\b", re.I)
NOT_FUEL = re.compile(r"\b(?:propane|grill|mower|bill|leak|stove|heater|can|company|utility|fireplace)\b", re.I)
LEAD = re.compile(r"^(?:get|got|buy|bought|grab|grabbed|pick(?:ed)? up|return(?:ed)?|drop(?:ped)? off|mail(?:ed)?|"
                  r"order(?:ed)?|ask about|asked about)\b", re.I)
SMALL = frozenset(("a", "an", "the", "some", "my", "our", "more", "of", "for", "and", "to", "at", "in", "on",
                   "from", "i", "we", "just", "already", "up"))


def words(text: str) -> frozenset[str]:
    text = LEAD.sub("", text.strip()).casefold().replace("’", "'")
    found = (w.removesuffix("'s") for w in re.findall(r"[\w']+", text))
    return frozenset(w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w
                     for w in found if w not in SMALL)


def is_fuel(text: str) -> bool:
    return bool(FUEL.search(text)) and not NOT_FUEL.search(text)


def rules(db, owner: int) -> dict[str, bool]:
    saved = json.loads(db.meta(f"companion_rules_{owner}") or "{}")
    return {name: saved.get(name) is True for name in RULES}


def set_rules(db, owner: int, values: dict[str, bool]) -> None:
    db.set_meta(f"companion_rules_{owner}", json.dumps(rules(db, owner) | values))


def _when(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


def _weigh(db, owner, matches, kind, rule, strong, seen) -> None:
    """One fitting reminder is evidence. Two fitting reminders are a guess."""
    if len(matches) == 1:
        auto = strong and rules(db, owner)[rule]
        db.add_evidence(owner, matches[0]["key"], kind, seen, auto)


def speech(db, owner: int, rows: list[dict], now: datetime) -> None:
    """`rows` are short spans Listener already limited to the owner saying "I got ..."."""
    waiting = db.place_reminders(owner)
    for row in rows:
        said_at = datetime.fromtimestamp(row["at"], UTC)
        if not timedelta() <= now.astimezone(UTC) - said_at <= timedelta(hours=24):
            continue
        said = words(row["text"])
        fuel = is_fuel(row["text"])
        known = [r for r in waiting if _when(r["created_at"]) <= said_at]
        fits = [r for r in known if (fuel and is_fuel(r["text"])) or (words(r["text"]) and words(r["text"]) <= said)]
        # "Lemon cake mix" contains "lemons" but is not lemons. Only the same words are clear.
        exact = [r for r in fits if fuel or words(r["text"]) == said]
        _weigh(db, owner, exact if len(exact) == 1 else fits, "speech", "fuel" if fuel else "errand",
               len(exact) == 1 and not row["review"], f'speech:{row["key"]}')


def fuel(db, settings, owner: int, now: datetime) -> str:
    """An optional private export of fuel purchases: a day, or a time, and nothing else. No
    amounts, merchants or accounts. Anything missing, old or unexpected counts as unavailable."""
    if not settings.fuel_file or settings.context_owner != str(owner):
        return "off"
    try:
        with Path(settings.fuel_file).open("rb") as stream:
            raw = stream.read(16385)
        data = json.loads(raw) if len(raw) <= 16384 else {}
        as_of = datetime.fromisoformat(data["as_of"])
        if not as_of.tzinfo or not timedelta() <= now - as_of <= timedelta(hours=36) or set(data) != {"as_of", "fuel"}:
            raise ValueError
        times = []
        for value in data["fuel"]:
            exact = "T" in value
            at = datetime.fromisoformat(value)
            if exact and not at.tzinfo:
                raise ValueError
            times.append((at if exact else at.replace(tzinfo=now.tzinfo), exact))
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError, OverflowError):
        return "unavailable"
    waiting = [r for r in db.place_reminders(owner) if is_fuel(r["text"])]
    for at, exact in times:
        if not timedelta() <= now - at <= timedelta(days=2):
            continue
        fits, sure = [], exact
        for r in waiting:
            made = _when(r["created_at"]).astimezone(now.tzinfo)
            if at >= made or (not exact and at.date() == made.date()):
                fits.append(r)
                sure = sure or at.date() > made.date()   # the same day could have been before
        _weigh(db, owner, fits, "fuel", "fuel", sure, f"fuel:{at.isoformat()}")
    return "ok"


def checks(db, owner: int, now: datetime) -> dict:
    since = (now.astimezone(UTC) - timedelta(days=UNDO_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    why = {"speech": "You mentioned it to Listener", "fuel": "There was a fuel purchase"}
    return dict(ask=[dict(key=r["key"], title=r["text"], why=why[r["kind"]]) for r in db.evidence(owner)],
                finished=[dict(key=r["key"], title=r["text"]) for r in db.finished_for_you(owner, since)])


def answer(db, owner: int, key: str, do: str, now: datetime) -> str:
    """Yes, not yet, or undo, about a place reminder."""
    if do == "done":
        db.sync_place_reminders(owner, [], [key], 10**6)
        return "ok"
    if do == "wrong":
        db.dismiss_evidence(owner, key)
        return "ok"
    if do == "undo":
        return "ok" if db.reopen_place_reminder(owner, key) else "changed"
    return "changed"
