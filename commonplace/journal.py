"""Owner-only journal, portraits, dated keepsakes and printable family books."""
from datetime import date
from uuid import UUID

from fastapi import Form, HTTPException, Request, Response
from fastapi.responses import RedirectResponse

SCHEMA = """
ALTER TABLE notes ADD COLUMN IF NOT EXISTS until_day date;
ALTER TABLE notes ADD COLUMN IF NOT EXISTS inspire boolean NOT NULL DEFAULT false;
ALTER TABLE notes ADD COLUMN IF NOT EXISTS discover boolean NOT NULL DEFAULT false;
CREATE TABLE IF NOT EXISTS photos (
 note uuid PRIMARY KEY REFERENCES notes ON DELETE CASCADE, image bytea NOT NULL);
CREATE TABLE IF NOT EXISTS photo_links (
 note uuid REFERENCES notes ON DELETE CASCADE, asset uuid, expires timestamptz, PRIMARY KEY(note,asset));
CREATE TABLE IF NOT EXISTS guidance (
 singleton boolean PRIMARY KEY CHECK(singleton), fingerprint text, choice text, expires timestamptz);
"""
STORIES = ("Moments", "Milestones", "Sayings", "Adventures")


def arrange(data, person="", year=0, book=False):
    people = [n for n in data["notes"] if n["topic"] == "People"]
    people.sort(key=lambda n: n["title"].casefold())
    profile = next((p for p in people if p["id"] == person), None)
    if person and not profile:
        raise HTTPException(404, "Person unavailable")
    related = {e["a"] if e["b"] == person else e["b"] for e in data["links"] if person in (e["a"], e["b"])}
    notes = [n for n in data["notes"] if n["topic"] != "People" and (not person or n["id"] in related)]
    timeline = [n for n in notes if n["topic"] in STORIES]
    today = data["today"]
    years = sorted({n["day"].year for n in timeline} | {today.year}, reverse=True)
    anniversary = [n for n in timeline if n["day"] < today and n["day"].timetuple()[1:3] == today.timetuple()[1:3]]
    if year:
        timeline = [n for n in timeline if n["day"].year == year]
    if book:
        timeline.reverse()
    return dict(people=people, profile=profile, person=person, years=years, year=year, book=book,
                entries=timeline, anniversary=anniversary, today=today, stories=STORIES,
                details=[n for n in notes if n["topic"] not in STORIES and
                         (not n.get("until_day") or n["until_day"] >= today)] if person else [])


def register(portal, templates, source_links):
    from . import api

    @portal.get("/journal")
    def journal(request: Request, person: str = "", year: int = 0, book: bool = False):
        if year and not 1 <= year <= 9999:
            raise HTTPException(400, "Choose a year")
        with api.db() as c:
            notes, links = api.graph(c)
            view = arrange(dict(notes=notes, links=links, today=api.today()), person, year, book)
            matches = c.execute("SELECT note::text,asset::text FROM photo_links JOIN notes ON note=id "
                                "WHERE discover AND expires>now() ORDER BY asset").fetchall()
        photos = {}
        for row in matches:
            photos.setdefault(row["note"], []).append(row["asset"])
        return templates.TemplateResponse(request, "journal.html",
                                          dict(**view, photos=photos, immich=source_links().get("immich", "")))

    @portal.post("/journal")
    def add_story(title: str = Form(..., max_length=120), body: str = Form("", max_length=4000),
                  day: date = Form(...), topic: str = Form(...), people: list[UUID] = Form([])):
        from uuid import uuid4
        if (day > api.today() or topic not in STORIES + ("People",) or not title.strip()
                or "\x00" in title + body or len(people) > 25):
            raise HTTPException(422, "Check the date, person and title")
        new = uuid4()
        with api.db() as c:
            c.execute("INSERT INTO notes(id,day,title,body,topic) VALUES(%s,%s,%s,%s,%s)",
                      (new, day, title.strip(), body.strip(), topic))
            for p in set(people):
                api.require(c.execute("SELECT id FROM notes WHERE id=%s AND topic='People' FOR SHARE", (p,)).fetchone())
                c.execute("INSERT INTO links VALUES(%s,%s)", tuple(sorted((new, p))))
        path = f"/journal?person={new}" if topic == "People" else f"/journal#j-{new}"
        return RedirectResponse(path, 303)

    @portal.get("/journal/image/{note}")
    def image(note: UUID):
        with api.db() as c:
            row = c.execute("SELECT image FROM photos WHERE note=%s", (note,)).fetchone()
        if not row:
            raise HTTPException(404, "Photo unavailable")
        return Response(bytes(row["image"]), media_type="image/jpeg")

    @portal.post("/journal/image/{note}")
    async def attach(request: Request, note: UUID):
        if request.headers.get("content-type") != "image/jpeg":
            raise HTTPException(415)
        buf = bytearray()
        async for block in request.stream():
            if len(buf) + len(block) > 4_000_000:
                raise HTTPException(413)
            buf.extend(block)
        if not buf.startswith(b"\xff\xd8\xff") or not buf.endswith(b"\xff\xd9"):
            raise HTTPException(422)
        with api.db() as c:
            api.require(c.execute("SELECT id FROM notes WHERE id=%s AND topic=ANY(%s) FOR SHARE",
                                  (note, list(STORIES))).fetchone())
            c.execute("INSERT INTO photos VALUES(%s,%s) ON CONFLICT(note) DO UPDATE SET image=excluded.image",
                      (note, bytes(buf)))
        return {"ok": True}

    @portal.post("/journal/photo")
    def photo(note: UUID = Form(...), action: str = Form(...)):
        with api.db() as c:
            if action == "remove":
                c.execute("DELETE FROM photos WHERE note=%s", (note,))
            elif action in ("match", "stop"):
                api.require(c.execute("UPDATE notes SET discover=%s WHERE id=%s AND topic=ANY(%s)",
                                      (action == "match", note, list(STORIES))).rowcount)
                c.execute("DELETE FROM photo_links WHERE note=%s", (note,))
            else:
                raise HTTPException(400)
        return RedirectResponse(f"/journal#j-{note}", 303)
