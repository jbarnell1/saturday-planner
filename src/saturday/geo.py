"""Where home is, and how long the drive is to each town.

Both come from OpenStreetMap services, which need no key and whose results may be kept:
Nominatim finds a town from its name or a ZIP, and OSRM works out the driving time. Google's
routing terms do not allow its results to be stored, which is why this is not done there.

Both public servers ask for light, non-commercial use, so the app only calls them when a person
asks (setting the home town, adding a town, pressing "work out drive times"), never on a
schedule, and keeps what comes back. Only town names and town-level coordinates are sent.
Either address can be changed (SAT_NOMINATIM_URL, SAT_OSRM_URL) or emptied to switch it off.
"""

from __future__ import annotations

import json
import logging
import math
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable

from . import __version__
from .config import Settings

log = logging.getLogger("saturday.geo")
Fetch = Callable[[str, dict], object]
ATTRIBUTION = "Town locations and drive times: OpenStreetMap contributors (Nominatim, OSRM)."


class GeoError(Exception):
    pass


def _http(url: str, headers: dict) -> object:
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=12) as response:  # noqa: S310 (configured https host)
        return json.loads(response.read().decode("utf-8"))


class Geo:
    def __init__(self, settings: Settings, fetch: Fetch | None = None, pause: float = 1.0):
        self.settings = settings
        self._fetch = fetch or _http
        self._pause = pause if fetch is None else 0.0
        self._last = 0.0

    def _get(self, url: str) -> object:
        agent = f"saturday-planner/{__version__}"
        if self.settings.contact:
            agent += f" ({self.settings.contact})"
        wait = self._pause - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)  # both public servers ask for at most one request a second
        self._last = time.monotonic()
        try:
            return self._fetch(url, {"User-Agent": agent, "Accept": "application/json"})
        except urllib.error.HTTPError as exc:
            raise GeoError(f"The lookup service answered {exc.code}.") from exc
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            raise GeoError(f"The lookup service could not be reached: {exc}") from exc

    # --- finding a town -----------------------------------------------------------------------

    def find(self, query: str, country: str = "us") -> list[dict]:
        """Places matching a town name or ZIP, best first: name, a longer label, lat and lon."""
        base = self.settings.nominatim_url
        if not base:
            raise GeoError("Finding towns by name is switched off (SAT_NOMINATIM_URL is empty).")
        params = {"q": query.strip(), "format": "jsonv2", "limit": 5, "addressdetails": 0}
        if country:
            params["countrycodes"] = country
        rows = self._get(f"{base}/search?{urllib.parse.urlencode(params)}")
        out = []
        for row in rows if isinstance(rows, list) else []:
            try:
                lat, lon = round(float(row["lat"]), 3), round(float(row["lon"]), 3)
            except (KeyError, TypeError, ValueError):
                continue
            label = str(row.get("display_name", ""))
            kind = row.get("addresstype") or row.get("type", "")
            parts = [p.strip() for p in label.split(",") if p.strip()]
            name = row.get("name") or (parts[0] if parts else query.strip())
            if kind == "postcode" and len(parts) > 1:
                name = parts[1]  # a ZIP is found as "50010, Ames, Story County, ...": the town is what we want
            out.append({"name": name, "label": label, "lat": lat, "lon": lon, "kind": kind})
        return out

    # --- how long the drive is ----------------------------------------------------------------

    def drive_minutes(self, origin: tuple[float, float], places: list[tuple[float, float]]) -> list[int | None]:
        """Driving minutes from the origin to each place, in order. None where no road goes."""
        base = self.settings.osrm_url
        if not base:
            raise GeoError("Working out drive times is switched off (SAT_OSRM_URL is empty).")
        out: list[int | None] = []
        for start in range(0, len(places), 40):
            chunk = places[start:start + 40]
            points = ";".join(f"{lon:.5f},{lat:.5f}" for lat, lon in [origin, *chunk])
            answer = self._get(f"{base}/table/v1/driving/{points}?sources=0&annotations=duration")
            if not isinstance(answer, dict) or answer.get("code") != "Ok":
                raise GeoError("The routing service could not work out those drives.")
            row = answer["durations"][0][1:]
            out += [None if seconds is None else math.ceil(seconds / 60) for seconds in row]
        return out


def padded(minutes: int | None, percent: int, floor: int) -> int | None:
    """A routing engine's time is door to door with no parking and no children. Add a margin,
    and never plan on less than a few minutes even for somewhere in town."""
    if minutes is None:
        return None
    return max(floor, math.ceil(minutes * (1 + percent / 100)))
