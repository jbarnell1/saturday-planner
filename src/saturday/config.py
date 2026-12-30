"""Machine settings, read from the environment or an env file.

These are the things that differ per install (where the data lives, how people sign in, where
nudges go, the API key). House rules are not here: they live in the database and are edited on
the Settings page (see rules.py).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo

ENV_PREFIX = "SAT_"


def _read_env_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.is_file():
        return out
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        out[key.strip()] = value
    return out


def _flag(value: str | None, default: bool = False) -> bool:
    if value is None or value == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    host: str = "127.0.0.1"
    port: int = 8060
    base_path: str = ""
    tz_name: str = "America/Chicago"
    # Sign-in: "tailscale" trusts the identity header Tailscale serve adds, "local" uses accounts
    # with passwords, "none" signs everyone in as the first planner (development only).
    auth: str = "local"
    auth_header: str = "Tailscale-User-Login"
    auth_name_header: str = "Tailscale-User-Name"
    secret_key: str = ""
    # Claude. Empty key means the rules engine plans alone.
    api_key: str = ""
    # Google Maps Platform key with "Places API (New)" enabled, and "Routes API" for drive times.
    # Empty: hours are entered by hand and drive times are per town.
    maps_key: str = ""
    # Forecast: "nws" (api.weather.gov, no key), "demo" (fixed, for screenshots) or "off".
    forecast: str = "nws"
    contact: str = ""
    # Nudges through ntfy. Empty URL keeps them in the app only.
    ntfy_url: str = ""
    ntfy_token: str = ""
    daily_ntfy_url: str = ""
    daily_ntfy_token: str = ""
    reminder_topics: dict[int, tuple[str, str]] = field(default_factory=dict, repr=False)
    budget_file: str = ""
    context_file: str = ""
    date_helpers: str = ""
    context_owner: str = ""
    care_enabled: bool = False
    daily_owner: str = ""   # the one planner who reads the daily topic, when there are several
    fuel_file: str = ""
    pickup_week: str = ""
    commonplace_socket: str = ""
    commonplace_url: str = ""
    # OpenStreetMap services for finding a town and working out drive times. Empty switches one off.
    nominatim_url: str = "https://nominatim.openstreetmap.org"
    valhalla_url: str = "https://valhalla1.openstreetmap.de"
    public_url: str = ""
    scheduler: bool = True
    seed_file: str = ""
    demo: bool = False
    extra: dict[str, str] = field(default_factory=dict)

    @property
    def db_path(self) -> Path:
        return self.data_dir / "saturday.sqlite3"

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.tz_name)

    @property
    def claude_enabled(self) -> bool:
        return bool(self.api_key)

    def reminder_topic(self, owner: int) -> tuple[str, str]:
        if self.reminder_topics:
            return self.reminder_topics.get(owner, ("", ""))
        return self.daily_ntfy_url, self.daily_ntfy_token


def load(env: dict[str, str] | None = None) -> Settings:
    """Environment variables win over the env file (SAT_ENV_FILE, default ~/.saturday.env)."""
    env = dict(os.environ if env is None else env)
    file_path = Path(env.get("SAT_ENV_FILE") or Path.home() / ".saturday.env")
    merged = {**_read_env_file(file_path), **env}

    def get(name: str, default: str = "") -> str:
        return merged.get(ENV_PREFIX + name, default)

    base = get("BASE_PATH").rstrip("/")
    if base and not base.startswith("/"):
        base = "/" + base
    reminder_prefix = ENV_PREFIX + "REMINDER_NTFY_URL_"
    topics = {}
    for key, url in merged.items():
        suffix = key.removeprefix(reminder_prefix)
        if key.startswith(reminder_prefix) and suffix.isdecimal() and url:
            topics[int(suffix)] = (url.rstrip("/"), get("REMINDER_NTFY_TOKEN_" + suffix))
    return Settings(
        data_dir=Path(get("DATA_DIR", "./data")),
        host=get("HOST", "127.0.0.1"),
        port=int(get("PORT", "8060")),
        base_path=base,
        tz_name=get("TZ", merged.get("TZ", "America/Chicago")) or "America/Chicago",
        auth=get("AUTH", "local").lower(),
        auth_header=get("AUTH_HEADER", "Tailscale-User-Login"),
        auth_name_header=get("AUTH_NAME_HEADER", "Tailscale-User-Name"),
        secret_key=get("SECRET_KEY"),
        api_key=merged.get("ANTHROPIC_API_KEY", ""),
        maps_key=merged.get("GOOGLE_MAPS_API_KEY", ""),
        forecast=get("FORECAST", "nws").lower(),
        contact=get("CONTACT"),
        ntfy_url=get("NTFY_URL").rstrip("/"),
        ntfy_token=get("NTFY_TOKEN"),
        daily_ntfy_url=get("DAILY_NTFY_URL").rstrip("/"),
        daily_ntfy_token=get("DAILY_NTFY_TOKEN"),
        reminder_topics=topics,
        budget_file=get("BUDGET_FILE"),
        context_file=get("CONTEXT_FILE"),
        date_helpers=get("DATE_HELPERS"),
        context_owner=get("CONTEXT_OWNER"),
        care_enabled=get("CARE_ENABLED") == "1",
        daily_owner=get("DAILY_OWNER"),
        fuel_file=get("FUEL_FILE"),
        pickup_week=get("PICKUP_WEEK"),
        commonplace_socket=get("COMMONPLACE_SOCKET"),
        commonplace_url=get("COMMONPLACE_URL"),
        nominatim_url=get("NOMINATIM_URL", "https://nominatim.openstreetmap.org").rstrip("/"),
        valhalla_url=get("VALHALLA_URL", "https://valhalla1.openstreetmap.de").rstrip("/"),
        public_url=get("PUBLIC_URL").rstrip("/"),
        scheduler=_flag(get("SCHEDULER"), True),
        seed_file=get("SEED_FILE"),
        demo=_flag(get("DEMO"), False),
    )
