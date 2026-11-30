"""Where home is, and how long the drive is to each town.

Both come from OpenStreetMap services, which need no key and whose results may be kept:
Nominatim finds a town from its name or a ZIP, and Valhalla works out the driving time. Google's
routing terms do not allow its results to be stored, which is why this is not done there.

Valhalla, not OSRM: OSRM's car profile drives at about four fifths of the speed limit, and on
five interstate trips with well-known times it ran 23 to 31 percent long. Valhalla was within
4 percent on the four long ones (D-016).

Both public servers ask for light, fair use, so the app only calls them when a person asks
(setting the home town, adding a town, pressing "work out drive times"), never on a schedule,
at most once a second, and keeps what comes back. Only town names and town-level coordinates
are sent. Either address can be changed (SAT_NOMINATIM_URL, SAT_VALHALLA_URL) or emptied to
switch it off.
"""

from __future__ import annotations

import contextlib
import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable

from . import __version__
from .config import Settings

log = logging.getLogger("saturday.geo")
Fetch = Callable[[str, dict], object]
ATTRIBUTION = "Town locations and drive times: OpenStreetMap contributors (Nominatim, Valhalla)."
# Valhalla's answers for "there is no drive to that place": too far, nothing drivable near the
# point, or no path. Anything else it refuses is a real error.
NO_ROAD = {154, 170, 171, 441, 442, 443, 444}


class GeoError(Exception):
    def __init__(self, message: str, detail: dict | None = None):
        super().__init__(message)
        self.detail = detail or {}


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
            return self._fetch(url, {"User-Agent": agent, "Accept": "application/json",
                                     "X-Client-Id": "saturday-planner"})
        except urllib.error.HTTPError as exc:
            detail: object = {}
            with contextlib.suppress(ValueError, OSError):
                detail = json.loads(exc.read().decode("utf-8"))
            raise GeoError(f"The lookup service answered {exc.code}.",
                           detail if isinstance(detail, dict) else {}) from exc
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
        base = self.settings.valhalla_url
        if not base:
            raise GeoError("Working out drive times is switched off (SAT_VALHALLA_URL is empty).")
        here = (round(origin[0], 3), round(origin[1], 3))
        out: list[int | None] = []
        for lat, lon in places:
            if (round(lat, 3), round(lon, 3)) == here:
                out.append(0)  # the home town itself: nothing to ask
                continue
            # One route per town. The public server's table request stops at 150 km.
            ask = {"locations": [{"lat": origin[0], "lon": origin[1]}, {"lat": lat, "lon": lon}],
                   "costing": "auto", "units": "miles", "directions_type": "none"}
            query = urllib.parse.urlencode({"json": json.dumps(ask, separators=(",", ":"))})
            try:
                answer = self._get(f"{base}/route?{query}")
            except GeoError as exc:
                if exc.detail.get("error_code") in NO_ROAD:
                    out.append(None)
                    continue
                raise
            if isinstance(answer, dict) and answer.get("error_code") in NO_ROAD:
                out.append(None)
                continue
            try:
                seconds = float(answer["trip"]["summary"]["time"])
            except (KeyError, TypeError, ValueError) as exc:
                raise GeoError("The routing service could not work out those drives.") from exc
            out.append(round(seconds / 60))
        return out


def padded(minutes: int | None, percent: int, floor: int) -> int | None:
    """The worked-out time is the plain drive, as a maps app would show it. A household can add
    a margin of its own, and nothing is planned on less than a few minutes even in town."""
    if minutes is None:
        return None
    return max(floor, -(-minutes * (100 + percent) // 100))  # rounded up, in whole numbers
