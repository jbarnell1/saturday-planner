"""Host-only pull adapter. Never mount Docker or source databases in the library."""

import http.client
import json
import os
import re
import socket
import sqlite3
import subprocess
import time
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

BASE = Path("/srv/stacks")
ROOT = BASE / "commonplace"
ZONE = ZoneInfo(os.getenv("CP_ZONE", "America/Chicago"))
TTL = 1200


class Local(http.client.HTTPConnection):
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(5)
        self.sock.connect(str(ROOT / "run/api.sock"))


def request(data=None):
    with closing(Local("localhost")) as conn:
        key = (ROOT / "private/feeds").read_text().strip()
        conn.request(
            "POST" if data else "GET",
            "/v1/feeds",
            json.dumps(data) if data else None,
            {"Content-Type": "application/json", "Authorization": "Bearer " + key},
        )
        response = conn.getresponse()
        if response.status != 200:
            raise RuntimeError
        return json.loads(response.read())


def readonly(path):
    return closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2))


def run(args, stdin=""):
    return subprocess.run(
        ["docker", "exec", "-i", *args], input=stdin, capture_output=True, text=True, timeout=15, check=True
    ).stdout.strip()


def planner_query(sql, params):
    # SQLite may need to coordinate WAL access. Run as the app user with a read-only connection.
    script = """
import json,sqlite3,sys
query,params=json.load(sys.stdin)
c=sqlite3.connect("file:/data/saturday.sqlite3?mode=ro",uri=True)
print(json.dumps(c.execute(query,params).fetchall()))
"""
    return json.loads(run(["saturday-saturday-1", "python", "-c", script], json.dumps([sql, params])))


def saturday(d, owner):
    end = str(d + timedelta(days=14))
    return planner_query(
        """SELECT day,kind FROM family_time WHERE owner=? AND finished=0 AND day BETWEEN ? AND ?
            AND kind IN ('Date','Solo','Creative','Child','Family')
            UNION SELECT substr(remind,1,10),'follow' FROM notebook
            WHERE owner=? AND checked=0 AND substr(remind,1,10) BETWEEN ? AND ?""",
        (owner, str(d), end, owner, str(d), end),
    ), TTL


def skylight(d, owner):
    data = json.loads((BASE / "saturday/context/today.json").read_text())
    age = (datetime.now(UTC) - datetime.fromisoformat(data["as_of"])).total_seconds()
    if data["zone"] != ZONE.key or not 0 <= age < 21600 or str(d) not in data["days"]:
        raise ValueError
    facts = []
    for i in range(14):
        day = str(d + timedelta(days=i))
        row = data["days"].get(day)
        if not row:
            continue
        if "events" not in data.get("missing", []) and len(row["events"]) >= 3:
            facts.append((day, "busy"))
        if "meals" not in data.get("missing", []) and any(
            m["slot"].lower() in ("dinner", "supper") for m in row["meals"]
        ):
            facts.append((day, "supper"))
    return facts, min(TTL, int(21600 - age))


def keeper(d, owner):
    result = run(
        [
            "docs-keeper-1",
            "python",
            "-c",
            """
import json,sqlite3
from doc_keeper import reminders
c=sqlite3.connect('file:/srv/stacks/docs/data/keeper/keeper.db?mode=ro',uri=True)
c.row_factory=sqlite3.Row
print(json.dumps(sorted(set((str(x.due_on),x.source) for x in reminders.upcoming(c,within_days=14)))))
""",
        ]
    )
    return [(day, kind) for day, kind in json.loads(result) if str(d) <= day <= str(d + timedelta(days=14))], TTL


def promise(action):
    """Map an already extracted self commitment locally. Unrecognized language stays private."""
    text = (action or "").casefold()[:360]
    if re.search(r"\b(no|not|never|already|cancel\w*|finished|done|maybe|might|if|skip)\b|n't|n’t", text):
        return None
    rules = (
        ("bedtime", r"\b(bedtime|put (?:the )?(?:kids|children) to bed)\b"),
        ("dishes", r"\b(dishes|dishwasher|clean (?:the )?kitchen)\b"),
        ("laundry", r"\b(laundry|fold (?:the )?clothes)\b"),
        ("supper", r"\b(cook|make|prepare|start|handle) (?:the )?(?:supper|dinner)\b"),
        ("time", r"\b(creative (?:time|night|evening)|time to herself|kids?[- ]free time)\b"),
        ("date", r"\b(date night|plan a date|arrange childcare|find a sitter)\b"),
        ("listen", r"\b(check in with|ask .{1,30} how|follow up with)\b"),
        ("thanks", r"\b(thank|appreciation|compliment|encourage)\b"),
    )
    return next((code for code, pattern in rules if re.search(pattern, text)), None)


def listener(d, owner):
    with readonly(BASE / "listener/data/listener.db") as c:
        rows = c.execute(
            """SELECT i.action,i.due_at,ch.seq FROM intents i JOIN transcripts t ON t.id=i.transcript_id
            JOIN chunks ch ON ch.id=t.chunk_id JOIN speakers s ON s.id=i.speaker_id
            WHERE ch.marked=1 AND ch.device=? AND ch.seq BETWEEN ? AND ?
            AND s.is_self=1 AND s.do_not_profile=0 AND s.status='enrolled'
            AND (SELECT count(*) FROM speakers WHERE is_self=1)=1
            AND i.owner='me' AND i.kind IN ('task','followup') AND i.confidence>=0.90
            AND i.status='pending' AND i.closed_at IS NULL AND i.close_suggested=0 AND i.synced_at IS NULL
            AND NOT EXISTS (SELECT 1 FROM segments g LEFT JOIN speakers p ON g.speaker_id=p.id
              WHERE g.transcript_id=t.id AND (p.id IS NULL OR p.do_not_profile=1 OR p.is_self<>1))
            AND EXISTS (SELECT 1 FROM segments g WHERE g.transcript_id=t.id AND g.speaker_id=s.id)
            ORDER BY ch.seq DESC LIMIT 64""",
            (
                os.environ["CP_DEVICE"],
                int(datetime.combine(d - timedelta(days=6), datetime.min.time(), ZONE).timestamp() * 1000),
                int(time.time() * 1000),
            ),
        ).fetchall()
    ttl = TTL
    facts = set()
    for action, due, seq in rows:
        if due:
            try:
                until = datetime.fromisoformat(due)
                if not until.tzinfo or until.astimezone(ZONE).date() != d:
                    continue
                left = int(until.timestamp() - time.time())
                if left <= 0:
                    continue
            except (ValueError, TypeError, OverflowError):
                continue
        elif datetime.fromtimestamp(seq / 1000, ZONE).date() != d:
            continue
        code = promise(action)
        if code:
            facts.add((str(d), code))
            if due:
                ttl = min(ttl, left)
    return sorted(facts), ttl


def personal(name, d, identity):
    email = "lower(convert_from(decode('" + identity.encode().hex() + "','hex'),'UTF8'))"
    if name == "selfkept":
        code = "light"
        server = "selfkept-db-1"
        query = f"""
        WITH u AS (SELECT person_id FROM user_account WHERE lower(email)={email}),
        scores AS (SELECT day,value FROM daily_summary JOIN u USING(person_id)
          WHERE metric_key='oura_sleep_score' AND day BETWEEN date '{d}'-14 AND date '{d}')
        SELECT CASE WHEN (SELECT count(*) FROM u)<>1 THEN 'unknown'
          WHEN count(distinct day) FILTER (WHERE day<'{d}')>=7 AND
          max(value) FILTER (WHERE day='{d}') < avg(value) FILTER (WHERE day<'{d}')-10
          THEN 'yes' ELSE 'no' END FROM scores;
        """
    else:
        code = "free"
        server = "buoy-money-db-1"
        query = f"""
        WITH u AS (SELECT "Id" FROM "Users" WHERE lower("Email")={email} AND NOT "IsDeleted")
        SELECT CASE WHEN (SELECT count(*) FROM u)<>1 THEN 'unknown'
          WHEN EXISTS (SELECT 1 FROM "Budgets" b JOIN u ON b."UserId"=u."Id"
            WHERE "IsPrimary" AND "IsActive" AND "AllocatedAmount">0
            AND date '{d}' BETWEEN "CurrentPeriodStart"::date AND "CurrentPeriodEnd"::date
            AND "TotalExpenses">="AllocatedAmount"*0.9) THEN 'yes' ELSE 'no' END;
        """
    result = run(
        [server, "sh", "-c", 'exec psql -X -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atq -v ON_ERROR_STOP=1'],
        "BEGIN READ ONLY; SET LOCAL statement_timeout='4s';" + query + "ROLLBACK;",
    )
    if result not in ("yes", "no"):
        raise ValueError
    return ([(str(d), code)] if result == "yes" else []), TTL


def main():
    owner = int(os.environ["CP_OWNER"])
    d = datetime.now(ZONE).date()
    readers = {"saturday": saturday, "keeper": keeper, "skylight": skylight, "listener": listener}
    for source in request():
        name = source["name"]
        start = time.monotonic()
        try:
            if name in ("selfkept", "buoy"):
                identity = planner_query("SELECT identity FROM users WHERE id=? AND role='planner'", [owner])[0][0]
                if "@" not in identity:
                    raise ValueError
                facts, ttl = personal(name, d, identity)
            else:
                facts, ttl = readers[name](d, owner)
            ttl = max(0, ttl - int(time.monotonic() - start) - 1)
        except Exception as exc:
            print(name, "unavailable", type(exc).__name__)
            facts, ttl = [], 0
        try:
            request(
                dict(
                    source=name,
                    revision=source["revision"],
                    valid_seconds=ttl,
                    facts=[dict(day=day, code=code) for day, code in facts],
                )
            )
            print(name, "current" if ttl else "cleared")
        except Exception:
            print(name, "update rejected")


if __name__ == "__main__":
    main()
