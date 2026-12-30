"""Host-only pull adapter. Never mount Docker or source databases in the library."""

import hashlib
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


def request(data=None, path="/v1/feeds"):
    with closing(Local("localhost")) as conn:
        key = (ROOT / "private/feeds").read_text().strip()
        conn.request(
            "POST" if data is not None else "GET",
            path,
            json.dumps(data) if data is not None else None,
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


def observations(d, connected):
    """Read only the category, never audio, names, transcript text or speaker vectors."""
    start = int(datetime.fromisoformat(connected).timestamp() * 1000)
    topics = {"paint", "craft", "flowers", "cafe", "nature", "books", "together", "space", "help"}
    with readonly(BASE / "listener/data/listener.db") as c:
        if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='noticing_hits'").fetchone():
            return []
        rows = c.execute("""SELECT DISTINCT h.topic FROM noticing_hits h
            JOIN noticing_people p ON p.person=h.person JOIN speakers s ON s.id=p.person
            JOIN segments g ON g.id=h.segment AND g.speaker_id=p.person
            JOIN transcripts t ON t.id=g.transcript_id JOIN chunks ch ON ch.id=t.chunk_id
            JOIN devices dev ON dev.device_id=ch.device AND dev.active=1
            WHERE ch.device=? AND ch.seq>=max(?,p.since_ms) AND s.status='enrolled' AND NOT s.do_not_profile
            AND h.day<=? AND h.expires>=? AND NOT EXISTS (SELECT 1 FROM noticing_blocks b WHERE b.topic=h.topic)
            ORDER BY h.topic""", (os.environ["CP_DEVICE"], start, str(d), str(d))).fetchall()
    return [(str(d), "noticed_" + topic) for (topic,) in rows if topic in topics]


def voice_memories(connected):
    """Only explicit, recent, owner-only clips from the paired device. Never read neighboring speech."""
    now = time.time()
    start = max(now - 86400, datetime.fromisoformat(connected).timestamp())
    with readonly(BASE / "listener/data/listener.db") as c:
        if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='voice_memories'").fetchone():
            return []
        rows = c.execute(
            """SELECT ch.seq,v.kind,substr(g.text,v.start_char+1,v.chars)
            FROM voice_memories v JOIN segments g ON g.id=v.segment_id
            JOIN speakers s ON s.id=g.speaker_id JOIN transcripts t ON t.id=g.transcript_id
            JOIN chunks ch ON ch.id=t.chunk_id JOIN devices d ON d.device_id=ch.device
            WHERE ch.device=? AND d.active=1 AND ch.seq BETWEEN ? AND ?
            AND s.is_self=1 AND s.status='enrolled' AND s.do_not_profile=0
            AND (SELECT count(*) FROM speakers WHERE is_self=1)=1
            AND NOT EXISTS (SELECT 1 FROM segments other WHERE other.transcript_id=t.id
                AND other.speaker_id IS NOT s.id)
            ORDER BY ch.seq DESC LIMIT 24""",
            (os.environ["CP_DEVICE"], int(start * 1000), int(now * 1000)),
        ).fetchall()
    return [dict(day=str(datetime.fromtimestamp(seq / 1000, ZONE).date()), kind=kind, body=text)
            for seq, kind, text in rows if text and kind in ("moment", "preference")]


def keeper_history(d):
    # No invoice text, document names, serials, amounts or vendor fields.
    script = """
import json,sqlite3,sys
c=sqlite3.connect('file:/srv/stacks/docs/data/keeper/keeper.db?mode=ro',uri=True)
rows=c.execute('''SELECT day,kind,item FROM (
    SELECT purchase_date AS day,'purchase' AS kind,id AS item FROM items WHERE status='active'
    UNION SELECT performed_on,'service',item_id FROM maintenance_log m JOIN items i ON i.id=m.item_id
    WHERE i.status='active') WHERE day BETWEEN ? AND ? ORDER BY day DESC,item LIMIT 40''',json.load(sys.stdin))
print(json.dumps(rows.fetchall()))
"""
    result = run(["docs-keeper-1", "python", "-c", script], json.dumps([str(d - timedelta(days=30)), str(d)]))
    return [dict(day=day, kind=kind, item=item) for day, kind, item in json.loads(result)]


def photos(owner):
    """Return short-lived links to visible timeline images for explicitly requested days."""
    dates = [datetime.fromisoformat(v).date().isoformat() for v in request(path="/v1/photos")]
    if not dates:
        return
    identity = planner_query("SELECT identity FROM users WHERE id=? AND role='planner'", [owner])[0][0]
    if "@" not in identity:
        return
    email = "lower(convert_from(decode('" + identity.encode().hex() + "','hex'),'UTF8'))"
    for start in range(0, len(dates), 100):
        batch = dates[start:start+100]
        days = ",".join("date '" + day + "'" for day in batch)
        sql = f"""BEGIN READ ONLY; SET LOCAL statement_timeout='5s';
        WITH u AS (SELECT id FROM "user" WHERE lower(email)={email} AND "deletedAt" IS NULL),
        matches AS (SELECT "localDateTime"::date AS day,id,
        row_number() OVER(PARTITION BY "localDateTime"::date ORDER BY "isFavorite" DESC,"localDateTime",id) AS pos
        FROM asset WHERE "ownerId"=(SELECT id FROM u) AND "deletedAt" IS NULL AND NOT "isOffline"
        AND visibility='timeline' AND status='active' AND type='IMAGE' AND "localDateTime"::date IN ({days}))
        SELECT day,id FROM matches WHERE pos<=8; ROLLBACK;"""
        output = run(["immich_postgres", "sh", "-c",
                      'exec psql -X -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atq -v ON_ERROR_STOP=1'], sql)
        found = {day: [] for day in batch}
        for line in output.splitlines():
            day, asset = line.split("|")
            found[day].append(asset)
        request([dict(day=day, assets=ids) for day, ids in found.items()], "/v1/photos")


def personal(name, d, identity):
    email = "lower(convert_from(decode('" + identity.encode().hex() + "','hex'),'UTF8'))"
    if name == "selfkept":
        code = "light"
        server = "selfkept-db-1"
        query = f"""
        WITH u AS (SELECT person_id FROM user_account WHERE lower(email)={email}),
        scores AS (SELECT day,value FROM daily_summary JOIN u USING(person_id)
          WHERE metric_key='oura_sleep_score' AND day BETWEEN date '{d}'-14 AND date '{d}' AND value IS NOT NULL),
        recovery AS (SELECT day,value FROM daily_summary JOIN u USING(person_id)
          WHERE metric_key='oura_readiness' AND day BETWEEN date '{d}'-14 AND date '{d}' AND value IS NOT NULL),
        nights AS (SELECT date '{d}'-n AS day FROM generate_series(0,14) n),
        windows AS (SELECT day,(day-1+time '18:00') AT TIME ZONE '{ZONE.key}' AS first,
          (day+time '12:00') AT TIME ZONE '{ZONE.key}' AS last FROM nights),
        spans AS (SELECT day,unnest(range_agg(tstzrange(greatest(start_at,first),least(end_at,last),'[)'))) AS span
          FROM sample JOIN u USING(person_id) JOIN windows ON start_at<last AND end_at>first
          WHERE metric_key='sleep_stage' AND value IN (2,3,4,5) AND end_at>start_at AND end_at<=now()
          AND start_at>=date '{d}'-16 GROUP BY day),
        totals AS (SELECT day,sum(upper(span)-lower(span)) AS slept FROM spans GROUP BY day
          HAVING sum(upper(span)-lower(span))>=interval '2 hours'),
        duration AS (SELECT count(*) FILTER (WHERE day<'{d}') AS prior,
          avg(slept) FILTER (WHERE day<'{d}') AS baseline, max(slept) FILTER (WHERE day='{d}') AS latest
          FROM totals)
        SELECT CASE WHEN (SELECT count(*) FROM u)<>1 THEN 'unknown'
          WHEN (SELECT count(distinct day) FILTER(WHERE day<'{d}')>=7 AND
            max(value) FILTER(WHERE day='{d}') < avg(value) FILTER(WHERE day<'{d}')-10 FROM recovery) THEN 'yes'
          WHEN count(distinct day) FILTER (WHERE day<'{d}')>=7 AND count(*) FILTER (WHERE day='{d}')>0
            THEN CASE WHEN max(value) FILTER (WHERE day='{d}') < avg(value) FILTER (WHERE day<'{d}')-10
                 THEN 'yes' ELSE 'no' END
          WHEN (now() AT TIME ZONE '{ZONE.key}')::time < time '09:00'
            OR (SELECT prior<7 OR latest IS NULL FROM duration) THEN 'waiting'
          WHEN (SELECT latest < baseline-interval '1 hour' FROM duration) THEN 'yes'
          ELSE 'no' END FROM scores;
        """
    else:
        code = "free"
        server = "buoy-money-db-1"
        query = f"""
        WITH u AS (SELECT "Id" FROM "Users" WHERE lower("Email")={email} AND NOT "IsDeleted"),
        budget AS (SELECT "TotalExpenses","AllocatedAmount" FROM "Budgets" b JOIN u ON b."UserId"=u."Id"
            WHERE "IsPrimary" AND "IsActive" AND "AllocatedAmount">0 AND "TotalExpenses" IS NOT NULL
            AND date '{d}' BETWEEN "CurrentPeriodStart"::date AND "CurrentPeriodEnd"::date)
        SELECT CASE WHEN (SELECT count(*) FROM u)<>1 THEN 'unknown'
          WHEN (SELECT count(*) FROM budget)<>1 THEN 'waiting'
          WHEN (SELECT "TotalExpenses">="AllocatedAmount"*0.9 FROM budget) THEN 'yes' ELSE 'no' END;
        """
    result = run(
        [server, "sh", "-c", 'exec psql -X -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atq -v ON_ERROR_STOP=1'],
        "BEGIN READ ONLY; SET LOCAL statement_timeout='4s';" + query + "ROLLBACK;",
    )
    if result not in ("yes", "no", "waiting"):
        raise ValueError
    return ([(str(d), code)] if result == "yes" else []), TTL, result != "waiting"


BOOKMARKS = """
const db = new (require("node:sqlite").DatabaseSync)("/data/db.db",{readOnly:true});
const owner = JSON.parse(require("node:fs").readFileSync(0,"utf8"));
db.exec("BEGIN");
const ids = db.prepare("SELECT id FROM user WHERE lower(email)=lower(?)").all(owner);
if (ids.length !== 1) throw Error();
const lists = db.prepare(`
 SELECT id FROM bookmarkLists l WHERE userId=? AND name='Commonplace'
 AND type='manual' AND public=0 AND parentId IS NULL AND rssToken IS NULL
 AND NOT EXISTS(SELECT 1 FROM listCollaborators WHERE listId=l.id)
 AND NOT EXISTS(SELECT 1 FROM listInvitations WHERE listId=l.id)
`).all(ids[0].id);
const rows = lists.length === 1 ? db.prepare(`
 SELECT m.addedAt AS stamp, substr(coalesce(nullif(trim(b.title),''),l.title),1,240) AS title
 FROM bookmarksInLists m JOIN bookmarks b ON b.id=m.bookmarkId JOIN bookmarkLinks l ON l.id=b.id
 WHERE m.listId=? AND b.userId=? AND b.archived=0 ORDER BY m.addedAt DESC LIMIT 24
`).all(lists[0].id,ids[0].id) : null;
db.exec("ROLLBACK");
process.stdout.write(JSON.stringify(rows));
"""


def bookmarks(identity, connected, now):
    rows = json.loads(run(["karakeep", "node", "-e", BOOKMARKS], json.dumps(identity)))
    start = max(now - timedelta(days=7), datetime.fromisoformat(connected))
    captures = []
    for row in rows or []:
        stamp = row["stamp"]
        added = datetime.fromtimestamp(stamp / 1000 if stamp >= 10**12 else stamp, now.tzinfo)
        title = " ".join((row["title"] or "").split())
        if start <= added <= now and title and "://" not in title and "\x00" not in title:
            captures.append(dict(kind="bookmark", day=str(added.date()), body=title[:240]))
    return captures, rows is not None


def heard_places(connected):
    """Deliberate "next time I'm at" reminders from the paired owner, by offset. Listener has
    already dropped other voices, cancellations and guesses, and marked what needs a check."""
    now = time.time()
    start = max(now - 86400, datetime.fromisoformat(connected).timestamp())
    with readonly(BASE / "listener/data/listener.db") as c:
        if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='voice_places'").fetchone():
            return []
        rows = c.execute(
            """SELECT g.id,ch.seq,substr(g.text,v.start_char+1,v.chars),
                substr(g.text,v.place_start+1,v.place_chars),v.review
            FROM voice_places v JOIN segments g ON g.id=v.segment_id
            JOIN speakers s ON s.id=g.speaker_id JOIN transcripts t ON t.id=g.transcript_id
            JOIN chunks ch ON ch.id=t.chunk_id JOIN devices d ON d.device_id=ch.device
            WHERE ch.device=? AND d.active=1 AND ch.seq BETWEEN ? AND ?
            AND s.is_self=1 AND s.status='enrolled' AND s.do_not_profile=0
            AND (SELECT count(*) FROM speakers WHERE is_self=1)=1
            ORDER BY ch.seq DESC LIMIT 24""",
            (os.environ["CP_DEVICE"], int(start * 1000), int(now * 1000)),
        ).fetchall()
    return [dict(key=hashlib.sha256(f"listener:{seg}:{seq}".encode()).hexdigest()[:32], place=place,
                 text=text[:1].upper() + text[1:], review=bool(review))
            for seg, seq, text, place, review in reversed(rows) if text and place]


def finished_errands(connected):
    """Short spans where the paired owner said "I got ...". Saturday compares each with the open
    list and keeps only which reminder it fits, never the words."""
    now = time.time()
    start = max(now - 86400, datetime.fromisoformat(connected).timestamp())
    with readonly(BASE / "listener/data/listener.db") as c:
        if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='voice_done'").fetchone():
            return []
        rows = c.execute(
            """SELECT g.id,ch.seq,substr(g.text,v.start_char+1,v.chars),v.review
            FROM voice_done v JOIN segments g ON g.id=v.segment_id
            JOIN speakers s ON s.id=g.speaker_id JOIN transcripts t ON t.id=g.transcript_id
            JOIN chunks ch ON ch.id=t.chunk_id JOIN devices d ON d.device_id=ch.device
            WHERE ch.device=? AND d.active=1 AND ch.seq BETWEEN ? AND ?
            AND s.is_self=1 AND s.status='enrolled' AND s.do_not_profile=0
            AND (SELECT count(*) FROM speakers WHERE is_self=1)=1
            ORDER BY ch.seq DESC LIMIT 24""",
            (os.environ["CP_DEVICE"], int(start * 1000), int(now * 1000)),
        ).fetchall()
    return [dict(key=hashlib.sha256(f"done:{seg}:{seq}".encode()).hexdigest()[:32], text=text, at=seq // 1000,
                 review=bool(review)) for seg, seq, text, review in reversed(rows) if len(text or "") > 1]


def pass_places(owner, connected):
    batch = dict(owner=owner, rows=heard_places(connected))
    if done := finished_errands(connected):
        batch["finished"] = done
    if len(batch) > 2 or batch["rows"]:
        run(["saturday-saturday-1", "python", "-m", "saturday.heard"], json.dumps(batch))


def publish_health(library, listener):
    # Only deployment health booleans cross the chat boundary. No dates of recordings or counts.
    folder = ROOT / "chat-status"
    if not folder.is_dir():
        return
    target = folder / "health.json"
    tmp = target.with_suffix(".tmp")
    tmp.write_text(json.dumps({"as_of": int(time.time()), "library": library, "listener": listener}))
    tmp.chmod(0o644)
    tmp.replace(target)


def main():
    owner = int(os.environ["CP_OWNER"])
    d = datetime.now(ZONE).date()
    readers = {"saturday": saturday, "keeper": keeper, "skylight": skylight, "listener": listener}
    status = {}
    for source in request():
        name = source["name"]
        start = time.monotonic()
        captures = []
        ready = None
        try:
            if name in ("selfkept", "buoy", "karakeep"):
                identity = planner_query("SELECT identity FROM users WHERE id=? AND role='planner'", [owner])[0][0]
                if "@" not in identity:
                    raise ValueError
                if name == "karakeep":
                    captures, ready = bookmarks(identity, source["connected"], datetime.now(ZONE))
                    facts, ttl = [], TTL
                else:
                    facts, ttl, ready = personal(name, d, identity)
            else:
                facts, ttl = readers[name](d, owner)
        except Exception as exc:
            print(name, "unavailable", type(exc).__name__)
            facts, ttl = [], 0
        if ttl:
            try:
                if name == "listener":
                    captures = voice_memories(source["connected"])
                    facts.extend(observations(d, source["connected"]))
                elif name == "keeper":
                    captures = keeper_history(d)
            except Exception as exc:
                print(name, "memory choices unavailable", type(exc).__name__)
        if ttl and name == "listener":
            try:
                pass_places(owner, source["connected"])
            except Exception as exc:
                print("place reminders unavailable", type(exc).__name__)
        try:
            request(
                dict(
                    source=name,
                    revision=source["revision"],
                    captures=captures,
                    ready=ready,
                    valid_seconds=max(0, ttl - int(time.monotonic() - start) - 1),
                    facts=[dict(day=day, code=code) for day, code in facts],
                )
            )
            status[name] = bool(ttl)
            print(name, "current" if ttl else "cleared")
        except Exception:
            status[name] = False
            print(name, "update rejected")
    try:
        good = status.get("listener")
        if good:
            with readonly(BASE / "listener/data/listener.db") as c:
                good = not c.execute("""SELECT 1 FROM chunks WHERE transcribed=0
                    AND created_at<datetime('now','-15 minutes') LIMIT 1""").fetchone()
        publish_health(bool(status) and all(status.values()), good)
    except Exception:
        print("chat status unavailable")
    try:
        photos(owner)
    except Exception as exc:
        print("photo matching unavailable", type(exc).__name__)


if __name__ == "__main__":
    main()
