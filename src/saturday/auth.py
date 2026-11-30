"""Who is asking. Every request and every piece of feedback is tied to a person.

Three modes (SAT_AUTH):
  tailscale  trust the identity header that Tailscale serve adds. The app must then be
             reachable only through serve (it listens on loopback inside the sidecar).
  local      simple accounts with a password and a signed cookie.
  none       development only: everyone is the first planner.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import time

from .config import Settings
from .db import DB

COOKIE = "sat_session"
SESSION_DAYS = 90
_SCRYPT = {"n": 2**14, "r": 8, "p": 1, "dklen": 32}


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT)
    return "scrypt$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(digest).decode()


def check_password(password: str, stored: str | None) -> bool:
    if not stored or not stored.startswith("scrypt$"):
        return False
    try:
        _, salt, digest = stored.split("$")
        got = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), **_SCRYPT)
        return hmac.compare_digest(got, base64.b64decode(digest))
    except (ValueError, TypeError):
        return False


def secret_key(settings: Settings, db: DB) -> bytes:
    """The cookie signing key: from the environment, or made once and kept in the database."""
    if settings.secret_key:
        return settings.secret_key.encode()
    key = db.meta("secret_key")
    if not key:
        key = secrets.token_hex(32)
        db.set_meta("secret_key", key)
    return key.encode()


def sign_session(user_id: int, key: bytes, now: float | None = None) -> str:
    expires = int((now or time.time()) + SESSION_DAYS * 86400)
    body = f"{user_id}.{expires}"
    mac = hmac.new(key, body.encode(), hashlib.sha256).hexdigest()
    return f"{body}.{mac}"


def read_session(token: str | None, key: bytes, now: float | None = None) -> int | None:
    if not token:
        return None
    try:
        user_id, expires, mac = token.split(".")
        body = f"{user_id}.{expires}"
        good = hmac.new(key, body.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(mac, good) or int(expires) < (now or time.time()):
            return None
        return int(user_id)
    except (ValueError, TypeError):
        return None


def current_user(settings: Settings, db: DB, headers, cookies) -> dict | None:
    """The signed-in person, or None. Unknown tailnet identities are not let in: the planner
    adds people on the Settings page."""
    if settings.auth == "none":
        users = db.users()
        planners = [u for u in users if u["role"] == "planner"]
        want = cookies.get("sat_dev_user")
        if want:
            match = next((u for u in users if str(u["id"]) == want), None)
            if match:
                return match
        return planners[0] if planners else None
    if settings.auth == "tailscale":
        identity = headers.get(settings.auth_header)
        if not identity:
            return None
        user = db.user_by_identity(identity)
        if user is None and not db.users():
            # The first person through the door on a fresh install is the planner.
            name = headers.get(settings.auth_name_header) or identity.split("@")[0]
            db.upsert_user(name, "planner", identity)
            user = db.user_by_identity(identity)
        return user
    user_id = read_session(cookies.get(COOKIE), secret_key(settings, db))
    return db.user(user_id) if user_id else None
