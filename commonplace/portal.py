"""Separate entry points for the personal web application and read-only Today feed."""

import os
from pathlib import Path
from urllib.parse import urlsplit

import uvicorn
from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import ValidationError

from . import api, journal, memory, recall
from .knowledge import SOURCES

ROOT = Path(__file__).parent
portal = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
reader = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
reader.get("/v1/brief")(api.summary)
inbox = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)


@inbox.post("/v1/moments")
def copy_moment(moment: memory.Moment):
    with api.db() as conn:
        return memory.save_moment(conn, moment, api.today())


templates = Jinja2Templates(directory=str(ROOT / "templates"))
portal.mount("/static", StaticFiles(directory=str(ROOT / "static")), name="static")


@portal.middleware("http")
async def boundary(request: Request, call_next):
    expected = os.environ.get("CP_LOGIN", "").casefold()
    origin = os.environ.get("CP_ORIGIN", "")
    if (
        not expected
        or [v.casefold() for v in request.headers.getlist("tailscale-user-login")] != [expected]
        or not origin.startswith("https://")
        or "https://" + request.headers.get("host", "") != origin
        or (request.method != "GET" and request.headers.get("origin") != origin)
    ):
        from fastapi.responses import PlainTextResponse

        return PlainTextResponse("Private library", status_code=403, headers={"Cache-Control": "no-store"})
    response = await call_next(request)
    response.headers.update(
        {
            "Cache-Control": "private, no-store",
            "Referrer-Policy": "same-origin",
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; object-src 'none'; "
            "base-uri 'none'; form-action 'self'",
        }
    )
    return response


@portal.get("/healthz")
def health():
    # Keep the same owner boundary as the library. The monitor needs no note or feed data.
    return api.health()


def source_links():
    """Only fixed operator-configured destinations. Never put facts or note data in a URL."""
    links = {}
    for key in (*SOURCES, "immich"):
        url = os.getenv(f"CP_{key.upper()}_URL", "").strip()
        try:
            parsed = urlsplit(url)
            if (parsed.scheme == "https" and parsed.hostname and parsed.username is None
                    and not parsed.query and not parsed.fragment and "\\" not in url
                    and (parsed.port is None or parsed.port > 0)):
                links[key] = url
        except ValueError:
            continue
    return links


journal.register(portal, templates, source_links)


@portal.get("/")
def home(request: Request):
    return render(request)


@portal.post("/ask")
def ask(request: Request, question: str = Form(..., min_length=2, max_length=400)):
    return render(request, question.strip())


def render(request, question=""):
    data = api.home()
    answer, matches = recall.ask(data, question) if question else ("", [])
    for field in ("today", "week"):
        data[field] = data[field].isoformat()
    notes = {n["id"]: n for n in data["notes"]}
    for n in notes.values():
        n["related"] = []
        n["day"] = n["day"].isoformat()
        if n["due"]:
            n["due"] = n["due"].isoformat()
    for r in data["rows"]:
        r["day"] = r["day"].isoformat()
    for edge in data["links"]:
        a, b = edge["a"], edge["b"]
        notes[a]["related"].append(b)
        notes[b]["related"].append(a)
    about = notes.get(request.query_params.get("about"))
    candidates = [n for n in notes.values() if not n.get("until_day") or n["until_day"] >= api.today()]
    for n in candidates:
        n["matches"] = recall.suggestions(n, candidates)
    data["patterns"] = recall.patterns(candidates)
    return templates.TemplateResponse(
        request, "index.html", dict(library=data, by_id=notes, apps=source_links(),
                                    about=about if about and about["topic"] == "People" else None,
                                    answer=answer, matches=matches, question=question)
    )


@portal.post("/")
def change(
    action: str = Form(...),
    source: str = Form(""),
    version: int = Form(0),
    id: str = Form(""),
    other: str = Form(""),
    title: str = Form(""),
    body: str = Form(""),
    topic: str = Form(""),
    due: str = Form(""),
    until_day: str = Form(""),
    inspire: bool = Form(False),
):
    try:
        item = api.Change(
            action=action,
            source=source,
            version=version,
            id=id or None,
            other=other or None,
            title=title,
            body=body,
            topic=topic,
            due=due or None,
            until_day=until_day or None,
            inspire=inspire,
        )
    except ValidationError as exc:
        raise HTTPException(422, "Invalid fields") from exc
    api.change(item)
    anchor = "sources" if action in ("enable", "revoke") else "notes"
    if action == "discard":
        anchor = "imports"
    return RedirectResponse("/#" + anchor, status_code=303)


@portal.get("/export")
def export():
    response = api.export()
    response.headers["Content-Disposition"] = 'attachment; filename="Commonplace.zip"'
    return response


if __name__ == "__main__":
    if os.environ.get("CP_ROLE") in ("brief", "inbox"):
        writing = os.environ["CP_ROLE"] == "inbox"
        path = Path("/run/brief/moments.sock" if writing else "/run/brief/api.sock")
        path.unlink(missing_ok=True)
        uvicorn.run(inbox if writing else reader, uds=str(path), access_log=False)
    else:
        uvicorn.run(portal, host="0.0.0.0", port=8080, access_log=False, proxy_headers=False)
