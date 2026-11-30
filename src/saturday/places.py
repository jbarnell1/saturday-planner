"""Opening hours and addresses from Google Maps (Places API, New), so nobody has to type them in.

What is kept, and for how long, follows Google's rules for Places data: the place ID is stored
for good, everything else (hours, address, status) is a short-lived cache on the idea that is
looked up again every week and dropped when it goes stale. Wherever that data is shown it is
credited to Google Maps and links to the place there.

Only a place's name and its town (with the town's coordinates as a hint) are ever sent.
"""

from __future__ import annotations

import contextlib
import json
import logging
import re
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import date, timedelta

from .config import Settings
from .db import DB
from .rules import Rules, hhmm

log = logging.getLogger("saturday.places")
BASE = "https://places.googleapis.com/v1"
FIELDS = ("id,displayName,formattedAddress,businessStatus,regularOpeningHours,currentOpeningHours,"
          "websiteUri,googleMapsUri,primaryType,types")
GOOGLE_DAYS = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"]  # Google counts from Sunday
FILLER = {"the", "and", "of", "at", "in", "a", "an", "co", "inc", "llc", "ltd"}
# An idea named for something you do, not somewhere you go, has no one place to look up.
ACTIVITIES = {"stroll", "loop", "walk", "paddle"}
# Google answers some searches with the town or the district itself. That is not a venue.
AREAS = {"locality", "sublocality", "neighborhood", "political", "route", "postal_code",
         "administrative_area_level_1", "administrative_area_level_2", "administrative_area_level_3"}
Fetch = Callable[[str, str, dict, dict | None], dict]


class PlacesError(Exception):
    pass


def _http(method: str, url: str, headers: dict, body: dict | None) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(request, timeout=10) as response:  # noqa: S310 (fixed https host)
        return json.loads(response.read().decode("utf-8"))


def _word_list(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in FILLER and len(w) > 1]


def _words(text: str) -> set[str]:
    return set(_word_list(text))


def venue_part(idea_name: str) -> str:
    """The part of an idea's name that names the venue: "Kaleidoscope, Crown Center" is
    Kaleidoscope, and "Atchison: Amelia Earhart Hangar Museum" is the museum."""
    name = idea_name.split(":", 1)[1] if ":" in idea_name else idea_name
    return name.split(",", 1)[0].strip()


def is_activity(idea_name: str) -> bool:
    return bool(_words(idea_name) & ACTIVITIES)


def same_place(idea_name: str, google_name: str, types: list[str] | None = None,
               primary_type: str = "", town: str = "") -> bool:
    """Is Google's result the place the idea means? It is better to miss than to link wrongly:
    a wrong link plans on some other place's hours.

    - An idea named for an activity ("Thrift loop", "Main Street stroll") is never linked.
    - A result that is a town or a district, not a venue, is never accepted.
    - Otherwise one name must contain the other. Either every word of the idea's venue name is
      in Google's name ("Watson Museum of History" in "Watson Community Museum-History"). Or
      every word of Google's name, leaving out the town, is in the venue name and covers more
      than half of it. Or Google's name is the start of the venue name ("KidZone" for "KidZone
      at the County Museum") and is not a park standing in for something inside it.
    """
    if is_activity(idea_name) or set(types or []) & AREAS or primary_type in AREAS:
        return False
    venue, google = _word_list(venue_part(idea_name)), _word_list(google_name)
    if not venue or not google:
        return False
    if set(venue) <= set(google):
        return True
    if set(google) <= set(venue) and google[0] == venue[0] and primary_type != "park":
        return True
    # "Maple Falls Zoo" is not "Zoo Lights" just because the town's name drops out.
    local = [w for w in google if w not in _words(town)]
    return bool(local) and set(local) <= set(venue) and len(set(local)) / len(set(venue)) > 0.5


def _span(open_point: dict, close_point: dict | None) -> list[str]:
    start = open_point.get("hour", 0) * 60 + open_point.get("minute", 0)
    if close_point is None:
        return [hhmm(start), "23:59"]
    end = close_point.get("hour", 0) * 60 + close_point.get("minute", 0)
    crosses_midnight = close_point.get("day", open_point.get("day")) != open_point.get("day") or end <= start
    return [hhmm(start), "23:59" if crosses_midnight else hhmm(end)]


def _widen(spans: dict, key: str, span: list[str]) -> None:
    """A place that closes for lunch has two periods in a day. Planning uses first open to last close."""
    if key in spans and spans[key]:
        spans[key] = [min(spans[key][0], span[0]), max(spans[key][1], span[1])]
    else:
        spans[key] = span


def weekly_hours(opening: dict | None) -> dict | None:
    """Google's regularOpeningHours as this app's hours: {"mon": ["09:00", "17:00"], "sun": None}."""
    periods = (opening or {}).get("periods")
    if not periods:
        return None
    first = periods[0]
    if len(periods) == 1 and "close" not in first and first.get("open", {}).get("hour", 0) == 0:
        return {"default": ["00:00", "23:59"]}  # open around the clock
    hours: dict[str, list[str] | None] = {}
    for period in periods:
        opened = period.get("open") or {}
        if "day" in opened:
            _widen(hours, GOOGLE_DAYS[opened["day"]], _span(opened, period.get("close")))
    return {day: hours.get(day) for day in GOOGLE_DAYS}


def dated_hours(opening: dict | None, today: date) -> dict[str, list[str] | None]:
    """Google's currentOpeningHours as {date: span or None} for today and the six days after.
    This is the one that knows about holiday and special hours."""
    periods = (opening or {}).get("periods")
    if periods is None:
        return {}
    days = {(today + timedelta(days=n)).isoformat(): None for n in range(7)}
    if len(periods) == 1 and "close" not in periods[0]:
        return dict.fromkeys(days, ["00:00", "23:59"])
    for period in periods:
        opened = period.get("open") or {}
        stamp = opened.get("date")
        if not stamp:
            continue
        key = date(stamp["year"], stamp["month"], stamp["day"]).isoformat()
        if key in days:
            _widen(days, key, _span(opened, period.get("close")))
    return days


def snapshot(place: dict, today: date) -> dict:
    """What is cached on an idea from one Places answer."""
    return {
        "fetched_on": today.isoformat(),
        "matched": True,
        "name": (place.get("displayName") or {}).get("text", ""),
        "address": place.get("formattedAddress", ""),
        "status": place.get("businessStatus", ""),
        "hours": weekly_hours(place.get("regularOpeningHours")),
        "dated": dated_hours(place.get("currentOpeningHours"), today),
        "maps_url": place.get("googleMapsUri", ""),
        "website": place.get("websiteUri", ""),
    }


def is_fresh(cache: dict | None, today: date, days: int) -> bool:
    if not cache or not cache.get("fetched_on"):
        return False
    return (today - date.fromisoformat(cache["fetched_on"])).days <= days


def hours_for(cache: dict | None, day: date) -> tuple[bool, list[str] | None]:
    """(known, span) for one date from a cache: dated hours when Google gave them for that
    date, the weekly pattern otherwise. known is False when the cache cannot say."""
    if not cache or not cache.get("matched"):
        return False, None
    dated = cache.get("dated") or {}
    if day.isoformat() in dated:
        return True, dated[day.isoformat()]
    weekly = cache.get("hours")
    if not weekly:
        return False, None
    key = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"][day.weekday()]
    if key in weekly:
        return True, weekly[key]
    if "default" in weekly:
        return True, weekly["default"]
    return False, None


class Places:
    def __init__(self, db: DB, settings: Settings, fetch: Fetch | None = None,
                 today: Callable[[], date] | None = None):
        self.db = db
        self.settings = settings
        self._fetch = fetch or _http
        self._today = today or date.today

    # --- may it be used -----------------------------------------------------------------------

    def rules(self) -> Rules:
        return Rules(self.db.settings())

    def calls_this_month(self) -> int:
        prefix = self._today().strftime("%Y-%m")
        return int(self.db.value("SELECT COUNT(*) FROM api_usage WHERE job = 'places' AND at LIKE ?",
                                 [prefix + "%"], 0))

    def available(self) -> tuple[bool, str]:
        rules = self.rules()
        if not self.settings.maps_key:
            return False, "no Google Maps key is set"
        if not rules.places_enabled:
            return False, "lookups on Google Maps are switched off"
        if self.calls_this_month() >= rules.places_monthly_cap:
            return False, f"this month's {rules.places_monthly_cap} Google Maps lookups are used"
        return True, ""

    # --- the two calls ------------------------------------------------------------------------

    def _call(self, kind: str, method: str, url: str, mask: str, body: dict | None = None) -> dict:
        ok, why = self.available()
        if not ok:
            raise PlacesError(why)
        headers = {"X-Goog-Api-Key": self.settings.maps_key, "X-Goog-FieldMask": mask,
                   "Content-Type": "application/json"}
        self.db.add_usage(job="places", model=kind, at=f"{self._today().isoformat()}T00:00:00")
        try:
            return self._fetch(method, url, headers, body)
        except urllib.error.HTTPError as exc:
            detail = ""
            with contextlib.suppress(ValueError, OSError):
                detail = json.loads(exc.read().decode("utf-8")).get("error", {}).get("message", "")
            raise PlacesError(f"Google Maps answered {exc.code}. {detail}".strip()) from exc
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            raise PlacesError(f"Google Maps could not be reached: {exc}") from exc

    def search(self, name: str, town: str, near: tuple[float, float] | None = None, *,
               trust: bool = False) -> dict | None:
        """The best match for a place by name and town, or None. With trust, Google's top result
        is taken as it is: that is for a person who typed the search and will see what it found."""
        body: dict = {"textQuery": f"{name}, {town}".strip(", "), "pageSize": 3}
        if near:
            body["locationBias"] = {"circle": {"center": {"latitude": near[0], "longitude": near[1]},
                                               "radius": 40000.0}}
        mask = ",".join(f"places.{f}" for f in FIELDS.split(","))
        places = self._call("text-search", "POST", f"{BASE}/places:searchText", mask, body).get("places") or []
        if trust:
            return places[0] if places else None
        return next((p for p in places
                     if same_place(name, (p.get("displayName") or {}).get("text", ""), p.get("types"),
                                   p.get("primaryType", ""), town)), None)

    def details(self, place_id: str) -> dict:
        return self._call("place-details", "GET", f"{BASE}/places/{place_id}", FIELDS)

    # --- ideas --------------------------------------------------------------------------------

    def refresh(self, idea: dict, search_as: str = "") -> dict:
        """Look one idea up and save what came back. Returns the new cache.

        `search_as` is a person's own search words ("Alma Creamery") for an idea Google would
        not otherwise match: the top result is linked and shown, and can be unlinked."""
        today = self._today()
        if idea.get("place_id") and not search_as:
            place = self.details(idea["place_id"])
        else:
            town = self.db.town(idea["town"]) if idea["town"] else None
            near = (town["lat"], town["lon"]) if town and town["lat"] is not None else None
            place = self.search(search_as or idea["name"], idea["town"], near, trust=bool(search_as))
        if not place:
            cache = {"fetched_on": today.isoformat(), "matched": False}
            self.db.update_idea(idea["id"], places=cache, place_id=None)
            return cache
        cache = snapshot(place, today)
        fields: dict = {"place_id": place.get("id") or idea.get("place_id"), "places": cache}
        if cache["hours"] or cache["dated"]:
            fields["verified_on"] = today.isoformat()
        self.db.update_idea(idea["id"], **fields)
        return cache

    def forget_stale(self, days: int = 30) -> int:
        """Drop cached Places answers that are too old to keep. The place ID stays."""
        cutoff = (self._today() - timedelta(days=days)).isoformat()
        dropped = 0
        for idea in self.db.ideas():
            cache = idea.get("places")
            if isinstance(cache, dict) and cache.get("matched") and cache.get("fetched_on", "") < cutoff:
                self.db.update_idea(idea["id"], places={"fetched_on": cache["fetched_on"], "matched": True,
                                                        "expired": True})
                dropped += 1
        return dropped
