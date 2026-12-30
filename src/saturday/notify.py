"""Nudges. Every one is kept in the app; with SAT_NTFY_URL set it is also pushed through ntfy.

The Wednesday step must not rely on anyone remembering to open the page, so "options ready"
and "not decided yet" go out as push messages when a notifier is configured.
"""

from __future__ import annotations

import logging
import urllib.error
import urllib.request
from collections.abc import Callable

from .config import Settings
from .db import DB

log = logging.getLogger("saturday.notify")
Post = Callable[[str, bytes, dict[str, str]], None]


def _http_post(url: str, body: bytes, headers: dict[str, str]) -> None:
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(request, timeout=8):  # noqa: S310 (the URL is the installer's own ntfy)
        pass


class Notifier:
    def __init__(self, db: DB, settings: Settings, post: Post | None = None):
        self.db = db
        self.settings = settings
        self._post = post or _http_post

    def send(self, kind: str, title: str, body: str = "", *, path: str = "", dedupe: str | None = None,
             tags: str = "calendar", owner: int = 0, fleeting: bool = False) -> bool:
        """Raise a nudge once. Returns False when this exact one (same dedupe key) already went out."""
        url = f"{self.settings.public_url}{path}" if self.settings.public_url else ""
        row = self.db.add_notification(kind, title, body, url or path, dedupe)
        if row is None:
            return False
        if self.settings.care_enabled and kind in ("summary", "inbox", "wrapup"):
            self.db.run("UPDATE notifications SET read_at=at WHERE id=?", [row])
            return True
        if self.settings.care_enabled and kind in ("daily", "routine"):
            # A time-limited invitation should never become unread work in the bell.
            self.db.run("UPDATE notifications SET read_at=at WHERE id=?", [row])
        topic, token = self.settings.ntfy_url, self.settings.ntfy_token
        if kind == "routine":
            topic, token = self.settings.reminder_topic(owner)
        elif kind == "daily":
            topic, token = self.settings.daily_ntfy_url, self.settings.daily_ntfy_token
        if topic:
            headers = {"Title": title.encode("ascii", "replace").decode(), "Tags": tags}
            if url:
                headers["Click"] = url
            if fleeting:
                # A phone that is offline may already have shown this one. Do not queue a copy for it.
                headers["Cache"] = "no"
            if token:
                headers["Authorization"] = f"Bearer {token}"
            try:
                self._post(topic, body.encode("utf-8"), headers)
                self.db.update("notifications", row, sent=1)
            except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
                log.warning("ntfy push failed (%s)", type(exc).__name__)
        return True
