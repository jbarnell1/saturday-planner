"""US federal holidays, computed locally. No network, no data file."""

from __future__ import annotations

from datetime import date, timedelta
from functools import lru_cache


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    return first + timedelta(days=offset + 7 * (n - 1))


def _last_weekday(year: int, month: int, weekday: int) -> date:
    nxt = date(year + (month == 12), month % 12 + 1, 1)
    last = nxt - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def _observed(day: date) -> date:
    if day.weekday() == 5:
        return day - timedelta(days=1)
    if day.weekday() == 6:
        return day + timedelta(days=1)
    return day


@lru_cache(maxsize=32)
def federal_holidays(year: int) -> dict[date, str]:
    """Actual dates and, where they differ, the observed weekday too."""
    fixed = {
        date(year, 1, 1): "New Year's Day",
        date(year, 6, 19): "Juneteenth",
        date(year, 7, 4): "Independence Day",
        date(year, 11, 11): "Veterans Day",
        date(year, 12, 25): "Christmas Day",
    }
    out: dict[date, str] = {}
    for day, name in fixed.items():
        out[day] = name
        if _observed(day) != day:
            out[_observed(day)] = f"{name} (observed)"
    out[_nth_weekday(year, 1, 0, 3)] = "Martin Luther King Jr. Day"
    out[_nth_weekday(year, 2, 0, 3)] = "Presidents' Day"
    out[_last_weekday(year, 5, 0)] = "Memorial Day"
    out[_nth_weekday(year, 9, 0, 1)] = "Labor Day"
    out[_nth_weekday(year, 10, 0, 2)] = "Columbus Day"
    out[_nth_weekday(year, 11, 3, 4)] = "Thanksgiving Day"
    return dict(sorted(out.items()))


def holiday_name(day: date) -> str | None:
    return federal_holidays(day.year).get(day)


def holiday_weekend(saturday: date) -> str | None:
    """The holiday that makes this Saturday's weekend a long one, if any.

    A holiday on Friday, Saturday, Sunday or Monday counts, and so does Thanksgiving (the
    Saturday after it).
    """
    for offset in (-2, -1, 0, 1, 2):
        day = saturday + timedelta(days=offset)
        name = holiday_name(day)
        if not name:
            continue
        if offset == -2 and "Thanksgiving" not in name:
            continue
        return name.replace(" (observed)", "")
    return None


def month_has_holiday_weekend(year: int, month: int) -> str | None:
    day = date(year, month, 1)
    while day.month == month:
        if day.weekday() == 5:
            name = holiday_weekend(day)
            if name:
                return name
        day += timedelta(days=1)
    return None
