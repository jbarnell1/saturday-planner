"""SQLite storage. All SQL lives in this file.

Twelve record types from the build spec (idea, plan, stop, blackout date, pass or membership,
setting, equipment, user, proposal event, learned note, conversation, API usage) plus the small
tables that support them. The budget ledger and visit history are derived, not stored twice:
the ledger is summed from plans, and visits are rows written when a plan is marked done (or
seeded with a past date).
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Iterable
from contextlib import contextmanager, suppress
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

MOMENT_TOPIC = "Little moment"

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL,
  role TEXT NOT NULL CHECK (role IN ('planner', 'household')),
  identity TEXT UNIQUE, password_hash TEXT, created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS daily_items (
  id INTEGER PRIMARY KEY AUTOINCREMENT, owner INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  title TEXT NOT NULL, kind TEXT NOT NULL CHECK (kind IN ('Chore', 'Reminder', 'Family')),
  starts TEXT NOT NULL, daily INTEGER NOT NULL DEFAULT 0, done_on TEXT
);
CREATE INDEX IF NOT EXISTS daily_owner ON daily_items(owner, starts);

CREATE TABLE IF NOT EXISTS routines (
  id INTEGER PRIMARY KEY AUTOINCREMENT, owner INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  title TEXT NOT NULL, detail TEXT NOT NULL, starts TEXT NOT NULL, at TEXT NOT NULL, cycle TEXT NOT NULL,
  mine INTEGER NOT NULL, minutes INTEGER NOT NULL, alert INTEGER NOT NULL DEFAULT 0, done_on TEXT,
  UNIQUE(owner, title)
);

CREATE TABLE IF NOT EXISTS towns (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, region TEXT NOT NULL,
  drive INTEGER, lat REAL, lon REAL
);

CREATE TABLE IF NOT EXISTS notebook (
  id INTEGER PRIMARY KEY AUTOINCREMENT, owner INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  person TEXT NOT NULL, topic TEXT NOT NULL, body TEXT NOT NULL, saved TEXT NOT NULL,
  pinned INTEGER NOT NULL, remind TEXT, alert INTEGER NOT NULL, checked INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS notebook_owner ON notebook(owner, remind);

CREATE TABLE IF NOT EXISTS family_time (
  id INTEGER PRIMARY KEY AUTOINCREMENT, owner INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  kind TEXT NOT NULL, title TEXT NOT NULL, day TEXT NOT NULL, at TEXT NOT NULL, until TEXT NOT NULL,
  coverage TEXT NOT NULL, helper TEXT NOT NULL, detail TEXT NOT NULL, alert INTEGER NOT NULL,
  finished INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS family_time_owner ON family_time(owner, day);

CREATE TABLE IF NOT EXISTS place_reminders (
  owner INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, key TEXT NOT NULL,
  place TEXT NOT NULL, text TEXT NOT NULL, created_at TEXT NOT NULL, done_at TEXT,
  heard INTEGER NOT NULL DEFAULT 0, review INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(owner, key)
);

CREATE TABLE IF NOT EXISTS companion_cards (
  owner INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, key TEXT NOT NULL,
  target TEXT NOT NULL, at INTEGER, until INTEGER, made INTEGER NOT NULL,
  state TEXT NOT NULL DEFAULT 'planned' CHECK (state IN ('planned','held','shown','sent','closed')),
  PRIMARY KEY(owner, key)
);
CREATE TABLE IF NOT EXISTS companion_requests (
  owner INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, id TEXT NOT NULL,
  result TEXT NOT NULL, at TEXT NOT NULL, PRIMARY KEY(owner, id)
);
CREATE TABLE IF NOT EXISTS companion_evidence (
  owner INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, seen TEXT NOT NULL,
  key TEXT NOT NULL, kind TEXT NOT NULL, at TEXT NOT NULL, dismissed INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(owner, seen)
);

CREATE TABLE IF NOT EXISTS routine_history (
  owner INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, routine INTEGER NOT NULL,
  day TEXT NOT NULL, minutes INTEGER NOT NULL, PRIMARY KEY(owner, routine, day)
);
CREATE TABLE IF NOT EXISTS departure_checks (
  owner INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  plan INTEGER NOT NULL REFERENCES plans(id) ON DELETE CASCADE,
  step TEXT NOT NULL, PRIMARY KEY(owner, plan, step)
);

CREATE TABLE IF NOT EXISTS ideas (
  id INTEGER PRIMARY KEY, key TEXT UNIQUE, name TEXT NOT NULL, town TEXT NOT NULL DEFAULT '',
  area TEXT NOT NULL DEFAULT '', address TEXT NOT NULL DEFAULT '', drive INTEGER,
  role TEXT NOT NULL DEFAULT 'kids' CHECK (role IN ('kids', 'adults', 'both', 'food')),
  category TEXT NOT NULL DEFAULT '', cost REAL, cost_notes TEXT NOT NULL DEFAULT '',
  equipment TEXT NOT NULL DEFAULT '', equipment_mode TEXT NOT NULL DEFAULT '',
  setting TEXT NOT NULL DEFAULT 'indoor' CHECK (setting IN ('indoor', 'outdoor', 'mixed')),
  months TEXT NOT NULL DEFAULT '', season_start TEXT, season_end TEXT, event_date TEXT,
  hours TEXT, minutes INTEGER NOT NULL DEFAULT 90, url TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'paused', 'retired', 'inbox')),
  source TEXT NOT NULL DEFAULT 'manual' CHECK (source IN ('seed', 'manual', 'discovered')),
  verified_on TEXT, favorite INTEGER NOT NULL DEFAULT 0, notes TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL, created_by INTEGER
);

CREATE TABLE IF NOT EXISTS visits (
  id INTEGER PRIMARY KEY, idea_id INTEGER NOT NULL REFERENCES ideas(id) ON DELETE CASCADE,
  date TEXT NOT NULL, plan_id INTEGER, source TEXT NOT NULL DEFAULT 'plan'
);
CREATE INDEX IF NOT EXISTS visits_idea ON visits(idea_id);

CREATE TABLE IF NOT EXISTS pairings (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, idea_ids TEXT NOT NULL, note TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS equipment (
  id INTEGER PRIMARY KEY, key TEXT NOT NULL UNIQUE, name TEXT NOT NULL, modes TEXT NOT NULL DEFAULT '[]',
  months TEXT NOT NULL DEFAULT '', min_feels_like INTEGER, max_wind INTEGER,
  dry INTEGER NOT NULL DEFAULT 0, no_storms INTEGER NOT NULL DEFAULT 0,
  travels INTEGER NOT NULL DEFAULT 0, owned INTEGER NOT NULL DEFAULT 1,
  packing TEXT NOT NULL DEFAULT '[]', notes TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS passes (
  id INTEGER PRIMARY KEY, key TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'membership' CHECK (kind IN ('membership', 'pass')),
  people TEXT NOT NULL DEFAULT '', start_date TEXT, expiry_date TEXT,
  held INTEGER NOT NULL DEFAULT 1, cost REAL, notes TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS pass_ideas (
  id INTEGER PRIMARY KEY, pass_id INTEGER NOT NULL REFERENCES passes(id) ON DELETE CASCADE,
  idea_id INTEGER NOT NULL REFERENCES ideas(id) ON DELETE CASCADE,
  coverage TEXT NOT NULL DEFAULT 'free' CHECK (coverage IN ('free', 'half', 'price')),
  price REAL, visits_allowed INTEGER, visits_adjust INTEGER NOT NULL DEFAULT 0,
  dates TEXT NOT NULL DEFAULT '[]'
);

CREATE TABLE IF NOT EXISTS blackouts (
  id INTEGER PRIMARY KEY, date TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '',
  effect TEXT NOT NULL CHECK (effect IN ('no_outing', 'no_nap_stretch', 'no_out_of_town'))
);

CREATE TABLE IF NOT EXISTS plans (
  id INTEGER PRIMARY KEY, date TEXT NOT NULL, window TEXT NOT NULL, kind TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN
    ('proposed', 'decided', 'discussed', 'done', 'skipped', 'dismissed', 'backup')),
  leave INTEGER NOT NULL, home INTEGER NOT NULL, home_limit INTEGER NOT NULL,
  est_cost REAL NOT NULL DEFAULT 0, actual_cost REAL,
  out_of_town INTEGER NOT NULL DEFAULT 0, region TEXT NOT NULL DEFAULT '',
  forecast TEXT, weather_flag TEXT, backup_of INTEGER,
  reasons TEXT NOT NULL DEFAULT '[]', flags TEXT NOT NULL DEFAULT '[]', packing TEXT NOT NULL DEFAULT '[]',
  rating_kids INTEGER, rating_adults INTEGER, repeat INTEGER, wrap_note TEXT,
  wildcard INTEGER NOT NULL DEFAULT 0, kids_only INTEGER NOT NULL DEFAULT 0,
  source TEXT NOT NULL DEFAULT 'engine', source_note TEXT NOT NULL DEFAULT '', batch TEXT,
  created_at TEXT NOT NULL, created_by INTEGER, decided_at TEXT, discussed_at TEXT, done_at TEXT
);
CREATE INDEX IF NOT EXISTS plans_date ON plans(date);

CREATE TABLE IF NOT EXISTS stops (
  id INTEGER PRIMARY KEY, plan_id INTEGER NOT NULL REFERENCES plans(id) ON DELETE CASCADE,
  idea_id INTEGER, name TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'kids', ord INTEGER NOT NULL,
  arrive INTEGER NOT NULL, depart INTEGER NOT NULL, cost REAL NOT NULL DEFAULT 0,
  town TEXT NOT NULL DEFAULT '', address TEXT NOT NULL DEFAULT '', setting TEXT NOT NULL DEFAULT 'indoor',
  covered_by TEXT NOT NULL DEFAULT '', pass_id INTEGER, uses_visit INTEGER NOT NULL DEFAULT 0,
  hours_assumed INTEGER NOT NULL DEFAULT 0, hours_confirmed INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS stops_plan ON stops(plan_id);

CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY, batch TEXT NOT NULL, at TEXT NOT NULL, user_id INTEGER,
  kind TEXT NOT NULL, plan_date TEXT NOT NULL, day_type TEXT NOT NULL DEFAULT '',
  forecast TEXT, budget_left REAL, plan_id INTEGER, idea_ids TEXT NOT NULL DEFAULT '[]',
  summary TEXT NOT NULL DEFAULT '', attrs TEXT NOT NULL DEFAULT '{}',
  outcome TEXT NOT NULL DEFAULT 'shown', reason TEXT, wildcard INTEGER NOT NULL DEFAULT 0,
  source TEXT NOT NULL DEFAULT 'engine', outcome_at TEXT
);
CREATE INDEX IF NOT EXISTS events_plan ON events(plan_id);

CREATE TABLE IF NOT EXISTS notes (
  id INTEGER PRIMARY KEY, text TEXT NOT NULL, key TEXT, effect TEXT,
  evidence_count INTEGER NOT NULL DEFAULT 0, evidence TEXT NOT NULL DEFAULT '[]',
  first_seen TEXT, last_seen TEXT,
  status TEXT NOT NULL DEFAULT 'tentative' CHECK (status IN ('tentative', 'active', 'pinned', 'deleted')),
  edited_by TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, deleted_at TEXT, path TEXT
);
CREATE TABLE IF NOT EXISTS note_changes (
  id INTEGER PRIMARY KEY, note_id INTEGER NOT NULL, at TEXT NOT NULL, who TEXT NOT NULL,
  action TEXT NOT NULL, before TEXT, after TEXT, undone INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS conversations (
  id INTEGER PRIMARY KEY, ref TEXT NOT NULL, user_id INTEGER, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY, conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
  at TEXT NOT NULL, role TEXT NOT NULL, text TEXT NOT NULL DEFAULT '',
  tool_calls TEXT NOT NULL DEFAULT '[]', user_id INTEGER
);

CREATE TABLE IF NOT EXISTS api_usage (
  id INTEGER PRIMARY KEY, at TEXT NOT NULL, job TEXT NOT NULL, model TEXT NOT NULL,
  input_tokens INTEGER NOT NULL DEFAULT 0, output_tokens INTEGER NOT NULL DEFAULT 0,
  cache_read INTEGER NOT NULL DEFAULT 0, cache_write INTEGER NOT NULL DEFAULT 0,
  searches INTEGER NOT NULL DEFAULT 0, cost REAL NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS forecasts (key TEXT PRIMARY KEY, fetched_at TEXT NOT NULL, data TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS job_runs (
  id INTEGER PRIMARY KEY, job TEXT NOT NULL, slot TEXT NOT NULL, ran_at TEXT NOT NULL,
  status TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '', UNIQUE (job, slot)
);

CREATE TABLE IF NOT EXISTS notifications (
  id INTEGER PRIMARY KEY, at TEXT NOT NULL, kind TEXT NOT NULL, dedupe TEXT UNIQUE,
  title TEXT NOT NULL, body TEXT NOT NULL DEFAULT '', url TEXT NOT NULL DEFAULT '',
  sent INTEGER NOT NULL DEFAULT 0, read_at TEXT
);
"""

JSON_COLUMNS = {
    "hours", "modes", "packing", "dates", "forecast", "reasons", "flags", "idea_ids", "attrs",
    "effect", "evidence", "tool_calls", "target", "before", "after", "data", "places",
}
# Columns added after 0.1.0. Applied to old and new databases alike, so nothing needs migrating by hand.
MIGRATIONS = [
    ("ideas", "place_id", "TEXT"),            # the Google Maps place this idea is, once matched
    ("ideas", "places", "TEXT"),              # a short-lived cache of what Places said (hours, address)
    ("ideas", "cost_source", "TEXT NOT NULL DEFAULT ''"),
    ("ideas", "cost_checked_on", "TEXT"),
    ("stops", "confirmed_by", "TEXT NOT NULL DEFAULT ''"),
    ("stops", "hours_note", "TEXT NOT NULL DEFAULT ''"),
    ("towns", "drive_source", "TEXT NOT NULL DEFAULT ''"),   # "person" once someone typed it
    ("place_reminders", "heard", "INTEGER NOT NULL DEFAULT 0"),    # spoken to Listener
    ("place_reminders", "review", "INTEGER NOT NULL DEFAULT 0"),   # waiting for a quiet yes or no
    ("place_reminders", "done_by", "TEXT NOT NULL DEFAULT ''"),    # "evidence" when a rule finished it
]
IDEA_FIELDS = [
    "key", "name", "town", "area", "address", "drive", "role", "category", "cost", "cost_notes",
    "equipment", "equipment_mode", "setting", "months", "season_start", "season_end", "event_date",
    "hours", "minutes", "url", "status", "source", "verified_on", "favorite", "notes",
    "place_id", "places", "cost_source", "cost_checked_on",
]


_clock = None


def set_clock(clock) -> None:
    """Timestamps follow the app's clock, so a pinned clock (the demo, the tests) stays consistent."""
    global _clock
    _clock = clock


def now() -> str:
    moment = _clock() if _clock else datetime.now(UTC)
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60] or "idea"


def _decode(row: sqlite3.Row) -> dict[str, Any]:
    out = dict(row)
    for key in out.keys() & JSON_COLUMNS:
        if isinstance(out[key], str):
            with suppress(ValueError):
                out[key] = json.loads(out[key])
    return out


def _encode(value: Any) -> Any:
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, sort_keys=True)
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value


class DB:
    def __init__(self, path: Path | str):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._memory = sqlite3.connect(":memory:", check_same_thread=False) if self.path == ":memory:" else None
        with self.conn() as c:
            c.executescript(SCHEMA)
            for table, column, ddl in MIGRATIONS:
                have = {row[1] for row in c.execute(f"PRAGMA table_info({table})")}
                if column not in have:
                    c.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")

    @contextmanager
    def conn(self):
        if self._memory is not None:
            c = self._memory
            c.row_factory = sqlite3.Row
            yield c
            c.commit()
            return
        c = sqlite3.connect(self.path, timeout=15)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys = ON")
        c.execute("PRAGMA journal_mode = WAL")
        try:
            yield c
            c.commit()
        finally:
            c.close()

    # --- plumbing -----------------------------------------------------------------------------

    def all(self, sql: str, params: Iterable = ()) -> list[dict]:
        with self.conn() as c:
            return [_decode(r) for r in c.execute(sql, tuple(_encode(p) for p in params))]

    def one(self, sql: str, params: Iterable = ()) -> dict | None:
        rows = self.all(sql, params)
        return rows[0] if rows else None

    def value(self, sql: str, params: Iterable = (), default: Any = None) -> Any:
        with self.conn() as c:
            row = c.execute(sql, tuple(_encode(p) for p in params)).fetchone()
        return default if row is None or row[0] is None else row[0]

    def run(self, sql: str, params: Iterable = ()) -> int:
        with self.conn() as c:
            cur = c.execute(sql, tuple(_encode(p) for p in params))
            return cur.lastrowid if sql.lstrip().upper().startswith("INSERT") else cur.rowcount

    def insert(self, table: str, **fields: Any) -> int:
        cols = ", ".join(fields)
        marks = ", ".join("?" for _ in fields)
        return self.run(f"INSERT INTO {table} ({cols}) VALUES ({marks})", fields.values())

    def update(self, table: str, id: int, **fields: Any) -> None:
        if not fields:
            return
        sets = ", ".join(f"{k} = ?" for k in fields)
        self.run(f"UPDATE {table} SET {sets} WHERE id = ?", [*fields.values(), id])

    # --- meta and settings --------------------------------------------------------------------

    def meta(self, key: str, default: str | None = None) -> str | None:
        return self.value("SELECT value FROM meta WHERE key = ?", [key], default)

    def set_meta(self, key: str, value: str) -> None:
        self.run("INSERT INTO meta (key, value) VALUES (?, ?) "
                 "ON CONFLICT(key) DO UPDATE SET value = excluded.value", [key, value])

    def settings(self) -> dict[str, Any]:
        return {r["key"]: json.loads(r["value"]) for r in self.all("SELECT key, value FROM settings")}

    def set_setting(self, key: str, value: Any) -> None:
        self.run("INSERT INTO settings (key, value) VALUES (?, ?) "
                 "ON CONFLICT(key) DO UPDATE SET value = excluded.value", [key, json.dumps(value)])

    def clear_setting(self, key: str) -> None:
        self.run("DELETE FROM settings WHERE key = ?", [key])

    # --- users --------------------------------------------------------------------------------

    def users(self) -> list[dict]:
        return self.all("SELECT * FROM users ORDER BY role DESC, name")

    def user(self, id: int) -> dict | None:
        return self.one("SELECT * FROM users WHERE id = ?", [id])

    def user_by_identity(self, identity: str) -> dict | None:
        return self.one("SELECT * FROM users WHERE lower(identity) = lower(?)", [identity])

    def upsert_user(self, name: str, role: str, identity: str | None, password_hash: str | None = None) -> int:
        found = self.user_by_identity(identity) if identity else None
        if found:
            self.update("users", found["id"], name=name, role=role,
                        **({"password_hash": password_hash} if password_hash else {}))
            return found["id"]
        return self.insert("users", name=name, role=role, identity=identity,
                           password_hash=password_hash, created_at=now())

    # --- Today. Kept separate from learned notes and planner conversations. ---------------------

    def daily_items(self, owner: int, day: date) -> list[dict]:
        return self.all("SELECT * FROM daily_items WHERE owner = ? AND (daily OR done_on IS NULL OR done_on = ?) "
                        "ORDER BY starts, id", [owner, day.isoformat()])

    def add_daily_item(self, owner: int, title: str, kind: str, starts: date, daily: bool = False) -> int:
        return self.insert("daily_items", owner=owner, title=title, kind=kind, starts=starts.isoformat(),
                           daily=int(daily))

    def revise_daily_item(self, owner: int, item: int, day: date, title: str, starts: date) -> int:
        return self.run("UPDATE daily_items SET title = ?, starts = ? WHERE owner = ? AND id = ? "
                        "AND (done_on IS NULL OR (daily AND done_on < ?))", [title, starts, owner, item, day])

    def change_daily_item(self, owner: int, item: int, day: date, action: str) -> int:
        key = [owner, item]
        if action == "remove":
            return self.run("DELETE FROM daily_items WHERE owner = ? AND id = ?", key)
        if action == "undo":
            return self.run("UPDATE daily_items SET done_on = NULL WHERE owner = ? AND id = ? AND done_on = ?",
                            [*key, day.isoformat()])
        if action == "done":
            return self.run("UPDATE daily_items SET done_on = ? WHERE owner = ? AND id = ? AND starts <= ? "
                            "AND (daily OR done_on IS NULL)", [day.isoformat(), *key, day.isoformat()])
        return 0

    def routines(self, owner: int) -> list[dict]:
        return self.all("SELECT * FROM routines WHERE owner = ? ORDER BY at, id", [owner])

    def place_reminders(self, owner: int) -> list[dict]:
        return self.all("SELECT * FROM place_reminders WHERE owner=? AND done_at IS NULL AND review=0 "
                        "ORDER BY created_at, rowid", [owner])

    def place_checks(self, owner: int, since: str) -> list[dict]:
        return self.all("SELECT * FROM place_reminders WHERE owner=? AND done_at IS NULL AND review=1 "
                        "AND created_at>=? ORDER BY created_at DESC, rowid DESC LIMIT 20", [owner, since])

    def keep_place_check(self, owner: int, key: str) -> bool:
        return bool(self.run("UPDATE place_reminders SET review=0 WHERE owner=? AND key=? AND review=1 "
                             "AND done_at IS NULL", [owner, key]))

    def hear_place_reminders(self, owner: int, rows: list[dict], day: str, recent: str, daily: int,
                             limit: int) -> int:
        """Add what was spoken, once. The same words for the same place are not repeated while
        open or just after finishing, and only a few a day skip the check."""
        added = 0
        with self.conn() as c:
            if not c.execute("SELECT 1 FROM users WHERE id=? AND role='planner'", [owner]).fetchone():
                return 0
            for r in rows:
                known = c.execute("SELECT place, text FROM place_reminders WHERE owner=? AND "
                                  "(key=? OR done_at IS NULL OR done_at>=?)", [owner, r["key"], recent]).fetchall()
                same = [r["place"].casefold(), r["text"].casefold()]
                if (len(known) >= limit or any([k[0].casefold(), k[1].casefold()] == same for k in known)
                        or c.execute("SELECT 1 FROM place_reminders WHERE owner=? AND key=?",
                                     [owner, r["key"]]).fetchone()):
                    continue
                today = c.execute("SELECT count(*) FROM place_reminders WHERE owner=? AND heard=1 AND review=0 "
                                  "AND created_at>=?", [owner, day]).fetchone()[0]
                c.execute("INSERT INTO place_reminders(owner,key,place,text,created_at,heard,review) "
                          "VALUES (?,?,?,?,?,1,?)",
                          [owner, r["key"], r["place"], r["text"], now(), int(r["review"] or today >= daily)])
                added += 1
        return added

    def sync_place_reminders(self, owner: int, add: list[dict], done: list[str], limit: int) -> bool:
        """All of it or none of it. A key seen before is left as it is, finished ones included."""
        with self.conn() as c:
            fresh = {r["key"] for r in add} - set(done) - {
                r[0] for r in c.execute("SELECT key FROM place_reminders WHERE owner=?", [owner])}
            waiting = {r[0] for r in c.execute(
                "SELECT key FROM place_reminders WHERE owner=? AND done_at IS NULL AND review=0", [owner])}
            if fresh and len((waiting - set(done)) | fresh) > limit:
                return False
            c.executemany("INSERT OR IGNORE INTO place_reminders(owner,key,place,text,created_at) VALUES (?,?,?,?,?)",
                          [(owner, r["key"], r["place"], r["text"], now()) for r in add])
            c.executemany("UPDATE place_reminders SET done_at=? WHERE owner=? AND key=? AND done_at IS NULL",
                          [(now(), owner, key) for key in done])
        return True

    # --- the phone companion ------------------------------------------------------------------

    def plan_cards(self, owner: int, refs: dict[str, tuple], stamp: float) -> dict[str, str]:
        """Record what the phone may show and return each card's state. A card that has dropped
        out of the plan is let go, so ntfy or a later plan can still pick it up."""
        with self.conn() as c:
            c.executemany("INSERT INTO companion_cards(owner,key,target,at,until,made) VALUES (?,?,?,?,?,?) "
                          "ON CONFLICT(owner,key) DO UPDATE SET target=excluded.target, at=excluded.at, "
                          "until=excluded.until",
                          [(owner, k, json.dumps(ref), at, until, int(stamp)) for k, (ref, at, until) in refs.items()])
            rows = c.execute("SELECT key, state FROM companion_cards WHERE owner=?", [owner]).fetchall()
            c.executemany("UPDATE companion_cards SET state='planned' WHERE owner=? AND key=? AND state='held' "
                          "AND until>?", [(owner, r["key"], stamp) for r in rows if r["key"] not in refs])
            c.execute("DELETE FROM companion_cards WHERE owner=? AND made<? AND state<>'held'",
                      [owner, int(stamp) - 30 * 86400])
        return {r["key"]: r["state"] for r in rows}

    def card(self, owner: int, key: str) -> dict | None:
        return self.one("SELECT * FROM companion_cards WHERE owner=? AND key=?", [owner, key])

    def hold_cards(self, owner: int, keys: list[str], stamp: float) -> None:
        with self.conn() as c:
            c.executemany("UPDATE companion_cards SET state='held' WHERE owner=? AND key=? AND state='planned' "
                          "AND at IS NOT NULL AND until>?", [(owner, k, stamp) for k in keys])

    def shown_cards(self, owner: int, keys: list[str]) -> None:
        with self.conn() as c:
            c.executemany("UPDATE companion_cards SET state='shown' WHERE owner=? AND key=? AND state='held'",
                          [(owner, k) for k in keys])

    def release_cards(self, owner: int, stamp: float) -> None:
        """Hand future cards back. One already due keeps its place in the queue for the fallback."""
        self.run("UPDATE companion_cards SET state='planned' WHERE owner=? AND state='held' AND at>?", [owner, stamp])

    def close_card(self, owner: int, key: str, reopen: bool = False) -> None:
        self.run("UPDATE companion_cards SET state=? WHERE owner=? AND key=?",
                 ["planned" if reopen else "closed", owner, key])

    def claim_card(self, owner: int, key: str, target: dict, stamp: float) -> bool:
        """True when ntfy may send this one, decided and recorded in one step."""
        with self.conn() as c:
            c.execute("INSERT OR IGNORE INTO companion_cards(owner,key,target,made) VALUES (?,?,?,?)",
                      [owner, key, json.dumps(target), int(stamp)])
            return bool(c.execute("UPDATE companion_cards SET state='sent' WHERE owner=? AND key=? "
                                  "AND state='planned'", [owner, key]).rowcount)

    def lapsed_cards(self, stamp: float) -> list[dict]:
        """Held past their time with no word from the phone. Each is returned only once."""
        rows = self.all("SELECT owner, key, target, until FROM companion_cards "
                        "WHERE state='held' AND until<=?", [stamp])
        return [r for r in rows if self.run("UPDATE companion_cards SET state='sent' WHERE owner=? AND key=? "
                                            "AND state='held'", [r["owner"], r["key"]])]

    def request_result(self, owner: int, id: str) -> str | None:
        return self.value("SELECT result FROM companion_requests WHERE owner=? AND id=?", [owner, id])

    def record_request(self, owner: int, id: str, result: str) -> None:
        self.run("INSERT OR IGNORE INTO companion_requests VALUES (?,?,?,?)", [owner, id, result, now()])

    def remember(self, owner: int, id: str, table: str, row: dict) -> None:
        """Save a quick note once, together with the proof that it was saved."""
        assert table in ("notebook", "daily_items")
        with self.conn() as c:
            if c.execute("INSERT OR IGNORE INTO companion_requests VALUES (?,?,?,?)",
                         [owner, id, "ok", now()]).rowcount:
                row = dict(row, owner=owner)
                c.execute(f"INSERT INTO {table} ({', '.join(row)}) VALUES ({', '.join('?' for _ in row)})",
                          tuple(_encode(v) for v in row.values()))

    def finish_routine_day(self, owner: int, item: int, day: date, done: bool) -> None:
        """A late button press for yesterday counts for yesterday and leaves today alone."""
        newer = self.value("SELECT done_on FROM routines WHERE owner=? AND id=?", [owner, item])
        if newer and newer > str(day):
            return
        self.mark_routine(owner, item, day, done)

    def add_evidence(self, owner: int, key: str, kind: str, seen: str, finish: bool) -> None:
        """One observation counts once, including after it was dismissed or undone."""
        with self.conn() as c:
            if c.execute("INSERT OR IGNORE INTO companion_evidence(owner,seen,key,kind,at) VALUES (?,?,?,?,?)",
                         [owner, seen, key, kind, now()]).rowcount and finish:
                c.execute("UPDATE place_reminders SET done_at=?, done_by='evidence' WHERE owner=? AND key=? "
                          "AND done_at IS NULL", [now(), owner, key])

    def evidence(self, owner: int) -> list[dict]:
        return self.all("SELECT p.key, p.text, min(e.kind) AS kind FROM companion_evidence e "
                        "JOIN place_reminders p ON p.owner=e.owner AND p.key=e.key "
                        "WHERE e.owner=? AND NOT e.dismissed AND p.done_at IS NULL AND p.review=0 "
                        "GROUP BY p.key ORDER BY min(e.at) LIMIT 5", [owner])

    def dismiss_evidence(self, owner: int, key: str) -> None:
        self.run("UPDATE companion_evidence SET dismissed=1 WHERE owner=? AND key=?", [owner, key])

    def finished_for_you(self, owner: int, since: str) -> list[dict]:
        return self.all("SELECT key, text FROM place_reminders WHERE owner=? AND done_by='evidence' "
                        "AND done_at>=? ORDER BY done_at DESC LIMIT 10", [owner, since])

    def reopen_place_reminder(self, owner: int, key: str) -> bool:
        """Undo is only for what a rule finished. A person's own tap stays final."""
        self.dismiss_evidence(owner, key)
        return bool(self.run("UPDATE place_reminders SET done_at=NULL, done_by='' WHERE owner=? AND key=? "
                             "AND done_by='evidence'", [owner, key]))

    def import_routines(self, owner: int, rows: list[dict]) -> int:
        with self.conn() as c:
            return c.executemany(
                "INSERT INTO routines(owner,title,detail,starts,at,cycle,mine,minutes) "
                "VALUES (:owner,:title,:detail,:starts,:at,:cycle,:mine,:minutes) "
                "ON CONFLICT(owner,title) DO NOTHING", [dict(r, owner=owner) for r in rows]
            ).rowcount

    def edit_routine(self, owner: int, item: int, row: dict, alert: bool) -> bool:
        try:
            if not item:
                return bool(self.insert("routines", owner=owner, alert=alert, **row))
            return bool(self.run(
                "UPDATE routines SET title=?,detail=?,starts=?,at=?,cycle=?,mine=?,minutes=?,alert=? "
                "WHERE owner=? AND id=?",
                [row[k] for k in ("title", "detail", "starts", "at", "cycle", "mine", "minutes")]
                + [alert, owner, item]))
        except sqlite3.IntegrityError:
            return False

    def remove_routine(self, owner: int, item: int) -> None:
        self.run("DELETE FROM routines WHERE owner=? AND id=?", [owner, item])

    def mark_routine(self, owner: int, item: int, day: date, done: bool) -> None:
        with self.conn() as c:
            c.execute("UPDATE routines SET done_on=? WHERE owner=? AND id=? AND mine=1",
                      [day.isoformat() if done else None, owner, item])
            if done:
                c.execute("INSERT OR IGNORE INTO routine_history SELECT owner,id,?,minutes FROM routines "
                          "WHERE owner=? AND id=? AND mine=1", [day.isoformat(), owner, item])
            else:
                c.execute("DELETE FROM routine_history WHERE owner=? AND routine=? AND day=?",
                          [owner, item, day.isoformat()])

    def completed_effort(self, owner: int, start: date, end: date) -> int:
        return self.value("SELECT sum(minutes) FROM routine_history WHERE owner=? AND day BETWEEN ? AND ?",
                          [owner, start, end], 0)

    def notebook(self, owner: int) -> list[dict]:
        return self.all("SELECT * FROM notebook WHERE owner=? ORDER BY pinned DESC, saved DESC, id DESC", [owner])

    def entry(self, owner: int, item: int) -> dict | None:
        return self.one("SELECT * FROM notebook WHERE owner=? AND id=?", [owner, item])

    def save_entry(self, owner: int, item: int, row: dict) -> int:
        if not item:
            return self.insert("notebook", owner=owner, **row)
        # Keep the original date and never change collections from a stale edit form.
        if row["topic"] == MOMENT_TOPIC:
            changed = self.run(
                "UPDATE notebook SET person=?, body=? WHERE id=? AND owner=? AND topic=?",
                [row["person"], row["body"], item, owner, MOMENT_TOPIC])
            return item if changed else 0
        changed = self.run(
            "UPDATE notebook SET person=?, topic=?, body=?, saved=?, pinned=?, alert=?, "
            "checked=CASE WHEN remind IS ? THEN checked ELSE 0 END, remind=? WHERE id=? AND owner=? AND topic<>?",
            [row[k] for k in ("person", "topic", "body", "saved", "pinned", "alert", "remind", "remind")]
            + [item, owner, MOMENT_TOPIC])
        return item if changed else 0

    def move_moment(self, owner: int, item: int, to_moments: bool) -> bool:
        old, new = ("Remember", MOMENT_TOPIC) if to_moments else (MOMENT_TOPIC, "Remember")
        return bool(self.run(
            "UPDATE notebook SET topic=? WHERE id=? AND owner=? AND topic=? "
            "AND remind IS NULL AND NOT pinned AND NOT alert",
            [new, item, owner, old]))

    def entry_action(self, owner: int, item: int, action: str, remind: str | None = None) -> None:
        if action == "delete":
            self.run("DELETE FROM notebook WHERE id=? AND owner=?", [item, owner])
        elif action == "snooze":
            self.run("UPDATE notebook SET checked=0, remind=? WHERE id=? AND owner=? AND topic<>?",
                     [remind, item, owner, MOMENT_TOPIC])
        elif action == "pin":
            self.run("UPDATE notebook SET pinned=1-pinned WHERE id=? AND owner=? AND topic<>?",
                     [item, owner, MOMENT_TOPIC])
        elif action in ("done", "undo"):
            self.run("UPDATE notebook SET checked=? WHERE id=? AND owner=?", [action == "done", item, owner])

    def family_time(self, owner: int, first: date, last: date) -> list[dict]:
        return self.all("SELECT * FROM family_time WHERE owner=? AND day BETWEEN ? AND ? ORDER BY day, at",
                        [owner, first, last])

    def block(self, owner: int, item: int) -> dict | None:
        return self.one("SELECT * FROM family_time WHERE owner=? AND id=?", [owner, item])

    def book_time(self, owner: int, item: int, rows: list[dict]) -> bool:
        """A series is all or nothing. Each occurrence can then be changed independently."""
        with self.conn() as c:
            c.execute("BEGIN IMMEDIATE")
            for row in rows:
                if c.execute("SELECT 1 FROM family_time WHERE owner=? AND id!=? AND day=? AND at<? AND until>?",
                             [owner, item, row["day"], row["until"], row["at"]]).fetchone():
                    return False
            if item:
                return bool(c.execute("UPDATE family_time SET kind=:kind,title=:title,day=:day,at=:at,until=:until,"
                                      "coverage=:coverage,helper=:helper,detail=:detail,alert=:alert,finished=0 "
                                      "WHERE id=:item AND owner=:owner",
                                      dict(rows[0], owner=owner, item=item)).rowcount)
            c.executemany("INSERT INTO family_time(owner,kind,title,day,at,until,coverage,helper,detail,alert) "
                          "VALUES (:owner,:kind,:title,:day,:at,:until,:coverage,:helper,:detail,:alert)",
                          [dict(row, owner=owner) for row in rows])
            return True

    def time_action(self, owner: int, item: int, action: str) -> None:
        if action == "delete":
            self.run("DELETE FROM family_time WHERE owner=? AND id=?", [owner, item])
        elif action in ("done", "undo"):
            self.run("UPDATE family_time SET finished=? WHERE owner=? AND id=?", [action == "done", owner, item])
        elif action == "confirm":
            self.run("UPDATE family_time SET coverage='Confirmed' WHERE owner=? AND id=? AND coverage='Needed'",
                     [owner, item])

    def personal_alerts(self, day: date, earliest: str, latest: str) -> list[dict]:
        return self.all(
            "SELECT n.owner, substr(remind,12,5) AS at FROM notebook n JOIN users u ON n.owner=u.id "
            "WHERE u.role='planner' AND n.alert=1 AND n.checked=0 AND remind BETWEEN ? AND ? "
            "UNION SELECT f.owner, f.at FROM family_time f JOIN users u ON f.owner=u.id WHERE u.role='planner' "
            "AND f.alert=1 AND f.finished=0 AND f.day=? AND f.at BETWEEN ? AND ?",
            [f"{day}T{earliest}", f"{day}T{latest}", day, earliest, latest])

    def packed(self, owner: int, plan: int) -> set[str]:
        return {r["step"] for r in self.all("SELECT step FROM departure_checks WHERE owner=? AND plan=?",
                                            [owner, plan])}

    def pack(self, owner: int, plan: int, step: str, done: bool) -> None:
        if done:
            self.run("INSERT OR IGNORE INTO departure_checks VALUES (?,?,?)", [owner, plan, step])
        else:
            self.run("DELETE FROM departure_checks WHERE owner=? AND plan=? AND step=?", [owner, plan, step])

    def routine_alerts(self, day: date, earliest: str, latest: str) -> list[dict]:
        return self.all("SELECT DISTINCT owner, starts, cycle, at FROM routines JOIN users ON owner=users.id "
                        "WHERE users.role='planner' AND mine=1 AND alert=1 AND done_on IS NOT ? AND at BETWEEN ? AND ?",
                        [day, earliest, latest])

    # --- towns --------------------------------------------------------------------------------

    def towns(self) -> list[dict]:
        return self.all("SELECT * FROM towns ORDER BY drive IS NULL, drive, name")

    def town(self, name: str) -> dict | None:
        return self.one("SELECT * FROM towns WHERE lower(name) = lower(?)", [name])

    def upsert_town(self, name: str, region: str | None = None, drive: int | None = None,
                    lat: float | None = None, lon: float | None = None, drive_source: str | None = None) -> None:
        found = self.town(name)
        if found:
            fields = {k: v for k, v in {"region": region, "drive": drive, "lat": lat, "lon": lon,
                                        "drive_source": drive_source}.items() if v is not None}
            self.update("towns", found["id"], **fields)
        else:
            self.insert("towns", name=name, region=region or name, drive=drive, lat=lat, lon=lon,
                        drive_source=drive_source or "")

    # --- ideas --------------------------------------------------------------------------------

    def ideas(self, statuses: Iterable[str] | None = None) -> list[dict]:
        sql = ("SELECT i.*, t.region AS region, COALESCE(i.drive, t.drive) AS drive_minutes, "
               "(SELECT MAX(date) FROM visits v WHERE v.idea_id = i.id) AS last_visit, "
               "(SELECT COUNT(*) FROM visits v WHERE v.idea_id = i.id) AS visit_count "
               "FROM ideas i LEFT JOIN towns t ON lower(t.name) = lower(i.town)")
        params: list = []
        if statuses is not None:
            statuses = list(statuses)
            sql += f" WHERE i.status IN ({', '.join('?' for _ in statuses)})"
            params = statuses
        return self.all(sql + " ORDER BY i.town, i.name", params)

    def idea(self, id: int) -> dict | None:
        rows = self.all(
            "SELECT i.*, t.region AS region, COALESCE(i.drive, t.drive) AS drive_minutes, "
            "(SELECT MAX(date) FROM visits v WHERE v.idea_id = i.id) AS last_visit, "
            "(SELECT COUNT(*) FROM visits v WHERE v.idea_id = i.id) AS visit_count "
            "FROM ideas i LEFT JOIN towns t ON lower(t.name) = lower(i.town) WHERE i.id = ?", [id])
        return rows[0] if rows else None

    def idea_by_key(self, key: str) -> dict | None:
        return self.one("SELECT * FROM ideas WHERE key = ?", [key])

    def unique_idea_key(self, name: str) -> str:
        base = slug(name)
        key, n = base, 2
        while self.idea_by_key(key):
            key, n = f"{base}-{n}", n + 1
        return key

    def add_idea(self, **fields: Any) -> int:
        fields = {k: v for k, v in fields.items() if k in IDEA_FIELDS or k == "created_by"}
        fields.setdefault("key", self.unique_idea_key(fields["name"]))
        fields.setdefault("created_at", now())
        if fields.get("town") and not self.town(fields["town"]):
            self.upsert_town(fields["town"])
        return self.insert("ideas", **fields)

    def update_idea(self, id: int, **fields: Any) -> None:
        fields = {k: v for k, v in fields.items() if k in IDEA_FIELDS}
        if fields.get("town") and not self.town(fields["town"]):
            self.upsert_town(fields["town"])
        self.update("ideas", id, **fields)

    def visits(self) -> list[dict]:
        return self.all("SELECT * FROM visits ORDER BY date")

    def idea_visits(self, idea_id: int) -> list[dict]:
        return self.all("SELECT * FROM visits WHERE idea_id = ? ORDER BY date DESC", [idea_id])

    def add_visit(self, idea_id: int, day: str, plan_id: int | None = None, source: str = "plan") -> None:
        exists = self.value("SELECT 1 FROM visits WHERE idea_id = ? AND date = ?", [idea_id, day])
        if not exists:
            self.insert("visits", idea_id=idea_id, date=day, plan_id=plan_id, source=source)

    def pairings(self) -> list[dict]:
        return self.all("SELECT * FROM pairings ORDER BY name")

    # --- equipment, passes, blackouts ---------------------------------------------------------

    def equipment(self) -> list[dict]:
        return self.all("SELECT * FROM equipment ORDER BY name")

    def passes(self) -> list[dict]:
        return self.all("SELECT * FROM passes ORDER BY held DESC, name")

    def pass_ideas(self) -> list[dict]:
        return self.all(
            "SELECT pi.*, p.name AS pass_name, p.key AS pass_key, p.held, p.start_date, p.expiry_date, "
            "p.kind, i.name AS idea_name, "
            "(SELECT COUNT(*) FROM stops s JOIN plans pl ON pl.id = s.plan_id "
            "  WHERE s.pass_id = pi.pass_id AND s.idea_id = pi.idea_id AND pl.status = 'done' "
            "  AND (p.start_date IS NULL OR pl.date >= p.start_date)) AS visits_logged "
            "FROM pass_ideas pi JOIN passes p ON p.id = pi.pass_id JOIN ideas i ON i.id = pi.idea_id "
            "ORDER BY p.name, i.name")

    def blackouts(self, start: str | None = None) -> list[dict]:
        if start:
            return self.all("SELECT * FROM blackouts WHERE date >= ? ORDER BY date", [start])
        return self.all("SELECT * FROM blackouts ORDER BY date")

    # --- plans --------------------------------------------------------------------------------

    def plan(self, id: int) -> dict | None:
        plan = self.one("SELECT * FROM plans WHERE id = ?", [id])
        if plan:
            plan["stops"] = self.all("SELECT * FROM stops WHERE plan_id = ? ORDER BY ord", [id])
        return plan

    def plans(self, where: str = "1 = 1", params: Iterable = (), order: str = "date, id") -> list[dict]:
        plans = self.all(f"SELECT * FROM plans WHERE {where} ORDER BY {order}", params)
        if not plans:
            return []
        ids = [p["id"] for p in plans]
        stops = self.all(f"SELECT * FROM stops WHERE plan_id IN ({', '.join('?' for _ in ids)}) "
                         "ORDER BY plan_id, ord", ids)
        by_plan: dict[int, list] = {}
        for stop in stops:
            by_plan.setdefault(stop["plan_id"], []).append(stop)
        for plan in plans:
            plan["stops"] = by_plan.get(plan["id"], [])
        return plans

    def plans_on(self, day: str, statuses: Iterable[str] | None = None) -> list[dict]:
        if statuses is None:
            return self.plans("date = ?", [day])
        statuses = list(statuses)
        marks = ", ".join("?" for _ in statuses)
        return self.plans(f"date = ? AND status IN ({marks})", [day, *statuses])

    def committed_plans(self) -> list[dict]:
        return self.plans("status IN ('decided', 'discussed', 'done')")

    def add_plan(self, stops: list[dict], **fields: Any) -> int:
        fields.setdefault("created_at", now())
        with self.conn() as c:
            cols = ", ".join(fields)
            marks = ", ".join("?" for _ in fields)
            plan_id = c.execute(f"INSERT INTO plans ({cols}) VALUES ({marks})",
                                tuple(_encode(v) for v in fields.values())).lastrowid
            for order, stop in enumerate(stops):
                stop = {**stop, "plan_id": plan_id, "ord": order}
                cols = ", ".join(stop)
                marks = ", ".join("?" for _ in stop)
                c.execute(f"INSERT INTO stops ({cols}) VALUES ({marks})",
                          tuple(_encode(v) for v in stop.values()))
        return plan_id

    def delete_plan(self, id: int) -> None:
        self.run("DELETE FROM stops WHERE plan_id = ?", [id])
        self.run("DELETE FROM plans WHERE id = ? OR backup_of = ?", [id, id])

    # --- events -------------------------------------------------------------------------------

    def add_event(self, **fields: Any) -> int:
        fields.setdefault("at", now())
        return self.insert("events", **fields)

    def events(self, since: str | None = None) -> list[dict]:
        if since:
            return self.all("SELECT * FROM events WHERE at >= ? ORDER BY id", [since])
        return self.all("SELECT * FROM events ORDER BY id")

    def set_outcome(self, plan_id: int, outcome: str, reason: str | None = None) -> None:
        self.run("UPDATE events SET outcome = ?, reason = COALESCE(?, reason), outcome_at = ? "
                 "WHERE plan_id = ?", [outcome, reason, now(), plan_id])

    def options_shown(self) -> int:
        return int(self.value("SELECT COUNT(*) FROM events WHERE kind IN ('weekly', 'plan_day', 'reroll')",
                              default=0))

    # --- learned notes ------------------------------------------------------------------------

    def notes(self, include_deleted: bool = False) -> list[dict]:
        where = "" if include_deleted else "WHERE status != 'deleted'"
        return self.all(f"SELECT * FROM notes {where} ORDER BY status = 'pinned' DESC, "
                        "status = 'active' DESC, last_seen DESC, id DESC")

    def note(self, id: int) -> dict | None:
        return self.one("SELECT * FROM notes WHERE id = ?", [id])

    def note_changes(self, limit: int = 100) -> list[dict]:
        return self.all("SELECT * FROM note_changes ORDER BY id DESC LIMIT ?", [limit])

    # --- conversations ------------------------------------------------------------------------

    def conversation(self, ref: str, user_id: int | None) -> int:
        found = self.value("SELECT id FROM conversations WHERE ref = ?", [ref])
        return found or self.insert("conversations", ref=ref, user_id=user_id, created_at=now())

    def messages(self, conversation_id: int) -> list[dict]:
        return self.all("SELECT * FROM messages WHERE conversation_id = ? ORDER BY id", [conversation_id])

    def add_message(self, conversation_id: int, role: str, text: str, tool_calls: list | None = None,
                    user_id: int | None = None) -> int:
        return self.insert("messages", conversation_id=conversation_id, at=now(), role=role, text=text,
                           tool_calls=tool_calls or [], user_id=user_id)

    # --- API usage ----------------------------------------------------------------------------

    def add_usage(self, **fields: Any) -> int:
        fields.setdefault("at", now())
        return self.insert("api_usage", **fields)

    def usage_cost(self, month_prefix: str) -> float:
        return float(self.value("SELECT SUM(cost) FROM api_usage WHERE at LIKE ?", [month_prefix + "%"], 0.0))

    def usage_by_job(self, month_prefix: str) -> list[dict]:
        return self.all(
            "SELECT job, model, COUNT(*) AS calls, SUM(input_tokens) AS input_tokens, "
            "SUM(output_tokens) AS output_tokens, SUM(cache_read) AS cache_read, "
            "SUM(cache_write) AS cache_write, SUM(searches) AS searches, SUM(cost) AS cost "
            "FROM api_usage WHERE at LIKE ? GROUP BY job, model ORDER BY cost DESC", [month_prefix + "%"])

    # --- forecast cache, job runs, notifications ----------------------------------------------

    def cached_forecast(self, key: str) -> dict | None:
        return self.one("SELECT * FROM forecasts WHERE key = ?", [key])

    def save_forecast(self, key: str, data: Any) -> None:
        self.run("INSERT INTO forecasts (key, fetched_at, data) VALUES (?, ?, ?) "
                 "ON CONFLICT(key) DO UPDATE SET fetched_at = excluded.fetched_at, data = excluded.data",
                 [key, now(), json.dumps(data)])

    def job_ran(self, job: str, slot: str) -> bool:
        return bool(self.value("SELECT 1 FROM job_runs WHERE job = ? AND slot = ?", [job, slot]))

    def record_job(self, job: str, slot: str, status: str, detail: str = "") -> None:
        self.run("INSERT INTO job_runs (job, slot, ran_at, status, detail) VALUES (?, ?, ?, ?, ?) "
                 "ON CONFLICT(job, slot) DO UPDATE SET ran_at = excluded.ran_at, "
                 "status = excluded.status, detail = excluded.detail", [job, slot, now(), status, detail[:2000]])

    def job_runs(self, limit: int = 30) -> list[dict]:
        return self.all("SELECT * FROM job_runs ORDER BY ran_at DESC LIMIT ?", [limit])

    def add_notification(self, kind: str, title: str, body: str = "", url: str = "",
                         dedupe: str | None = None) -> int | None:
        """Returns the new row id, or None when this exact nudge was already raised."""
        if dedupe and self.value("SELECT 1 FROM notifications WHERE dedupe = ?", [dedupe]):
            return None
        return self.insert("notifications", at=now(), kind=kind, dedupe=dedupe, title=title, body=body, url=url)

    def notifications(self, unread_only: bool = False, limit: int = 20) -> list[dict]:
        where = "WHERE read_at IS NULL" if unread_only else ""
        return self.all(f"SELECT * FROM notifications {where} ORDER BY id DESC LIMIT ?", [limit])
