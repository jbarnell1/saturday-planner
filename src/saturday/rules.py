"""House rules: every one is a setting with a default, editable without a code change.

The list below is the single source of truth. The database stores only the values someone has
changed; everything else falls back to the default here.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import time
from typing import Any

# kind: money | int | float | time | bool | text | list | when | json


@dataclass(frozen=True)
class RuleSpec:
    key: str
    default: Any
    kind: str
    group: str
    label: str
    help: str = ""


SPECS: list[RuleSpec] = [
    # Budget
    RuleSpec("monthly_budget", 150.0, "money", "Budget", "Monthly budget",
             "Admissions, coffee, treats and lunch on outings."),
    RuleSpec("count_gas", False, "bool", "Budget", "Count gas in the budget",
             "Off: gas sits outside the monthly budget."),
    RuleSpec("gas_per_drive_minute", 0.12, "float", "Budget", "Gas cost per minute of driving",
             "Only used when gas is counted."),
    RuleSpec("children_pay", True, "bool", "Budget", "Both children pay child admission",
             "Family cost means 2 adults and 2 children."),
    RuleSpec("pass_cost_in_budget", False, "bool", "Budget", "Pass purchases come out of the budget",
             "On: buying a pass counts against the month it starts."),
    RuleSpec("lunch_cost", 35.0, "money", "Budget", "Lunch out, family cost",
             "Used when a nap-stretch day has no food stop in the idea bank."),
    RuleSpec("cheap_threshold", 10.0, "money", "Budget", "Counts as cheap up to",
             "Free and cheap ideas rank first."),
    RuleSpec("pass_save_threshold", 10.0, "money", "Budget", "Spend a pass visit only to save at least",
             "Below this, a membership discount is used and the once-a-year pass visit is kept."),
    # Outing window
    RuleSpec("leave_earliest", "08:00", "time", "Outing window", "Leave no earlier than"),
    RuleSpec("leave_latest", "09:00", "time", "Outing window", "Leave no later than"),
    RuleSpec("home_by", "13:00", "time", "Outing window", "Home by", "Nap starts then."),
    RuleSpec("grace_home_by", "13:30", "time", "Outing window", "Home by, with grace",
             "Applies to trips in the grace regions only."),
    RuleSpec("grace_regions", [], "list", "Outing window", "Grace regions",
             "Regions that get the later home-by time."),
    RuleSpec("stretch_home_by", "16:30", "time", "Outing window", "Nap-stretch days: home by",
             "The nap happens in the car or is skipped."),
    RuleSpec("between_stops_minutes", 15, "int", "Outing window", "Minutes between stops"),
    RuleSpec("max_wait_minutes", 10, "int", "Outing window", "Longest wait for a door to open"),
    RuleSpec("lunch_minutes", 45, "int", "Outing window", "Minutes for lunch"),
    RuleSpec("afternoon_start", "15:30", "time", "Other dates", "Afternoon window starts"),
    RuleSpec("afternoon_end", "18:00", "time", "Other dates", "Afternoon window ends"),
    RuleSpec("evening_start", "17:00", "time", "Other dates", "Evening window starts"),
    RuleSpec("evening_end", "20:00", "time", "Other dates", "Evening window ends"),
    RuleSpec("full_day_start", "08:00", "time", "Other dates", "Full day starts"),
    RuleSpec("full_day_end", "18:00", "time", "Other dates", "Full day ends"),
    # Shape of the month
    RuleSpec("nap_stretch_per_month", 2, "int", "Month", "Nap-stretch days per month, at most"),
    RuleSpec("nap_stretch_busy_month", 1, "int", "Month", "Nap-stretch days in a busy month",
             "A month with a holiday weekend or blackout dates."),
    RuleSpec("out_of_town_min", 1, "int", "Month", "Out-of-town Saturdays per month, at least"),
    RuleSpec("out_of_town_max", 2, "int", "Month", "Out-of-town Saturdays per month, at most"),
    RuleSpec("in_town_regions", ["Home"], "list", "Month", "Regions that count as in town",
             "Everything else counts toward the out-of-town Saturdays."),
    RuleSpec("adult_stop_required", True, "bool", "Month", "Out of town needs an adult stop",
             "A coffee shop, thrift or antique store, garden or bakery."),
    RuleSpec("kids_only_exception", True, "bool", "Month", "Allow kids-only when the kid stop is new"),
    RuleSpec("repeat_weeks", 8, "int", "Month", "No repeat inside this many weeks"),
    RuleSpec("options_per_week", 2, "int", "Month", "Options each week",
             "One nap-safe plan and one nap-stretch plan."),
    RuleSpec("fill_second_option", True, "bool", "Month", "Offer a second nap-safe plan",
             "When the nap-stretch allowance is used up."),
    # Weather
    RuleSpec("weather_backup", True, "bool", "Weather", "Attach an indoor backup to outdoor plans"),
    RuleSpec("outdoor_min_feels_like", 40, "int", "Weather", "Outdoor stops need a feels-like of at least"),
    RuleSpec("outdoor_max_precip", 40, "int", "Weather", "Outdoor stops need a chance of rain under"),
    # Ranking
    RuleSpec("w_new_main", 3.0, "float", "Ranking", "Main stop is new to the family"),
    RuleSpec("w_new_adult", 1.5, "float", "Ranking", "Adult stop is new"),
    RuleSpec("w_cost", 2.0, "float", "Ranking", "Lower cost"),
    RuleSpec("w_cheap", 1.0, "float", "Ranking", "Free or cheap"),
    RuleSpec("w_category", 1.0, "float", "Ranking", "Different category from the last two Saturdays"),
    RuleSpec("w_pass", 1.5, "float", "Ranking", "Uses a pass or membership visit"),
    RuleSpec("w_rating", 1.0, "float", "Ranking", "Past rating, for a repeat"),
    RuleSpec("w_forecast", 4.0, "float", "Ranking", "Forecast fit inside 7 days"),
    RuleSpec("w_favorite", 0.5, "float", "Ranking", "Marked as a favorite"),
    RuleSpec("w_learned", 1.0, "float", "Ranking", "Learned notes"),
    RuleSpec("w_drive", 0.5, "float", "Ranking", "Less time in the car",
             "Taken off for each hour of round-trip driving."),
    RuleSpec("wildcard_every", 4, "int", "Ranking", "One option in this many is a wildcard",
             "A wildcard ignores the learned notes, so new things keep getting tried."),
    RuleSpec("note_min_evidence", 3, "int", "Ranking", "Events a learned note needs before it counts"),
    # Upkeep
    RuleSpec("verify_months", 6, "int", "Upkeep", "Re-verify an idea after this many months"),
    RuleSpec("assumed_open", "09:00", "time", "Upkeep", "Unchecked indoor places: assume open from",
             "Used until someone enters real hours. The plan is flagged, and hours must be confirmed "
             "before it can be marked discussed."),
    RuleSpec("assumed_close", "17:00", "time", "Upkeep", "Unchecked indoor places: assume open until"),
    RuleSpec("pass_warn_days", 60, "int", "Upkeep", "Warn this many days before a pass expires"),
    # Family, as much as planning needs and no more
    RuleSpec("home_town", "Home", "text", "Family", "Home town", "Named in prompts. Never the address."),
    RuleSpec("home_lat", None, "coord", "Home base", "Home latitude",
             "The town is enough. Used to work out drive times and never sent to Claude."),
    RuleSpec("home_lon", None, "coord", "Home base", "Home longitude"),
    RuleSpec("drive_padding_percent", 0, "int", "Home base", "Add this percent to worked-out drive times",
             "Worked-out times are the plain drive, close to what a maps app shows. Add a cushion if you want one."),
    RuleSpec("min_drive_minutes", 10, "int", "Home base", "Shortest drive to plan on, in minutes",
             "For places in your own town."),
    RuleSpec("family", [], "json", "Family", "Family members",
             "First names and ages only, for example [{\"name\": \"Alex\", \"role\": \"adult\"}]."),
    RuleSpec("household_sees_options", False, "bool", "Family", "Household role sees proposed options",
             "Off: only the discussed plan shows on the household page."),
    RuleSpec("household_chat", False, "bool", "Family", "Household role can use the planning chat"),
    # Schedule
    RuleSpec("plan_at", "wed 06:00", "when", "Schedule", "Build the options"),
    RuleSpec("undecided_at", "thu 12:00", "when", "Schedule", "Not decided yet: warn and nudge"),
    RuleSpec("discuss_by", "thu 18:00", "when", "Schedule", "Discuss by"),
    RuleSpec("forecast_at", "thu 18:00, fri 18:00", "when", "Schedule", "Re-check the forecast"),
    RuleSpec("wrapup_at", "sun 09:00", "when", "Schedule", "Remind about wrap-up"),
    RuleSpec("reflect_at", "sun 21:00", "when", "Schedule", "Reflection"),
    RuleSpec("discover_at", "mon 07:00", "when", "Schedule", "Discovery"),
    RuleSpec("verify_at", "tue 05:00", "when", "Schedule", "Look up hours and prices",
             "Before Wednesday's options, so they are built on this week's hours."),
    RuleSpec("summary_at", "1 08:00", "when", "Schedule", "Monthly summary",
             "Day of the month, then the time."),
    # Claude
    RuleSpec("model_plan", "claude-sonnet-5-5", "text", "Claude", "Weekly plan model"),
    RuleSpec("model_chat", "claude-sonnet-5-5", "text", "Claude", "Conversation model"),
    RuleSpec("model_reflect", "claude-sonnet-5-5", "text", "Claude", "Reflection model"),
    RuleSpec("model_surprise", "claude-haiku-5-5", "text", "Claude", "Surprise me model"),
    RuleSpec("model_discover", "claude-haiku-5-5", "text", "Claude", "Discovery model"),
    RuleSpec("api_cap", 5.0, "money", "Claude", "Monthly API spend cap",
             "At the cap no further API calls are made and the rules engine plans alone."),
    RuleSpec("web_search_max_uses", 5, "int", "Claude", "Web searches per discovery run"),
    RuleSpec("discovery_enabled", False, "bool", "Claude", "Run discovery each week",
             "Needs web search switched on for the API account."),
    # Looking things up, so nobody has to type them in
    RuleSpec("places_enabled", True, "bool", "Lookups", "Look up hours and addresses on Google Maps",
             "Needs GOOGLE_MAPS_API_KEY. Only the place name and its town are sent."),
    RuleSpec("places_auto_confirm", True, "bool", "Lookups", "Google's hours for the date count as confirmed",
             "Off: a person still taps to confirm each stop's hours before a plan is marked discussed."),
    RuleSpec("places_monthly_cap", 800, "int", "Lookups", "Google Maps lookups per month, at most",
             "Google gives 1,000 free lookups of each kind a month. This keeps the planner under that."),
    RuleSpec("places_fresh_days", 10, "int", "Lookups", "Trust looked-up hours for this many days",
             "After that they are looked up again, and dropped if they cannot be."),
    RuleSpec("google_drive_times", True, "bool", "Lookups", "Ask Google Maps for the drive to each linked place",
             "Asked when plans are worked on and never saved. Needs the Routes API on the same key. Sends the "
             "home town's location and place IDs. Places in your own town keep the town's time."),
    RuleSpec("routes_monthly_cap", 6000, "int", "Lookups", "Drive-time lookups on Google Maps per month, at most",
             "One for each matched place, each time they are asked. Google gives 10,000 a month free."),
    RuleSpec("price_lookup_enabled", True, "bool", "Lookups", "Let Claude search the web for admission prices",
             "For ideas with no known price. About one cent a search."),
    RuleSpec("price_lookups_per_run", 8, "int", "Lookups", "Prices to look up each week, at most"),
    RuleSpec("prices", {
        "claude-sonnet-5-5": {"input": 2.0, "output": 10.0, "cache_read": 0.10, "cache_write": 2.5},
        "claude-haiku-5-5": {"input": 0.10, "output": 0.50, "cache_read": 0.01, "cache_write": 0.125},
        "web_search_per_1000": 10.0,
    }, "json", "Claude", "Prices per million tokens", "Used for the usage table and the cap."),
]

BY_KEY = {s.key: s for s in SPECS}
GROUPS: list[str] = list(dict.fromkeys(s.group for s in SPECS))
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
_TIME = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


def parse_time(value: str) -> time:
    m = _TIME.match(str(value).strip())
    if not m:
        raise ValueError(f"not a time: {value!r}")
    return time(int(m.group(1)), int(m.group(2)))


def minutes(value: str | time) -> int:
    t = value if isinstance(value, time) else parse_time(value)
    return t.hour * 60 + t.minute


def hhmm(total_minutes: int) -> str:
    total_minutes = max(0, min(int(total_minutes), 23 * 60 + 59))
    return f"{total_minutes // 60:02d}:{total_minutes % 60:02d}"


def parse_when(value: str) -> list[tuple[str, int]]:
    """'thu 18:00, fri 18:00' -> [('thu', 1080), ('fri', 1080)]. A number is a day of the month."""
    out: list[tuple[str, int]] = []
    for part in str(value).split(","):
        part = part.strip().lower()
        if not part:
            continue
        day, _, clock = part.partition(" ")
        if day not in DAYS and not (day.isdigit() and 1 <= int(day) <= 28):
            raise ValueError(f"not a day: {day!r}")
        out.append((day, minutes(clock)))
    if not out:
        raise ValueError("empty schedule")
    return out


def coerce(spec: RuleSpec, raw: Any) -> Any:
    """Turn a form value (or a stored one) into the rule's type. Raises ValueError when it is not valid."""
    kind = spec.kind
    if kind == "bool":
        if isinstance(raw, bool):
            return raw
        return str(raw).strip().lower() in {"1", "true", "yes", "on"}
    if kind in {"money", "float"}:
        value = float(str(raw).replace("$", "").strip())
        if value < 0:
            raise ValueError(f"{spec.label}: cannot be negative")
        return value
    if kind == "int":
        value = int(str(raw).strip())
        if value < 0:
            raise ValueError(f"{spec.label}: cannot be negative")
        return value
    if kind == "time":
        return parse_time(str(raw)).strftime("%H:%M")
    if kind == "when":
        parse_when(str(raw))
        return str(raw).strip().lower()
    if kind == "coord":
        if raw is None or str(raw).strip() == "":
            return None
        value = float(str(raw).strip())
        if not -180 <= value <= 180:
            raise ValueError(f"{spec.label}: not a coordinate")
        return round(value, 3)
    if kind == "list":
        if isinstance(raw, list):
            return [str(x).strip() for x in raw if str(x).strip()]
        return [x.strip() for x in str(raw).split(",") if x.strip()]
    if kind == "json":
        return json.loads(raw) if isinstance(raw, str) else raw
    return str(raw).strip()


class Rules:
    """The house rules as attributes: rules.monthly_budget, rules.home_by, and so on."""

    def __init__(self, overrides: dict[str, Any] | None = None):
        self._values = {s.key: s.default for s in SPECS}
        for key, value in (overrides or {}).items():
            if key in BY_KEY:
                self._values[key] = coerce(BY_KEY[key], value)

    def __getattr__(self, name: str) -> Any:
        try:
            return self.__dict__["_values"][name]
        except KeyError as exc:
            raise AttributeError(name) from exc

    def get(self, name: str) -> Any:
        return self._values[name]

    def minutes(self, name: str) -> int:
        return minutes(self._values[name])

    def with_(self, **changes: Any) -> Rules:
        return Rules({**self._values, **changes})

    def as_dict(self) -> dict[str, Any]:
        return dict(self._values)

    def changed(self) -> dict[str, Any]:
        return {k: v for k, v in self._values.items() if v != BY_KEY[k].default}
