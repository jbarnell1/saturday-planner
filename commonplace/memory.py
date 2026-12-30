"""Explicit memory imports and short-lived, owner-reviewed suggestions."""

import hashlib
import json
from datetime import date, timedelta
from typing import Literal
from uuid import UUID, uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

SCHEMA = """
ALTER TABLE sources ADD COLUMN IF NOT EXISTS connected timestamptz DEFAULT now();
ALTER TABLE notes ADD COLUMN IF NOT EXISTS origin text;
ALTER TABLE notes ADD COLUMN IF NOT EXISTS item bigint;
ALTER TABLE notes ADD COLUMN IF NOT EXISTS copy_key text UNIQUE;
CREATE TABLE IF NOT EXISTS captures (
 id uuid primary key, source text references sources(name), day date, kind text,
 body text, item bigint);
CREATE TABLE IF NOT EXISTS handled (
 id uuid primary key, expires timestamptz not null);
"""

LABELS = {
    "bookmark": "Saved idea",
    "moment": "Little moment",
    "preference": "Preference",
    "purchase": "Household purchase",
    "service": "Maintenance completed",
}


class Capture(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    kind: Literal["moment", "preference", "purchase", "service", "bookmark"]
    day: date
    body: str = Field(default="", max_length=320)
    item: int | None = Field(default=None, gt=0, lt=2**63)

    def valid(self, source, today):
        if self.kind == "bookmark":
            return (source == "karakeep" and self.item is None and 0 < len(self.body) <= 240
                    and "\x00" not in self.body and "://" not in self.body
                    and today - timedelta(days=7) <= self.day <= today)
        if self.kind in ("moment", "preference"):
            return (source == "listener" and self.item is None and bool(self.body)
                    and "\x00" not in self.body and today - timedelta(days=1) <= self.day <= today)
        return (source == "keeper" and self.item is not None and not self.body
                and today - timedelta(days=30) <= self.day <= today)

    def key(self):
        # Repeated commands and refreshed source rows must not create a backlog.
        text = " ".join(self.body.casefold().split())
        value = json.dumps([self.kind, str(self.day), self.item, text])
        return UUID(bytes=hashlib.sha256(value.encode()).digest()[:16])


class Moment(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    entry: int = Field(gt=0)
    day: date
    person: str = Field(default="", max_length=60)
    body: str = Field(min_length=1, max_length=2000)
    kind: Literal["moment", "preference"] = "moment"


def save_moment(c, moment, today):
    active = c.execute("SELECT name FROM sources WHERE name='saturday' AND enabled FOR UPDATE").fetchone()
    if not active or moment.day > today or "\x00" in moment.person + moment.body:
        raise HTTPException(409, "Moment unavailable")
    # Moments keep the digest they had before there was a kind, so earlier copies are not repeated.
    kept = moment.model_dump_json(exclude={"kind"} if moment.kind == "moment" else None)
    key = hashlib.sha256(kept.encode()).hexdigest()
    topic, title = ("Moments", "Little moment") if moment.kind == "moment" else ("Preferences", "Preference")
    title = moment.person or title
    c.execute("""INSERT INTO notes(id,day,topic,title,body,origin,copy_key)
        VALUES (%s,%s,%s,%s,%s,'saturday',%s) ON CONFLICT(copy_key) DO NOTHING""",
              (uuid4(), moment.day, topic, title, moment.body, key))
    return {"ok": True}


def refresh(c, batch):
    c.execute("DELETE FROM captures WHERE source=%s", (batch.source,))
    if batch.valid_seconds:
        for draft in batch.captures:
            c.execute("""INSERT INTO captures(id,source,day,kind,body,item)
                SELECT %s,%s,%s,%s,%s,%s WHERE NOT EXISTS (SELECT 1 FROM handled WHERE id=%s)
                ON CONFLICT DO NOTHING""",
                      (draft.key(), batch.source, draft.day, draft.kind, draft.body, draft.item, draft.key()))


def choices(c):
    rows = c.execute("""SELECT id::text,source,day,kind,body,item FROM captures
        JOIN sources ON source=name WHERE enabled AND expires>now() ORDER BY day DESC,id""").fetchall()
    for row in rows:
        row.update(label=LABELS[row["kind"]], day=row["day"].isoformat())
    return rows


def decide(c, item):
    # Lock source then draft in the same order as replacement and disconnect.
    if item.source not in ("keeper", "listener", "karakeep") or not c.execute(
        "SELECT name FROM sources WHERE name=%s AND enabled AND expires>now() FOR UPDATE", (item.source,)
    ).fetchone():
        raise HTTPException(409, "Source unavailable")
    draft = c.execute("DELETE FROM captures WHERE id=%s AND source=%s RETURNING *",
                      (item.id, item.source)).fetchone()
    if not draft:
        raise HTTPException(409, "This suggestion has expired")
    c.execute("INSERT INTO handled VALUES (%s,now()+interval '32 days')", (item.id,))
    if item.action == "keep":
        topic = {"bookmark": "Ideas", "moment": "Moments", "preference": "Preferences"}.get(draft["kind"], "Home")
        title = item.title or LABELS[draft["kind"]]
        body = item.body or draft["body"]
        if "\x00" in title + body:
            raise HTTPException(422, "Invalid text")
        c.execute("""INSERT INTO notes(id,day,topic,title,body,origin,item)
            VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                  (uuid4(), draft["day"], topic, title, body, draft["source"], draft["item"]))
