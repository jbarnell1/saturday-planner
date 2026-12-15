"""Owner library on a private Unix socket. Feed writers also require a separate secret."""

import hmac
import os
from datetime import date, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import uvicorn
from fastapi import Depends, FastAPI, Header, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field

from . import guide, journal, memory
from .knowledge import SOURCES, TOPICS, brief, vault

zone = ZoneInfo(os.environ.get("CP_ZONE", "America/Chicago"))
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
schema = """
CREATE TABLE IF NOT EXISTS sources (
 name text primary key, enabled boolean not null, revision integer not null default 1,
 checked timestamptz, expires timestamptz);
CREATE TABLE IF NOT EXISTS facts (
 source text references sources(name), day date, code text, primary key(source,day,code));
CREATE TABLE IF NOT EXISTS notes (
 id uuid primary key, day date not null, topic text not null, title text not null,
 body text not null, due date, version integer not null default 1);
CREATE TABLE IF NOT EXISTS links (
 a uuid references notes(id) on delete cascade, b uuid references notes(id) on delete cascade,
 primary key(a,b), check(a<b));
CREATE TABLE IF NOT EXISTS pause (day date primary key);
ALTER TABLE sources ADD COLUMN IF NOT EXISTS ready boolean;
""" + memory.SCHEMA + journal.SCHEMA


def db():
    import psycopg
    from psycopg.rows import dict_row

    return psycopg.connect(
        host="database",
        user="postgres",
        dbname="commonplace",
        password=Path("/run/secrets/db").read_text().strip(),
        connect_timeout=3,
        row_factory=dict_row,
    )


def today():
    return datetime.now(zone).date()


def require(ok):
    if not ok:
        raise HTTPException(409, "Invalid or outdated request")


def feed(authorization: str = Header(default="")):
    secret = Path("/run/secrets/feeds").read_text().strip()
    if not secret or not hmac.compare_digest(authorization.encode(), ("Bearer " + secret).encode()):
        raise HTTPException(403)


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Fact(Strict):
    day: date
    code: str = Field(max_length=24)


class Batch(Strict):
    source: str
    revision: int
    facts: list[Fact] = Field(max_length=128)
    captures: list[memory.Capture] = Field(default_factory=list, max_length=64)
    ready: bool | None = None
    valid_seconds: int = Field(ge=0, le=1200)


class Change(Strict):
    action: str
    source: str = ""
    version: int = 0
    id: UUID | None = None
    other: UUID | None = None
    title: str = Field(default="", max_length=120)
    body: str = Field(default="", max_length=4000)
    topic: str = ""
    due: date | None = None
    until_day: date | None = None
    inspire: bool = False


@app.get("/health")
def health():
    with db() as c:
        c.execute("SELECT 1")
    return {"ok": True}


class PhotoResults(Strict):
    day: date
    assets: list[UUID] = Field(max_length=8)


@app.get("/v1/photos", dependencies=[Depends(feed)])
def photo_dates():
    with db() as c:
        c.execute("DELETE FROM photo_links WHERE expires<=now()")
        return [r["day"] for r in c.execute("SELECT DISTINCT day FROM notes WHERE discover ORDER BY day DESC")]


@app.post("/v1/photos", dependencies=[Depends(feed)])
def link_photos(results: list[PhotoResults]):
    with db() as c:
        for row in results:
            notes = c.execute("SELECT id FROM notes WHERE discover AND day=%s FOR UPDATE", (row.day,)).fetchall()
            for note in notes:
                c.execute("DELETE FROM photo_links WHERE note=%s", (note["id"],))
                for asset in set(row.assets):
                    c.execute("INSERT INTO photo_links VALUES(%s,%s,now()+interval '12 minutes')", (note["id"], asset))
    return {"ok": True}


@app.get("/v1/feeds", dependencies=[Depends(feed)])
def feeds():
    with db() as c:
        c.execute("DELETE FROM facts WHERE source IN (SELECT name FROM sources WHERE expires<=now())")
        c.execute("DELETE FROM captures WHERE source IN (SELECT name FROM sources WHERE expires<=now())")
        c.execute("DELETE FROM handled WHERE expires<=now()")
        c.execute("DELETE FROM pause WHERE day<%s", (today(),))
        return c.execute("SELECT name,revision,connected FROM sources WHERE enabled ORDER BY name").fetchall()


@app.post("/v1/feeds", dependencies=[Depends(feed)])
def replace(batch: Batch):
    d = today()
    require(
        batch.source in SOURCES
        and all(row.valid(batch.source, d) for row in batch.captures)
        and all(f.code in SOURCES[batch.source][2] and d <= f.day <= d + timedelta(days=14) for f in batch.facts)
    )
    with db() as c:
        require(
            c.execute(
                """UPDATE sources SET ready=%s,checked=now(), expires=now()+%s*interval '1 second',
            revision=revision+1 WHERE name=%s AND revision=%s AND enabled""",
                (batch.ready, batch.valid_seconds, batch.source, batch.revision),
            ).rowcount
        )
        c.execute("DELETE FROM facts WHERE source=%s", (batch.source,))
        memory.refresh(c, batch)
        if batch.valid_seconds:
            for f in batch.facts:
                c.execute("INSERT INTO facts VALUES (%s,%s,%s) ON CONFLICT DO NOTHING", (batch.source, f.day, f.code))
    return {"ok": True}


def context(c, d):
    paused = bool(c.execute("SELECT day FROM pause WHERE day=%s", (d,)).fetchone())
    rows = c.execute(
        """SELECT source,day,code FROM facts JOIN sources ON name=source
        WHERE enabled AND expires>now() AND day>=%s ORDER BY day,source,code""",
        (d,),
    ).fetchall()
    return rows, paused, brief(rows, d, paused)


@app.get("/v1/brief")
def summary():
    with db() as c:
        d = today()
        rows, paused, tip = context(c, d)
        signals = {(r["source"], r["code"]) for r in rows if r["day"] == d and not paused}
        return dict(tip=tip, paused=paused, free=("buoy", "free") in signals, light=("selfkept", "light") in signals,
                    guide=None if paused else guide.current(c, rows, datetime.now(zone)))


def graph(c):
    notes = c.execute(
        "SELECT id::text,day,topic,title,body,due,version,origin,item,until_day,inspire,discover,"
        "EXISTS (SELECT FROM photos WHERE note=notes.id) AS photo FROM notes ORDER BY day DESC,id"
    ).fetchall()
    links = c.execute("SELECT a::text,b::text FROM links").fetchall()
    return notes, links


@app.get("/v1/home")
def home():
    d = today()
    with db() as c:
        c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        rows, paused, tip = context(c, d)
        # Passive interests are scoped to the local picker. Keep them out of recall and weekly plans.
        rows = [r for r in rows if not r["code"].startswith("noticed_")]
        for r in rows:
            r.update(label=SOURCES[r["source"]][2][r["code"]], origin=SOURCES[r["source"]][0])
        sources = c.execute(
            "SELECT name,enabled,revision,checked,ready,expires>now() AS fresh FROM sources ORDER BY name"
        ).fetchall()
        for s in sources:
            name = s["name"]
            s.update(
                label=SOURCES[name][0],
                detail=SOURCES[name][1],
                stamp=s["checked"].astimezone(zone).strftime("%b %d, %H:%M") if s["checked"] else "",
            )
        notes, links = graph(c)
        return dict(
            sources=sources,
            captures=memory.choices(c),
            rows=rows,
            notes=notes,
            links=links,
            topics=TOPICS,
            tip=tip,
            paused=paused,
            today=d,
            week=d - timedelta(days=6),
        )


@app.get("/v1/export")
def export():
    with db() as c:
        c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        return Response(vault(*graph(c)), media_type="application/zip")


@app.post("/v1/change")
def change(item: Change):
    d = today()
    action = item.action
    with db() as c:
        if action in ("enable", "revoke"):
            require(item.source in SOURCES)
            require(
                c.execute(
                    """UPDATE sources SET enabled=%s,revision=revision+1,checked=null,expires=null,
                    connected=now(),ready=null WHERE name=%s AND enabled<>%s""",
                    (action == "enable", item.source, action == "enable"),
                ).rowcount
            )
            c.execute("DELETE FROM facts WHERE source=%s", (item.source,))
            c.execute("DELETE FROM captures WHERE source=%s", (item.source,))
        elif action in ("keep", "discard"):
            memory.decide(c, item)
        elif action in ("pause", "resume"):
            if action == "pause":
                c.execute("INSERT INTO pause VALUES (%s) ON CONFLICT DO NOTHING", (d,))
            else:
                c.execute("DELETE FROM pause WHERE day=%s", (d,))
        elif action == "save":
            require(item.topic in TOPICS and item.title and "\x00" not in item.title + item.body)
            values = (item.topic, item.title, item.body, item.due, item.until_day, item.inspire)
            if item.id:
                require(
                    c.execute(
                        """UPDATE notes SET topic=%s,title=%s,body=%s,due=%s,until_day=%s,inspire=%s,
                        discover=discover AND %s,version=version+1
                    WHERE id=%s AND version=%s""",
                        (*values, item.topic in journal.STORIES, item.id, item.version),
                    ).rowcount
                )
                if item.topic not in journal.STORIES:
                    if c.execute("SELECT 1 FROM photos WHERE note=%s", (item.id,)).fetchone():
                        raise HTTPException(409, "Remove the journal photo before changing this topic.")
                    c.execute("DELETE FROM photo_links WHERE note=%s", (item.id,))
            else:
                key = uuid4()
                c.execute(
                    "INSERT INTO notes(id,day,topic,title,body,due,until_day,inspire) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)", (key, d, *values)
                )
                if item.other:
                    require(c.execute("SELECT id FROM notes WHERE id=%s AND topic='People' FOR SHARE",
                                      (item.other,)).fetchone())
                    c.execute("INSERT INTO links VALUES (%s,%s)", tuple(sorted((key, item.other))))
        elif action == "forget":
            require(c.execute("DELETE FROM notes WHERE id=%s AND version=%s", (item.id, item.version)).rowcount)
        elif action in ("link", "unlink"):
            require(item.id and item.other and item.id != item.other)
            pair = tuple(sorted((item.id, item.other)))
            if action == "link":
                require(len(c.execute("SELECT id FROM notes WHERE id IN (%s,%s) FOR KEY SHARE", pair).fetchall()) == 2)
                c.execute("INSERT INTO links VALUES (%s,%s) ON CONFLICT DO NOTHING", pair)
            else:
                c.execute("DELETE FROM links WHERE a=%s AND b=%s", pair)
        else:
            require(False)
    return {"ok": True}


if __name__ == "__main__":
    with db() as conn:
        conn.execute(schema)
        for name in SOURCES:
            conn.execute(
                "INSERT INTO sources(name,enabled) VALUES (%s,%s) ON CONFLICT DO NOTHING",
                (name, name in ("saturday", "skylight", "keeper")),
            )
    path = Path("/run/library/api.sock")
    path.unlink(missing_ok=True)
    uvicorn.run(app, uds=str(path), access_log=False, log_level="warning")
