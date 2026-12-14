"""Narrow, owner-only bridge. No passthrough URLs or response bodies on errors."""

import http.client
import json
import socket
from urllib.parse import urlsplit

from fastapi import HTTPException, Request
from fastapi.responses import RedirectResponse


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


def summary(settings, user):
    if not enabled(settings, user):
        return None
    conn = Local(settings.commonplace_socket, timeout=0.35)
    try:
        conn.request("GET", "/v1/brief", headers={"Host": "localhost"})
        resp = conn.getresponse()
        if resp.status == 200:
            result = json.loads(resp.read(8192))
            if isinstance(result, dict) and isinstance(result.get("paused"), bool):
                return result
    except (ValueError, OSError, http.client.HTTPException):
        pass
    finally:
        conn.close()
    return {"tip": None, "paused": False}


def register(app, settings, need):
    @app.get("/commonplace")
    def open_library(request: Request):
        user = need(request, planner_only=True)
        url = urlsplit(settings.commonplace_url)
        if not enabled(settings, user) or url.scheme != "https" or not url.hostname or url.username:
            raise HTTPException(404, "Not found")
        return RedirectResponse(
            settings.commonplace_url,
            status_code=303,
            headers={"Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer"},
        )
