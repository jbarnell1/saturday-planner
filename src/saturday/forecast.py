"""Forecasts from the National Weather Service (api.weather.gov, no key), one cached per town.

The engine only ever asks "what is the forecast for this town on this date" and gets back a
feels-like temperature, a chance of rain, wind and whether storms are forecast. The planner
never needs the home address: a town's coordinates are enough.
"""

from __future__ import annotations

import json
import logging
import math
import re
import urllib.error
import urllib.request
from collections import Counter
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from . import __version__
from .config import Settings
from .db import DB
from .engine import Forecast

log = logging.getLogger("saturday.forecast")
TTL = timedelta(hours=3)
FAIL_TTL = timedelta(minutes=30)
OUTING_HOURS = range(9, 14)  # the part of the day an outing is outside
Fetch = Callable[[str], dict]


def feels_like(temp_f: float, wind_mph: float, humidity: float | None = None) -> float:
    """Wind chill when it is cold and breezy, heat index when it is hot and humid."""
    if temp_f <= 50 and wind_mph >= 3:
        v = wind_mph ** 0.16
        return round(35.74 + 0.6215 * temp_f - 35.75 * v + 0.4275 * temp_f * v, 1)
    if temp_f >= 80 and humidity is not None and humidity >= 40:
        t, h = temp_f, humidity
        hi = (-42.379 + 2.04901523 * t + 10.14333127 * h - 0.22475541 * t * h - 6.83783e-3 * t * t
              - 5.481717e-2 * h * h + 1.22874e-3 * t * t * h + 8.5282e-4 * t * h * h
              - 1.99e-6 * t * t * h * h)
        return round(max(hi, t), 1)
    return round(temp_f, 1)


def _wind(text: str | None) -> float:
    numbers = [float(n) for n in re.findall(r"\d+(?:\.\d+)?", text or "")]
    return max(numbers) if numbers else 0.0


def _value(field) -> float | None:
    if isinstance(field, dict):
        return field.get("value")
    return field


def summarize_hourly(periods: Iterable[dict], tz: ZoneInfo) -> dict[str, dict]:
    """Hourly periods -> one figure per date, taken over the outing hours."""
    by_day: dict[str, list[dict]] = {}
    for p in periods:
        start = datetime.fromisoformat(p["startTime"]).astimezone(tz)
        if start.hour in OUTING_HOURS:
            by_day.setdefault(start.date().isoformat(), []).append(p)
    out: dict[str, dict] = {}
    for day, hours in by_day.items():
        if len(hours) < 3:
            continue
        feels = [feels_like(p["temperature"], _wind(p.get("windSpeed")), _value(p.get("relativeHumidity")))
                 for p in hours]
        words = Counter(p.get("shortForecast", "") for p in hours).most_common(1)[0][0]
        out[day] = {
            "feels_like": round(sum(feels) / len(feels), 1),
            "precip": max(_value(p.get("probabilityOfPrecipitation")) or 0 for p in hours),
            "wind": max(_wind(p.get("windSpeed")) for p in hours),
            "storms": any("thunder" in p.get("shortForecast", "").lower() for p in hours),
            "summary": words,
        }
    return out


def summarize_daily(periods: Iterable[dict], tz: ZoneInfo) -> dict[str, dict]:
    """Twelve-hour periods, for dates past the end of the hourly forecast."""
    out: dict[str, dict] = {}
    for p in periods:
        if not p.get("isDaytime"):
            continue
        start = datetime.fromisoformat(p["startTime"]).astimezone(tz)
        wind = _wind(p.get("windSpeed"))
        # The daytime figure is the afternoon high. Mornings run cooler.
        out[start.date().isoformat()] = {
            "feels_like": feels_like(p["temperature"] - 6, wind),
            "precip": _value(p.get("probabilityOfPrecipitation")) or 0,
            "wind": wind,
            "storms": "thunder" in (p.get("shortForecast", "") + p.get("detailedForecast", "")).lower(),
            "summary": p.get("shortForecast", ""),
        }
    return out


def demo_forecast(town: str, day: date) -> Forecast:
    """A fixed, plausible forecast for screenshots and the demo: seasonal, never random."""
    normal = 52 + 28 * math.sin((day.timetuple().tm_yday - 105) / 365 * 2 * math.pi)
    wobble = ((day.toordinal() * 7 + len(town) * 3) % 11) - 5
    feels = round(normal + wobble)
    wet = (day.toordinal() + len(town)) % 6 == 0
    return Forecast(feels_like=feels, precip=60 if wet else 10, wind=8 + (day.toordinal() % 5),
                    storms=False, summary="Rain likely" if wet else ("Sunny" if feels > 45 else "Cold and clear"))


class ForecastService:
    def __init__(self, db: DB, settings: Settings, fetch: Fetch | None = None):
        self.db = db
        self.settings = settings
        self._fetch = fetch or self._http_json
        self._memo: dict[str, dict[str, dict]] = {}

    # --- what the engine calls ------------------------------------------------------------

    def get(self, town: str, day: date) -> Forecast | None:
        if self.settings.forecast == "off":
            return None
        if self.settings.forecast == "demo":
            return demo_forecast(town, day)
        data = self._town(town).get(day.isoformat())
        return Forecast(**data) if data else None

    def warm(self, towns: Iterable[str]) -> None:
        """Fetch every town that needs it at once, so planning does not wait town by town."""
        if self.settings.forecast != "nws":
            return
        stale = [t for t in dict.fromkeys(towns) if t and t not in self._memo and self._stale(t)]
        if stale:
            with ThreadPoolExecutor(max_workers=8) as pool:
                list(pool.map(self._town, stale))

    def snapshot(self, town: str, day: date) -> dict | None:
        fc = self.get(town, day)
        return None if fc is None else {
            "feels_like": fc.feels_like, "precip": fc.precip, "wind": fc.wind, "storms": fc.storms,
            "summary": fc.summary,
        }

    # --- cache and fetch ------------------------------------------------------------------

    def _stale(self, town: str) -> bool:
        row = self.db.cached_forecast(town)
        if not row:
            return True
        age = datetime.now(UTC) - datetime.fromisoformat(row["fetched_at"].replace("Z", "+00:00"))
        return age > (TTL if row["data"].get("days") else FAIL_TTL)

    def _town(self, town: str) -> dict[str, dict]:
        if town in self._memo:
            return self._memo[town]
        row = self.db.cached_forecast(town)
        if row and not self._stale(town):
            days = row["data"].get("days", {})
        else:
            days = self._refresh(town)
            if days is None:
                days = row["data"].get("days", {}) if row else {}
        self._memo[town] = days
        return days

    def _refresh(self, town: str) -> dict[str, dict] | None:
        place = self.db.town(town)
        if not place or place["lat"] is None or place["lon"] is None:
            return None
        try:
            links = self._points(town, place["lat"], place["lon"])
            days = summarize_daily(self._fetch(links["forecast"])["properties"]["periods"], self.settings.tz)
            days.update(summarize_hourly(self._fetch(links["hourly"])["properties"]["periods"],
                                         self.settings.tz))
        except (urllib.error.URLError, TimeoutError, KeyError, ValueError, OSError) as exc:
            log.warning("forecast for %s failed: %s", town, exc)
            self.db.save_forecast(town, {"days": {}, "error": str(exc)[:200]})
            return None
        self.db.save_forecast(town, {"days": days})
        return days

    def _points(self, town: str, lat: float, lon: float) -> dict[str, str]:
        key = f"nws_points:{town.lower()}:{lat:.3f},{lon:.3f}"
        cached = self.db.meta(key)
        if cached:
            return json.loads(cached)
        props = self._fetch(f"https://api.weather.gov/points/{lat:.4f},{lon:.4f}")["properties"]
        links = {"forecast": props["forecast"], "hourly": props["forecastHourly"]}
        self.db.set_meta(key, json.dumps(links))
        return links

    def _http_json(self, url: str) -> dict:
        agent = f"saturday-planner/{__version__}"
        if self.settings.contact:
            agent += f" ({self.settings.contact})"
        request = urllib.request.Request(url, headers={"User-Agent": agent, "Accept": "application/geo+json"})
        with urllib.request.urlopen(request, timeout=8) as response:  # noqa: S310 (fixed https host)
            return json.loads(response.read().decode("utf-8"))
