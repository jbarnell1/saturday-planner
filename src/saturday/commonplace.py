"""Narrow, owner-only bridge. No passthrough URLs or response bodies on errors."""

import http.client
import json
import socket

from fastapi import Form, HTTPException, Request, Response


class Local(http.client.HTTPConnection):
    def connect(self):
        if not hasattr(socket, "AF_UNIX"):
            raise OSError("Unix sockets are unavailable on this platform")
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.host)


def enabled(settings, user):
    return bool(
        settings.commonplace_socket
        and settings.auth in ("tailscale", "local")
        and not settings.demo
        and user["role"] == "planner"
        and settings.context_owner == str(user["id"])
    )


def call(settings, route, payload=None):
    conn = Local(settings.commonplace_socket, timeout=0.35 if route == "brief" else 5)
    try:
        conn.request(
            "POST" if payload else "GET",
            "/v1/" + route,
            json.dumps(payload) if payload else None,
            {"Content-Type": "application/json", "Host": "localhost"},
        )
        resp = conn.getresponse()
        if resp.status in (409, 422):
            raise HTTPException(409, "The entry changed or a field is invalid. Refresh and check it again.")
        if resp.status != 200:
            raise OSError
        data = resp.read(16_777_217)
        if len(data) > 16_777_216:
            raise OSError
        return data if route == "export" else json.loads(data)
    except (ValueError, OSError, http.client.HTTPException) as exc:
        raise HTTPException(503, "Commonplace is unavailable. Try again later.") from exc
    finally:
        conn.close()


def summary(settings, user):
    if not enabled(settings, user):
        return None
    try:
        return call(settings, "brief")
    except HTTPException:
        return {"tip": None, "paused": False}


def register(app, settings, need, page, back):
    def owner(request):
        user = need(request, planner_only=True)
        if not enabled(settings, user):
            raise HTTPException(404, "Not found")
        return user

    private = {"Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY"}

    @app.get("/commonplace")
    def home(request: Request):
        user = owner(request)
        data = call(settings, "home")
        notes = {n["id"]: n for n in data["notes"]}
        for n in notes.values():
            n["related"] = []
        for edge in data["links"]:
            a, b = edge["a"], edge["b"]
            notes[a]["related"].append(b)
            notes[b]["related"].append(a)
        response = page(request, "commonplace.html", user, library=data, by_id=notes)
        response.headers.update(private)
        return response

    @app.post("/commonplace")
    def change(
        request: Request,
        action: str = Form(...),
        source: str = Form(""),
        version: int = Form(0),
        id: str = Form(""),
        other: str = Form(""),
        title: str = Form(""),
        body: str = Form(""),
        topic: str = Form(""),
        due: str = Form(""),
    ):
        owner(request)
        host = request.headers.get("host", "")
        allowed = {"https://" + host}
        if request.url.hostname in ("localhost", "127.0.0.1", "testserver"):
            allowed.add("http://" + host)
        if request.headers.get("origin") not in allowed:
            raise HTTPException(403, "Open this form in Saturday.")
        call(
            settings,
            "change",
            dict(
                action=action,
                source=source,
                version=version,
                id=id or None,
                other=other or None,
                title=title,
                body=body,
                topic=topic,
                due=due or None,
            ),
        )
        anchor = "sources" if action in ("enable", "revoke") else "notes"
        return back(request, "/commonplace#" + anchor, message="Updated.")

    @app.get("/commonplace/export")
    def export(request: Request):
        owner(request)
        return Response(
            call(settings, "export"),
            media_type="application/zip",
            headers={**private, "Content-Disposition": 'attachment; filename="Commonplace.zip"'},
        )
