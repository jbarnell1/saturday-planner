"""Drive times from Google Maps (Routes API), asked when plans are worked on and never kept.

Google's routing is the most exact there is, and it can route to a place ID, so the answer is
for the place itself and not for its town. Its terms do not allow the answer to be stored, so
this module does not store it: the times are asked for when the planner builds its picture of
the world, held in memory for a few hours so one sitting sees the same numbers, and never
written to the database. The town's own drive time (typed in, or worked out on OpenStreetMap)
is what is kept, and it is what planning falls back on when Google is not available.

Which ideas: active ones that are matched to a Google place, are outside the in-town areas, and
have no drive time typed on the idea itself. Home is a town, not an address, so for a place in
your own town the answer would say little, and those keep the town's time.

One request per place (computeRoutes), a few at a time. The route matrix would do it in one
request, but Google's no-billing demo keys are not allowed to use it, and both cost the same.

What is sent: the home town's coordinates and one place ID. Nothing else.
"""

from __future__ import annotations

import contextlib
import json
import logging
import urllib.error
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

from .config import Settings
from .db import DB
from .geo import padded
from .places import _http
from .rules import Rules

log = logging.getLogger("saturday.routes")
URL = "https://routes.googleapis.com/directions/v2:computeRoutes"
MASK = "routes.duration"
HOLD_MINUTES = 360  # how long an answer is used, in memory only, before it is asked for again
RETRY_MINUTES = 60  # how long to leave Google alone after it refuses everything
AT_ONCE = 4
Fetch = Callable[[str, str, dict, dict | None], object]


class RoutesError(Exception):
    def __init__(self, message: str, code: int = 0):
        super().__init__(message)
        self.code = code


class Routes:
    def __init__(self, db: DB, settings: Settings, fetch: Fetch | None = None,
                 now: Callable[[], datetime] | None = None):
        self.db = db
        self.settings = settings
        self._fetch = fetch or _http
        self._now = now or datetime.now
        self._held: tuple[tuple, datetime, dict[str, int]] | None = None
        self._retry_at: datetime | None = None
        self.problem = ""

    # --- may it be used -----------------------------------------------------------------------

    def rules(self) -> Rules:
        return Rules(self.db.settings())

    def asked_this_month(self) -> int:
        prefix = self._now().strftime("%Y-%m")
        return int(self.db.value("SELECT SUM(searches) FROM api_usage WHERE job = 'routes' AND at LIKE ?",
                                 [prefix + "%"], 0) or 0)

    def available(self) -> tuple[bool, str]:
        rules = self.rules()
        if not self.settings.maps_key:
            return False, "no Google Maps key is set"
        if not rules.google_drive_times:
            return False, "drive times from Google Maps are switched off"
        if rules.home_lat is None or rules.home_lon is None:
            return False, "the home town is not set"
        if self.asked_this_month() >= rules.routes_monthly_cap:
            return False, f"this month's {rules.routes_monthly_cap} drive-time lookups are used"
        return True, ""

    def working(self) -> bool:
        """Are plans being built on Google's drive times right now? Decides whether to credit them."""
        return self.available()[0] and bool(self._held and self._held[2])

    # --- the answer ---------------------------------------------------------------------------

    def drives(self) -> dict[int, int]:
        """Minutes from home for each idea Google can route to, by idea id. Empty when Google is
        not available: planning then uses the town's drive time, as it does for every other idea."""
        ok, _ = self.available()
        if not ok:
            return {}
        rules = self.rules()
        wanted = {
            idea["id"]: idea["place_id"] for idea in self.db.ideas(["active"])
            if idea.get("place_id") and idea.get("drive") is None
            and (idea.get("region") or idea["town"] or "") not in rules.in_town_regions
        }
        if not wanted:
            return {}
        now = self._now()
        key = (rules.home_lat, rules.home_lon, tuple(sorted(set(wanted.values()))))
        if self._held and self._held[0] == key and now - self._held[1] < timedelta(minutes=HOLD_MINUTES):
            minutes = self._held[2]
        elif self._retry_at and now < self._retry_at:
            return {}
        else:
            places = list(key[2])
            room = rules.routes_monthly_cap - self.asked_this_month()
            try:
                minutes = self._ask((rules.home_lat, rules.home_lon), places[:room])
            except RoutesError as exc:
                self.problem, self._held = str(exc), None
                self._retry_at = now + timedelta(minutes=RETRY_MINUTES)
                log.warning("drive times from Google Maps: %s", exc)
                return {}
            self._retry_at, self._held = None, (key, now, minutes)
        return {
            idea_id: padded(minutes[place], rules.drive_padding_percent, rules.min_drive_minutes)
            for idea_id, place in wanted.items() if place in minutes
        }

    def _ask(self, origin: tuple[float, float], place_ids: list[str]) -> dict[str, int]:
        """Ask about each place. A place Google cannot route to, or no longer knows, is left out.
        If nothing at all could be asked, that is an error; if only some could, the rest keep
        the town's time and the reason is noted."""
        with ThreadPoolExecutor(max_workers=AT_ONCE) as pool:
            results = list(pool.map(lambda place: self._one(origin, place), place_ids))
        out = {place: result for place, result in zip(place_ids, results, strict=True) if isinstance(result, int)}
        failed = [result for result in results if isinstance(result, RoutesError)]
        answered = len(results) - len(failed)
        if answered:
            self.db.add_usage(job="routes", model="compute-routes", searches=answered)
        if failed and not out:
            raise failed[0]
        self.problem = f"{len(failed)} of {len(results)} places could not be asked about. {failed[0]}" if failed else ""
        return out

    def _one(self, origin: tuple[float, float], place_id: str) -> int | None | RoutesError:
        """Minutes to one place; None when there is no drive to it or Google does not know the
        place; the error when the request itself could not be made."""
        body = {
            "origin": {"location": {"latLng": {"latitude": origin[0], "longitude": origin[1]}}},
            "destination": {"placeId": place_id},
            "travelMode": "DRIVE",
            "routingPreference": "TRAFFIC_UNAWARE",  # the plain drive, and the cheaper kind of request
        }
        headers = {"X-Goog-Api-Key": self.settings.maps_key, "X-Goog-FieldMask": MASK,
                   "Content-Type": "application/json"}
        try:
            answer = self._fetch("POST", URL, headers, body)
        except urllib.error.HTTPError as exc:
            detail = ""
            with contextlib.suppress(ValueError, OSError, AttributeError):
                detail = json.loads(exc.read().decode("utf-8")).get("error", {}).get("message", "")
            if exc.code in (400, 404):
                log.warning("Google Maps cannot route to place %s: %s", place_id, detail)
                return None
            if exc.code == 403:
                return RoutesError("Google Maps refused the request. Enable the Routes API for the key's "
                                   "project, and allow it in the key's API restrictions.", 403)
            if exc.code == 429:
                return RoutesError("Google's limit for today was reached.", 429)
            return RoutesError(f"Google Maps answered {exc.code}. {detail}".strip(), exc.code)
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            return RoutesError(f"Google Maps could not be reached: {exc}")
        try:
            seconds = float(str(answer["routes"][0]["duration"]).rstrip("s"))
        except (KeyError, IndexError, TypeError, ValueError):
            return None  # an empty answer: there is no drive to that place
        return round(seconds / 60)
