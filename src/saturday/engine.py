"""The rules engine: plain code that filters ideas, builds and times each option, ranks them and
checks every plan against the house rules.

It never touches the database or the network. Everything it needs arrives in a `World`
snapshot (see world.py), so every rule can be tested with a few lines of setup. Claude chooses
and explains; this module is what keeps a plan inside the rules, and it plans alone when Claude
is not available.

Times are minutes after midnight. Money is the family cost in dollars.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta

from .holidays import month_has_holiday_weekend
from .rules import Rules, hhmm

# Hours nobody has confirmed yet. Parks and strolls are taken to be open all day; indoor places
# use the "assumed open" and "assumed close" settings.
ASSUMED_OUTDOOR = (7 * 60, 20 * 60)
DAY_KEYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
COMMITTED = {"decided", "discussed", "done"}
LEAVE_STEP = 5
MAIN_ROLES = {"kids", "both"}
COST_BANDS = [(0, "free"), (10, "under $10"), (30, "$10 to $30"), (60, "$30 to $60")]
TEMP_BANDS = [(40, "under 40"), (55, "40 to 54"), (70, "55 to 69"), (85, "70 to 84")]


# ---------------------------------------------------------------------------------------------
# The world the engine plans in


@dataclass(frozen=True)
class Idea:
    id: int
    name: str
    town: str
    region: str
    role: str = "kids"  # kids | adults | both | food
    category: str = ""
    area: str = ""
    address: str = ""
    drive: int | None = 0  # minutes one way from home
    cost: float | None = 0.0  # family cost at the door; None when nobody has checked
    cost_notes: str = ""
    setting: str = "indoor"  # indoor | outdoor | mixed
    months: frozenset[int] = frozenset()  # empty means all year
    season: tuple[str, str] | None = None  # ("11-21", "12-31"), may wrap the new year
    event_date: date | None = None  # a one-day event
    hours: dict | None = None  # {"default": ["09:00", "17:00"], "sun": None, ...}
    minutes: int = 90
    status: str = "active"
    verified_on: date | None = None
    favorite: bool = False
    equipment: str = ""
    equipment_mode: str = ""
    url: str = ""
    notes: str = ""
    # Looked up, when a lookup is fresh: hours for particular dates (these know about holidays),
    # and a reason the place cannot be visited at all (it has closed down).
    dated: dict | None = None  # {"2026-12-05": ["09:00", "17:00"], "2026-12-06": None}
    closed_note: str = ""


@dataclass(frozen=True)
class Equipment:
    key: str
    name: str
    months: frozenset[int] = frozenset()
    min_feels_like: int | None = None
    max_wind: int | None = None
    dry: bool = False
    no_storms: bool = False
    travels: bool = False  # can it leave the home town yet
    owned: bool = True
    packing: tuple[str, ...] = ()


@dataclass(frozen=True)
class Coverage:
    """One idea covered by one membership or pass."""

    pass_id: int
    pass_name: str
    idea_id: int
    coverage: str  # free | half | price
    price: float | None = None
    visits_allowed: int | None = None  # None means unlimited
    visits_used: int = 0
    start: date | None = None
    expiry: date | None = None
    held: bool = True
    dates: frozenset[date] = frozenset()  # only on these dates, when set


@dataclass(frozen=True)
class PastPlan:
    date: date
    status: str
    kind: str
    window: str
    out_of_town: bool
    cost: float
    idea_ids: tuple[int, ...] = ()
    categories: tuple[str, ...] = ()


@dataclass(frozen=True)
class Blackout:
    date: date
    reason: str
    effect: str  # no_outing | no_nap_stretch | no_out_of_town


@dataclass(frozen=True)
class Forecast:
    feels_like: float
    precip: float  # chance, percent
    wind: float = 0.0
    storms: bool = False
    summary: str = ""


@dataclass(frozen=True)
class NoteEffect:
    """A learned note in a form the ranking can use."""

    note_id: int
    when: dict
    delta: float
    text: str = ""


@dataclass
class World:
    rules: Rules
    ideas: dict[int, Idea]
    today: date
    equipment: dict[str, Equipment] = field(default_factory=dict)
    coverages: list[Coverage] = field(default_factory=list)
    plans: list[PastPlan] = field(default_factory=list)
    visits: dict[int, list[date]] = field(default_factory=dict)
    blackouts: list[Blackout] = field(default_factory=list)
    ratings: dict[int, float] = field(default_factory=dict)  # idea -> average of the 1 to 3 ratings
    pairings: list[tuple[int, ...]] = field(default_factory=list)
    note_effects: list[NoteEffect] = field(default_factory=list)
    pass_purchases: list[tuple[date, float]] = field(default_factory=list)
    forecast_fn: Callable[[str, date], Forecast | None] = lambda town, day: None

    def forecast(self, town: str, day: date) -> Forecast | None:
        if not 0 <= (day - self.today).days <= 7:
            return None
        return self.forecast_fn(town, day)


# ---------------------------------------------------------------------------------------------
# What the engine produces


@dataclass
class Stop:
    idea_id: int | None
    name: str
    role: str
    arrive: int
    depart: int
    cost: float
    town: str = ""
    address: str = ""
    setting: str = "indoor"
    covered_by: str = ""
    pass_id: int | None = None
    uses_visit: bool = False
    hours_assumed: bool = False
    cost_notes: str = ""


@dataclass
class Draft:
    date: date
    window: str
    kind: str  # nap_safe | nap_stretch | other
    stops: list[Stop]
    leave: int
    home: int
    home_limit: int
    cost: float
    out_of_town: bool
    region: str
    reasons: list[str] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)
    packing: list[str] = field(default_factory=list)
    factors: dict[str, float] = field(default_factory=dict)
    score: float = 0.0
    wildcard: bool = False
    kids_only: bool = False
    forecast: Forecast | None = None
    backup: Draft | None = None

    @property
    def idea_ids(self) -> tuple[int, ...]:
        return tuple(s.idea_id for s in self.stops if s.idea_id is not None)

    @property
    def signature(self) -> frozenset[int]:
        return frozenset(self.idea_ids)

    @property
    def main_id(self) -> int | None:
        for stop in self.stops:
            if stop.role in MAIN_ROLES and stop.idea_id is not None:
                return stop.idea_id
        return self.idea_ids[0] if self.idea_ids else None

    @property
    def has_outdoor(self) -> bool:
        return any(s.setting == "outdoor" for s in self.stops)


@dataclass(frozen=True)
class Window:
    key: str  # saturday | morning | afternoon | evening | full_day | now
    leave_earliest: int
    leave_latest: int
    end: int


@dataclass(frozen=True)
class Counters:
    year: int
    month: int
    budget: float
    spent: float
    budget_left: float
    out_of_town_used: int
    out_of_town_min: int
    out_of_town_max: int
    nap_stretch_used: int
    nap_stretch_limit: int
    busy_reason: str | None
    saturdays_left: int
    soft_target: float
    must_out_of_town: bool


@dataclass
class Proposal:
    options: list[Draft]
    counters: Counters
    notes: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------------------------
# Dates, windows and counters


def saturdays(year: int, month: int) -> list[date]:
    day = date(year, month, 1)
    day += timedelta(days=(5 - day.weekday()) % 7)
    out = []
    while day.month == month:
        out.append(day)
        day += timedelta(days=7)
    return out


def next_saturday(today: date) -> date:
    return today + timedelta(days=(5 - today.weekday()) % 7)


def week_of_month(day: date) -> int:
    return (day.day - 1) // 7 + 1


def blackout_effects(world: World, day: date) -> set[str]:
    return {b.effect for b in world.blackouts if b.date == day}


def default_window_key(day: date) -> str:
    return "saturday" if day.weekday() == 5 else "morning"


def window_for(rules: Rules, key: str) -> Window:
    m = rules.minutes
    if key in {"saturday", "morning"}:
        return Window(key, m("leave_earliest"), m("leave_latest"), m("stretch_home_by"))
    if key == "afternoon":
        return Window(key, m("afternoon_start"), max(m("afternoon_start"), m("afternoon_end") - 60),
                      m("afternoon_end"))
    if key == "evening":
        return Window(key, m("evening_start"), max(m("evening_start"), m("evening_end") - 60),
                      m("evening_end"))
    if key == "full_day":
        return Window(key, m("full_day_start"), m("full_day_start") + 60, m("full_day_end"))
    raise ValueError(f"unknown window: {key}")


def kinds_for(window: Window) -> list[str]:
    return {
        "saturday": ["nap_safe", "nap_stretch"],
        "morning": ["nap_safe"],
        "full_day": ["nap_stretch"],
    }.get(window.key, ["other"])


def nap_safe_limit(rules: Rules, region: str) -> int:
    return rules.minutes("grace_home_by" if region in rules.grace_regions else "home_by")


def home_limit(rules: Rules, window: Window, kind: str, region: str) -> int:
    if kind == "nap_safe":
        return nap_safe_limit(rules, region)
    return window.end


def busy_reason(world: World, year: int, month: int) -> str | None:
    """Why this month gets the smaller nap-stretch allowance, if it does."""
    holiday = month_has_holiday_weekend(year, month)
    if holiday:
        return f"{holiday} weekend"
    for b in world.blackouts:
        if b.date.year == year and b.date.month == month:
            return b.reason or "a blackout date"
    return None


def nap_stretch_limit(world: World, year: int, month: int) -> int:
    r = world.rules
    return r.nap_stretch_busy_month if busy_reason(world, year, month) else r.nap_stretch_per_month


def counters(world: World, day: date, *, include_day: bool = False) -> Counters:
    """The month's running totals, leaving out whatever is already planned for `day` itself
    (it is the day being planned) unless include_day is set."""
    r = world.rules
    month_plans = [
        p for p in world.plans
        if p.status in COMMITTED and p.date.year == day.year and p.date.month == day.month
        and (include_day or p.date != day)
    ]
    spent = sum(p.cost for p in month_plans)
    if r.pass_cost_in_budget:
        spent += sum(cost for when, cost in world.pass_purchases
                     if when.year == day.year and when.month == day.month)
    oot_used = sum(1 for p in month_plans if p.out_of_town and p.date.weekday() == 5)
    stretch_used = sum(1 for p in month_plans if p.kind == "nap_stretch")
    planned = {p.date for p in month_plans}
    open_saturdays = [
        s for s in saturdays(day.year, day.month)
        if s >= day and s not in planned and "no_outing" not in blackout_effects(world, s)
    ]
    can_travel = [s for s in open_saturdays if "no_out_of_town" not in blackout_effects(world, s)]
    left = round(r.monthly_budget - spent, 2)
    return Counters(
        year=day.year, month=day.month, budget=r.monthly_budget, spent=round(spent, 2),
        budget_left=left,
        out_of_town_used=oot_used, out_of_town_min=r.out_of_town_min, out_of_town_max=r.out_of_town_max,
        nap_stretch_used=stretch_used, nap_stretch_limit=nap_stretch_limit(world, day.year, day.month),
        busy_reason=busy_reason(world, day.year, day.month),
        saturdays_left=len(open_saturdays),
        soft_target=round(max(left, 0) / max(len(open_saturdays), 1), 2),
        must_out_of_town=(
            day.weekday() == 5 and day in can_travel and oot_used < r.out_of_town_min
            and len(can_travel) <= 2
        ),
    )


# ---------------------------------------------------------------------------------------------
# One idea on one date


def is_out_of_town(rules: Rules, idea: Idea) -> bool:
    return idea.region not in rules.in_town_regions


def open_in_month(idea: Idea, day: date) -> bool:
    if idea.event_date is not None:
        return idea.event_date == day
    if idea.months and day.month not in idea.months:
        return False
    if idea.season:
        start, end = idea.season
        key = f"{day.month:02d}-{day.day:02d}"
        return start <= key <= end if start <= end else (key >= start or key <= end)
    return True


def hours_on(idea: Idea, day: date, rules: Rules | None = None) -> tuple[int, int, bool] | None:
    """(open, close, assumed) in minutes, or None when the place is closed that day.

    Hours nobody has checked are assumed from the settings and flagged. That is safe because a
    plan cannot be marked discussed until each stop's hours are confirmed for the date.
    """
    hours = idea.hours or {}
    key = DAY_KEYS[day.weekday()]
    if idea.dated and day.isoformat() in idea.dated:
        span = idea.dated[day.isoformat()]
    elif key in hours:
        span = hours[key]
    elif "default" in hours:
        span = hours["default"]
    elif idea.setting == "outdoor":
        return ASSUMED_OUTDOOR[0], ASSUMED_OUTDOOR[1], True
    else:
        rules = rules or Rules()
        return rules.minutes("assumed_open"), rules.minutes("assumed_close"), True
    if not span:
        return None
    return _minutes(span[0]), _minutes(span[1]), False


def _minutes(text: str) -> int:
    hours, _, mins = str(text).partition(":")
    return int(hours) * 60 + int(mins or 0)


def last_visit(world: World, idea_id: int, before: date) -> date | None:
    past = [v for v in world.visits.get(idea_id, []) if v < before]
    return max(past) if past else None


def is_new(world: World, idea_id: int) -> bool:
    return not world.visits.get(idea_id)


def visited_recently(world: World, idea_id: int, day: date) -> date | None:
    """A visit, done or already planned, inside the no-repeat span around `day`."""
    span = world.rules.repeat_weeks * 7
    for visit in world.visits.get(idea_id, []):
        if visit != day and abs((day - visit).days) < span:
            return visit
    return None


@dataclass(frozen=True)
class Price:
    cost: float | None
    covered_by: str = ""
    pass_id: int | None = None
    uses_visit: bool = False


def price(world: World, idea: Idea, day: date) -> Price:
    """The lowest cost the family can get in for. A visit on a pass that allows only a few is
    spent only when it saves at least the threshold over the best unlimited price."""
    best_free = Price(idea.cost)
    best_limited: Price | None = None
    for c in world.coverages:
        if c.idea_id != idea.id or not c.held:
            continue
        if (c.start and day < c.start) or (c.expiry and day > c.expiry):
            continue
        if c.dates and day not in c.dates:
            continue
        if c.coverage == "free":
            cost = 0.0
        elif c.coverage == "half":
            if idea.cost is None:
                continue
            cost = round(idea.cost / 2, 2)
        else:
            if c.price is None:
                continue
            cost = c.price
        limited = c.visits_allowed is not None
        if limited and c.visits_used >= c.visits_allowed:
            continue
        offer = Price(cost, c.pass_name, c.pass_id, limited)
        if limited:
            if best_limited is None or cost < best_limited.cost:
                best_limited = offer
        elif best_free.cost is None or cost <= best_free.cost:
            best_free = offer
    if best_limited is None:
        return best_free
    if best_free.cost is None or best_free.cost - best_limited.cost >= world.rules.pass_save_threshold:
        return best_limited
    return best_free


def equipment_problem(world: World, idea: Idea, day: date) -> str | None:
    if not idea.equipment:
        return None
    gear = world.equipment.get(idea.equipment)
    if gear is None or not gear.owned:
        return f"needs {idea.equipment}, which the family does not own"
    if gear.months and day.month not in gear.months:
        return f"{gear.name} are out of season"
    if not gear.travels and is_out_of_town(world.rules, idea):
        return f"{gear.name} cannot travel out of town yet"
    fc = world.forecast(idea.town, day)
    if fc is not None:
        if gear.min_feels_like is not None and fc.feels_like < gear.min_feels_like:
            return f"too cold for {gear.name.lower()} ({fc.feels_like:.0f}°F)"
        if gear.max_wind is not None and fc.wind >= gear.max_wind:
            return f"too windy for {gear.name.lower()} ({fc.wind:.0f} mph)"
        if gear.dry and fc.precip >= world.rules.outdoor_max_precip:
            return f"too wet for {gear.name.lower()}"
        if gear.no_storms and fc.storms:
            return f"storms forecast, so no {gear.name.lower()}"
    return None


def ineligible(world: World, idea: Idea, day: date, window: Window, budget_left: float) -> list[str]:
    """Why this idea cannot be planned on this date. Empty means it can."""
    why: list[str] = []
    if idea.status != "active":
        why.append(f"it is {idea.status}")
    if idea.closed_note:
        why.append(idea.closed_note)
    if idea.drive is None:
        why.append("its drive time is not known")
    if not open_in_month(idea, day):
        why.append("it is closed that month" if idea.event_date is None else "it is on another date")
    else:
        span = hours_on(idea, day, world.rules)
        if span is None:
            why.append("it is closed that day")
        else:
            earliest = window.leave_earliest + (idea.drive or 0)
            latest = window.end - (idea.drive or 0)
            if min(span[1], latest) - max(span[0], earliest) < 30:
                why.append("it is not open during the window")
    cost = price(world, idea, day).cost
    if cost is None:
        why.append("its price is not known yet")
    elif cost > budget_left:
        why.append("it costs more than the budget left this month")
    recent = visited_recently(world, idea.id, day)
    if recent:
        why.append(f"it was visited on {recent:%b %d}, inside {world.rules.repeat_weeks} weeks")
    gear = equipment_problem(world, idea, day)
    if gear:
        why.append(gear)
    return why


# ---------------------------------------------------------------------------------------------
# Building and timing one option

LUNCH = "lunch"


def _travel(rules: Rules, a: Idea | None, b: Idea | None) -> int:
    """Minutes between two stops. Stops in one town or area are a short hop; otherwise the
    difference in their drive times from home is a fair estimate along one road."""
    hop = rules.between_stops_minutes
    if a is None or b is None or a.town == b.town or (a.area and a.area == b.area):
        return hop
    return abs((a.drive or 0) - (b.drive or 0)) + hop


def _min_stay(idea: Idea | None, rules: Rules) -> int:
    if idea is None:
        return min(30, rules.lunch_minutes)
    if idea.role in MAIN_ROLES:
        return min(idea.minutes, max(45, int(idea.minutes * 0.7)))
    return min(idea.minutes, 30)


def schedule(world: World, day: date, window: Window, kind: str, items: list[Idea | str]) -> Draft | str:
    """Time a list of stops (ideas, or LUNCH) in the order given. Returns the timed draft, or a
    sentence saying why it does not fit."""
    r = world.rules
    ideas = [i for i in items if isinstance(i, Idea)]
    if not ideas:
        return "a plan needs at least one place to go"
    far = max(ideas, key=lambda i: i.drive or 0)
    oot = any(is_out_of_town(r, i) for i in ideas)
    region = far.region
    limit = home_limit(r, window, kind, region)
    spans = []
    for item in items:
        if isinstance(item, Idea):
            span = hours_on(item, day, r)
            if span is None:
                return f"{item.name} is closed that day"
            spans.append(span)
        else:
            spans.append((0, 24 * 60, False))
    first, last = items[0], items[-1]
    drive_out = first.drive or 0 if isinstance(first, Idea) else (ideas[0].drive or 0)
    drive_home = last.drive or 0 if isinstance(last, Idea) else (ideas[-1].drive or 0)

    def run(leave: int, stays: list[int]) -> tuple[list[tuple[int, int]], int] | str:
        times = []
        clock = leave + drive_out
        prev: Idea | None = None
        for index, item in enumerate(items):
            idea = item if isinstance(item, Idea) else None
            if index:
                clock += _travel(r, prev, idea) if (prev and idea) else r.between_stops_minutes
            open_, close, _ = spans[index]
            if clock < open_:
                if open_ - clock > r.max_wait_minutes:
                    return f"{getattr(item, 'name', 'lunch')} does not open until {hhmm(open_)}"
                clock = open_
            depart = clock + stays[index]
            if depart > close:
                if close - clock < _min_stay(idea, r):
                    return f"{getattr(item, 'name', 'lunch')} closes at {hhmm(close)}"
                depart = close
            times.append((clock, depart))
            clock = depart
            prev = idea or prev
        return times, clock + drive_home

    full = [i.minutes if isinstance(i, Idea) else r.lunch_minutes for i in items]
    floor = [_min_stay(i if isinstance(i, Idea) else None, r) for i in items]
    failure = "it does not fit the window"
    chosen = None
    for leave in range(window.leave_earliest, window.leave_latest + 1, LEAVE_STEP):
        result = run(leave, full)
        if isinstance(result, str):
            failure = result
            continue
        times, home = result
        if home <= limit:
            chosen = (leave, times, home)
            break
        # Too long: trim stays, adult and lunch stops first, never below the floor.
        excess = home - limit
        if excess > sum(a - b for a, b in zip(full, floor, strict=True)):
            failure = f"it would get home at {hhmm(home)}, after {hhmm(limit)}"
            continue
        stays = list(full)
        order = sorted(range(len(items)),
                       key=lambda i: isinstance(items[i], Idea) and items[i].role in MAIN_ROLES)
        for index in order:
            cut = min(excess, stays[index] - floor[index])
            stays[index] -= cut
            excess -= cut
        result = run(leave, stays)
        if isinstance(result, str):
            failure = result
            continue
        times, home = result
        if home <= limit:
            chosen = (leave, times, home)
            break
        failure = f"it would get home at {hhmm(home)}, after {hhmm(limit)}"
    if chosen is None:
        return failure
    leave, times, home = chosen
    if kind == "nap_stretch" and window.key == "saturday" and home <= nap_safe_limit(r, region):
        return "it is home in time for the nap, so it is not a nap-stretch day"

    stops: list[Stop] = []
    total = 0.0
    for item, (arrive, depart), span in zip(items, times, spans, strict=True):
        if isinstance(item, Idea):
            p = price(world, item, day)
            cost = p.cost if p.cost is not None else 0.0
            stops.append(Stop(
                idea_id=item.id, name=item.name, role=item.role, arrive=arrive, depart=depart,
                cost=cost, town=item.town, address=item.address, setting=item.setting,
                covered_by=p.covered_by, pass_id=p.pass_id, uses_visit=p.uses_visit,
                hours_assumed=span[2], cost_notes=item.cost_notes,
            ))
        else:
            cost = r.lunch_cost
            stops.append(Stop(idea_id=None, name="Lunch out", role="food", arrive=arrive,
                              depart=depart, cost=cost, town=far.town))
        total += cost
    if r.count_gas:
        total += round(2 * (far.drive or 0) * r.gas_per_drive_minute, 2)
    return Draft(
        date=day, window=window.key, kind=kind, stops=stops, leave=leave, home=home,
        home_limit=limit, cost=round(total, 2), out_of_town=oot, region=region,
        forecast=world.forecast(far.town, day),
    )


# ---------------------------------------------------------------------------------------------
# Checking a plan against every house rule


def validate(world: World, draft: Draft) -> list[str]:
    """Every house rule a timed draft breaks, as plain sentences. Empty means it may be shown."""
    r = world.rules
    day = draft.date
    window = window_for(r, draft.window) if draft.window != "now" else Window("now", draft.leave,
                                                                               draft.leave, draft.home_limit)
    c = counters(world, day)
    effects = blackout_effects(world, day)
    out: list[str] = []
    if "no_outing" in effects:
        out.append(f"{day:%b %d} is blacked out: no outing")
    if "no_nap_stretch" in effects and draft.kind == "nap_stretch":
        out.append(f"{day:%b %d} allows no nap-stretch plan")
    if "no_out_of_town" in effects and draft.out_of_town:
        out.append(f"{day:%b %d} allows no out-of-town plan")

    ids = draft.idea_ids
    if len(set(ids)) != len(ids):
        out.append("the same place appears twice")
    ideas = [world.ideas[i] for i in ids if i in world.ideas]
    if len(ideas) != len(ids):
        out.append("a stop is not in the idea bank")
    if not any(i.role in MAIN_ROLES for i in ideas):
        out.append("there is no stop for the kids")
    for idea in ideas:
        for why in ineligible(world, idea, day, window, c.budget_left):
            out.append(f"{idea.name}: {why}")

    if draft.cost > c.budget_left + 1e-9:
        out.append(f"it costs ${draft.cost:.0f} and only ${max(c.budget_left, 0):.0f} is left this month")
    if not window.leave_earliest <= draft.leave <= window.leave_latest:
        out.append(f"it leaves at {hhmm(draft.leave)}, outside {hhmm(window.leave_earliest)} "
                   f"to {hhmm(window.leave_latest)}")
    limit = home_limit(r, window, draft.kind, draft.region)
    if draft.home > limit:
        out.append(f"it gets home at {hhmm(draft.home)}, after {hhmm(limit)}")
    if draft.kind == "nap_stretch" and c.nap_stretch_used >= c.nap_stretch_limit:
        out.append(f"the month's {c.nap_stretch_limit} nap-stretch "
                   f"day{'s are' if c.nap_stretch_limit != 1 else ' is'} used")
    if draft.out_of_town and day.weekday() == 5 and c.out_of_town_used >= c.out_of_town_max:
        out.append(f"the month already has {c.out_of_town_used} out-of-town Saturdays")
    if draft.out_of_town and r.adult_stop_required and not any(i.role == "adults" for i in ideas):
        kid = next((i for i in ideas if i.role in MAIN_ROLES), None)
        allowed = r.kids_only_exception and kid is not None and is_new(world, kid.id)
        if not allowed:
            out.append("an out-of-town plan needs an adult stop")
    return out


def option_set_problems(world: World, day: date, options: Iterable[Draft]) -> list[str]:
    """Rules that apply to the week's options together, not to one plan."""
    options = list(options)
    c = counters(world, day)
    if c.must_out_of_town and options and not any(o.out_of_town for o in options):
        return ["no out-of-town Saturday has happened this month and time is short: "
                "at least one option must be out of town"]
    return []


# ---------------------------------------------------------------------------------------------
# Candidates, scores and reasons


def _candidates(world: World, day: date, window: Window, kind: str, budget_left: float,
                eligible: dict[int, Idea]) -> list[Draft]:
    r = world.rules
    mains = [i for i in eligible.values() if i.role in MAIN_ROLES]
    adults = [i for i in eligible.values() if i.role == "adults"]
    stretch = kind == "nap_stretch"
    seen: set[tuple] = set()
    out: list[Draft] = []

    def attempt(items: list[Idea | str], kids_only: bool = False) -> None:
        key = tuple(i.id if isinstance(i, Idea) else i for i in items)
        if key in seen:
            return
        seen.add(key)
        built = schedule(world, day, window, kind, items)
        if isinstance(built, str) or built.cost > budget_left:
            return
        built.kids_only = kids_only
        if validate(world, built):
            return
        out.append(built)

    def with_lunch(items: list[Idea]) -> list[list[Idea | str]]:
        return lunch_variants(items) if stretch else [items]

    for main in mains:
        oot = is_out_of_town(r, main)
        partners = [a for a in adults if a.id != main.id and _pairs_with(r, main, a)]
        for adult in partners:
            for order in ([main, adult], [adult, main]):
                for items in with_lunch(order):
                    attempt(items)
        alone_ok = not oot or not r.adult_stop_required or (r.kids_only_exception and is_new(world, main.id))
        if alone_ok:
            for items in with_lunch([main]):
                attempt(items, kids_only=oot and r.adult_stop_required)
            if stretch and not oot:
                attempt([main])
    for pairing in world.pairings:
        members = [eligible[i] for i in pairing if i in eligible]
        if len(members) == len(pairing) and any(m.role in MAIN_ROLES for m in members):
            for items in with_lunch(members):
                attempt(items)
    return out


def lunch_variants(items: list[Idea]) -> list[list[Idea | str]]:
    """Lunch after the first stop, after the second, and so on. Ranking keeps the one nearest noon."""
    return [[*items[:i], LUNCH, *items[i:]] for i in range(1, len(items) + 1)]


def _pairs_with(rules: Rules, main: Idea, adult: Idea) -> bool:
    """In town any two places pair. Out of town the two stops share an area, or a town when
    neither names an area."""
    main_out, adult_out = is_out_of_town(rules, main), is_out_of_town(rules, adult)
    if not main_out and not adult_out:
        return True
    if main_out != adult_out:
        return False
    if main.area and adult.area:
        return main.area == adult.area
    return main.town == adult.town


def attributes(world: World, draft: Draft) -> dict:
    """What an option is like, for ranking by learned notes and for the stats."""
    ideas = [world.ideas[i] for i in draft.idea_ids if i in world.ideas]
    main = next((i for i in ideas if i.role in MAIN_ROLES), ideas[0] if ideas else None)
    fc = draft.forecast
    return {
        "category": main.category if main else "",
        "categories": sorted({i.category for i in ideas if i.category}),
        "town": main.town if main else "",
        "region": draft.region,
        "setting": "outdoor" if draft.has_outdoor else "indoor",
        "cost": draft.cost,
        "cost_band": band(draft.cost, COST_BANDS, "$60 and up"),
        "feels_like": fc.feels_like if fc else None,
        "temp_band": band(fc.feels_like, TEMP_BANDS, "85 and up") if fc else "unknown",
        "week_of_month": week_of_month(draft.date),
        "equipment": next((i.equipment for i in ideas if i.equipment), ""),
        "kind": draft.kind,
        "out_of_town": draft.out_of_town,
        "drive": max((i.drive or 0 for i in ideas), default=0),
    }


def band(value: float, bands: list[tuple[float, str]], top: str) -> str:
    for limit, label in bands:
        if value < limit or (limit == 0 and value <= 0):
            return label
    return top


def note_matches(when: dict, attrs: dict) -> bool:
    """A learned note's condition against an option's attributes. Keys: any attribute name for
    equality, or name_lt / name_gt for a threshold (feels_like_lt, cost_gt, drive_gt)."""
    for key, want in when.items():
        if key.endswith("_lt") or key.endswith("_gt"):
            have = attrs.get(key[:-3])
            if have is None:
                return False
            if key.endswith("_lt") and not have < want:
                return False
            if key.endswith("_gt") and not have > want:
                return False
        elif key == "category":
            if want not in attrs.get("categories", []) and want != attrs.get("category"):
                return False
        elif attrs.get(key) != want:
            return False
    return True


def weather_fails(world: World, draft: Draft) -> str | None:
    """The weather rule: an outdoor stop needs it warm and dry enough."""
    fc = draft.forecast
    if fc is None or not draft.has_outdoor:
        return None
    r = world.rules
    if fc.feels_like < r.outdoor_min_feels_like:
        return f"feels like {fc.feels_like:.0f}°F, under {r.outdoor_min_feels_like}°F"
    if fc.precip >= r.outdoor_max_precip:
        return f"{fc.precip:.0f}% chance of rain"
    return None


def score(world: World, draft: Draft, c: Counters, *, use_notes: bool = True) -> None:
    """Fill in the draft's score, the factors behind it and the two or three reasons shown."""
    r = world.rules
    ideas = [world.ideas[i] for i in draft.idea_ids]
    main = next((i for i in ideas if i.role in MAIN_ROLES), ideas[0])
    adult = next((i for i in ideas if i.role == "adults"), None)
    f: dict[str, float] = {}
    reasons: list[tuple[float, str]] = []

    if is_new(world, main.id):
        f["new_main"] = r.w_new_main
        reasons.append((f["new_main"], f"{main.name} is new to the family"))
    if adult and is_new(world, adult.id):
        f["new_adult"] = r.w_new_adult * (1.5 if draft.out_of_town else 1.0)
        reasons.append((f["new_adult"] * 0.6, f"{adult.name} is a new stop for the grown-ups"))
    elif adult and not draft.out_of_town:
        f["adult_stop"] = 0.5

    target = max(c.soft_target * 1.5, 20.0)
    f["cost"] = r.w_cost * max(0.0, 1 - draft.cost / target)
    if draft.cost <= 0:
        f["cheap"] = r.w_cheap
        reasons.append((1.6, "It is free"))
    elif draft.cost <= r.cheap_threshold:
        f["cheap"] = r.w_cheap
        reasons.append((1.4, f"About ${draft.cost:.0f} for the whole family"))
    elif draft.cost <= c.soft_target:
        reasons.append((0.5, f"${draft.cost:.0f} keeps the month on pace (about "
                             f"${c.soft_target:.0f} a Saturday)"))

    recent = [p for p in sorted(world.plans, key=lambda p: p.date, reverse=True)
              if p.status in COMMITTED and p.date < draft.date and p.date.weekday() == 5][:2]
    recent_categories = {cat for p in recent for cat in p.categories}
    if main.category and recent and main.category not in recent_categories:
        f["category"] = r.w_category
        reasons.append((0.8, "A different kind of outing from the last two Saturdays"))

    covered = [s for s in draft.stops if s.covered_by]
    if covered:
        stop = covered[0]
        cover = next((cv for cv in world.coverages
                      if cv.pass_id == stop.pass_id and cv.idea_id == stop.idea_id), None)
        urgency = 0.0
        if cover and cover.expiry:
            urgency = max(0.0, min(1.0, 1 - (cover.expiry - draft.date).days / 365))
        unused = 0.25 if cover and cover.visits_used == 0 else 0.0
        f["pass"] = r.w_pass * (0.5 + 0.5 * urgency + unused)
        text = f"{'Free' if stop.cost == 0 else 'Cheaper'} with the {stop.covered_by}"
        if cover and cover.expiry and (cover.expiry - draft.date).days <= r.pass_warn_days:
            text += f", which runs out on {cover.expiry:%b %d}"
        reasons.append((1.2 + urgency, text))

    rated = [world.ratings[i.id] for i in ideas if i.id in world.ratings and not is_new(world, i.id)]
    if rated:
        avg = sum(rated) / len(rated)
        f["rating"] = r.w_rating * (avg - 2)
        if avg >= 2.5:
            reasons.append((1.0, "It rated well the last time"))

    if draft.forecast is not None and draft.has_outdoor:
        problem = weather_fails(world, draft)
        if problem:
            f["forecast"] = -r.w_forecast
            draft.flags.append(f"Weather: {problem}")
        elif draft.forecast.feels_like >= 60 and draft.forecast.precip < 20:
            f["forecast"] = r.w_forecast * 0.25
            reasons.append((1.1, f"Good weather for it: {draft.forecast.feels_like:.0f}°F and dry"))
    far_drive = max((i.drive or 0 for i in ideas), default=0)
    if far_drive:
        f["drive"] = -r.w_drive * (2 * far_drive / 60)
    if any(i.favorite for i in ideas):
        f["favorite"] = r.w_favorite
    if draft.signature in {frozenset(p) for p in world.pairings}:
        f["pairing"] = 0.5
    assumed = sum(1 for s in draft.stops if s.hours_assumed)
    if assumed:
        f["unverified"] = -0.3 * assumed
    if draft.kids_only:
        f["kids_only"] = -0.5
    lunch = next((stop for stop in draft.stops if stop.idea_id is None), None)
    if lunch is not None:
        # Lunch belongs between 11:30 and 1:00. Too early is worse than a little late.
        early, late = 11 * 60 + 30 - lunch.arrive, lunch.arrive - 13 * 60
        f["lunch_time"] = -(2.0 * max(early, 0) + 1.0 * max(late, 0)) / 60

    if use_notes:
        attrs = attributes(world, draft)
        learned = [n for n in world.note_effects if note_matches(n.when, attrs)]
        if learned:
            f["learned"] = r.w_learned * sum(n.delta for n in learned)
            best = max(learned, key=lambda n: n.delta)
            if best.delta > 0 and best.text:
                reasons.append((0.9, f"Learned: {best.text}"))

    if draft.out_of_town and c.must_out_of_town:
        reasons.append((2.0, "It is this month's out-of-town Saturday"))
    if draft.kids_only:
        reasons.append((3.0, f"Kids-only: {main.name} is new to the family, so there is no adult stop"))
    if not reasons:
        reasons.append((0.1, f"It fits the window and the budget, home by {hhmm(draft.home)}"))

    draft.factors = {k: round(v, 3) for k, v in f.items()}
    draft.score = round(sum(f.values()), 3)
    draft.reasons = [text for _, text in sorted(reasons, key=lambda x: -x[0])[:3]]
    draft.packing = packing_list(world, draft)


def packing_list(world: World, draft: Draft) -> list[str]:
    out: list[str] = []
    for stop in draft.stops:
        idea = world.ideas.get(stop.idea_id) if stop.idea_id else None
        if idea and idea.equipment and idea.equipment in world.equipment:
            out.extend(world.equipment[idea.equipment].packing)
        if stop.covered_by:
            out.append(f"{stop.covered_by} card and a photo ID")
    fc = draft.forecast
    if fc and draft.has_outdoor and fc.feels_like < 55:
        out.append("Coats and hats")
    if fc and draft.has_outdoor and fc.feels_like >= 80:
        out.append("Water and sunscreen")
    if draft.home > 12 * 60 + 30 and not any(s.role == "food" for s in draft.stops):
        out.append("Snacks for the ride home")
    return list(dict.fromkeys(out))


def _stable_random(*parts) -> float:
    digest = hashlib.sha256("|".join(str(p) for p in parts).encode()).digest()
    return int.from_bytes(digest[:4], "big") / 2**32


def ranked(world: World, day: date, window_key: str, kind: str, *, use_notes: bool = True,
           exclude: Iterable[frozenset[int]] = (), exclude_ideas: Iterable[int] = ()) -> list[Draft]:
    """Every valid option of one kind for a date, best first."""
    window = window_for(world.rules, window_key)
    c = counters(world, day)
    if "no_outing" in blackout_effects(world, day):
        return []
    barred = set(exclude_ideas)
    eligible = {
        i.id: i for i in world.ideas.values()
        if i.id not in barred and not ineligible(world, i, day, window, c.budget_left)
    }
    shown = set(exclude)
    drafts = [d for d in _candidates(world, day, window, kind, c.budget_left, eligible)
              if d.signature not in shown]
    for draft in drafts:
        score(world, draft, c, use_notes=use_notes)
    drafts.sort(key=lambda d: (-d.score, d.cost, d.home, sorted(d.idea_ids)))
    # Keep the best timing of each set of places.
    best: dict[frozenset[int], Draft] = {}
    for draft in drafts:
        key = draft.signature | ({-1} if any(s.idea_id is None for s in draft.stops) else frozenset())
        best.setdefault(frozenset(key), draft)
    return list(best.values())


def _pick_wildcard(pool: list[Draft], day: date, seq: int) -> Draft | None:
    """One of the better options, chosen by a fixed shuffle instead of by the learned notes."""
    mains: dict[int | None, Draft] = {}
    for draft in pool:
        mains.setdefault(draft.main_id, draft)
    top = list(mains.values())[:8]
    if not top:
        return None
    pick = top[int(_stable_random(day.isoformat(), seq) * len(top))]
    pick.wildcard = True
    pick.reasons = [*pick.reasons[:2], "Wildcard: picked without the learned notes, to keep trying new things"]
    return pick


def attach_backup(world: World, draft: Draft) -> None:
    """An option with an outdoor stop carries an indoor backup."""
    if not world.rules.weather_backup or not draft.has_outdoor:
        return
    for kind in dict.fromkeys([draft.kind, "nap_safe" if draft.window == "saturday" else draft.kind]):
        for other in ranked(world, draft.date, draft.window, kind, exclude_ideas=draft.idea_ids):
            if not other.has_outdoor:
                other.reasons = [f"Indoor backup if the weather turns on {draft.stops[0].name}"]
                draft.backup = other
                return


def propose(world: World, day: date, window_key: str | None = None, *, seq: int = 0,
            exclude: Iterable[frozenset[int]] = ()) -> Proposal:
    """The options for one date: on a Saturday one nap-safe plan and one nap-stretch plan, with
    the month's shape decided first. `seq` counts options ever shown, for the wildcard turn."""
    r = world.rules
    window_key = window_key or default_window_key(day)
    window = window_for(r, window_key)
    c = counters(world, day)
    effects = blackout_effects(world, day)
    notes: list[str] = []
    if "no_outing" in effects:
        reason = next(b.reason for b in world.blackouts if b.date == day and b.effect == "no_outing")
        return Proposal([], c, [f"No outing on {day:%b %d}: {reason or 'blacked out'}."])

    kinds = kinds_for(window)
    if "nap_stretch" in kinds:
        if "no_nap_stretch" in effects:
            kinds.remove("nap_stretch")
            notes.append("No nap-stretch plan this date.")
        elif c.nap_stretch_used >= c.nap_stretch_limit:
            kinds.remove("nap_stretch")
            why = f" ({c.busy_reason})" if c.busy_reason else ""
            notes.append(f"The month's nap-stretch allowance is used: {c.nap_stretch_used} of "
                         f"{c.nap_stretch_limit}{why}.")
    wanted = r.options_per_week if window_key == "saturday" else max(1, len(kinds))
    exclude = list(exclude)

    def turn(kind: str, taken: list[Draft], index: int) -> Draft | None:
        wildcard = r.wildcard_every > 0 and (seq + index + 1) % r.wildcard_every == 0
        barred_mains = {d.main_id for d in taken}
        pool = [d for d in ranked(world, day, window_key, kind, use_notes=not wildcard, exclude=exclude)
                if d.main_id not in barred_mains]
        if not pool:
            return None
        return _pick_wildcard(pool, day, seq + index) if wildcard else pool[0]

    options: list[Draft] = []
    for kind in kinds[:wanted]:
        pick = turn(kind, options, len(options))
        if pick:
            options.append(pick)
        elif kind == "nap_stretch":
            notes.append("No nap-stretch plan fits this week.")
    filler = "nap_safe" if "nap_safe" in kinds or window_key == "saturday" else kinds[0]
    while len(options) < wanted and (r.fill_second_option or len(kinds) >= wanted):
        pick = turn(filler, options, len(options))
        if not pick:
            break
        options.append(pick)

    if c.must_out_of_town and options and not any(o.out_of_town for o in options):
        swapped = False
        for kind in dict.fromkeys(["nap_safe", *kinds]):
            barred = {o.main_id for o in options[:-1]} if len(options) > 1 else set()
            pool = [d for d in ranked(world, day, window_key, kind, exclude=exclude)
                    if d.out_of_town and d.main_id not in barred]
            if pool:
                options[-1 if len(options) > 1 else 0] = pool[0]
                swapped = True
                break
        if not swapped:
            notes.append("The month still needs an out-of-town Saturday, but none fits this week.")
    if c.out_of_town_used >= c.out_of_town_max and window_key == "saturday":
        notes.append(f"The month's {c.out_of_town_max} out-of-town Saturdays are used, so these stay in town.")
    for option in options:
        attach_backup(world, option)
    if not options and not notes:
        notes.append("Nothing in the idea bank fits this date and the budget left.")
    return Proposal(options, c, notes)


def reroll(world: World, day: date, window_key: str, kind: str,
           shown: Iterable[frozenset[int]], keep: Iterable[Draft] = ()) -> Draft | None:
    """A different option of the same kind that still passes every rule."""
    c = counters(world, day)
    barred = {d.main_id for d in keep}
    pool = [d for d in ranked(world, day, window_key, kind, exclude=shown) if d.main_id not in barred]
    others = list(keep)
    if c.must_out_of_town and not any(o.out_of_town for o in others):
        pool = [d for d in pool if d.out_of_town] or pool
    if not pool:
        return None
    attach_backup(world, pool[0])
    return pool[0]


def build(world: World, day: date, window_key: str, kind: str, idea_ids: list[int],
          lunch: bool = False) -> tuple[Draft | None, list[str]]:
    """Time and check a plan someone else chose (Claude, or a swap). The engine works out the
    times and costs; the caller only names the places. Returns the draft and what it breaks."""
    missing = [i for i in idea_ids if i not in world.ideas]
    if missing:
        return None, [f"idea {i} is not in the idea bank" for i in missing]
    window = window_for(world.rules, window_key)
    ideas = [world.ideas[i] for i in idea_ids]
    if not ideas:
        return None, ["a plan needs at least one place to go"]
    orders: list[list[Idea]] = [list(ideas)]
    if len(ideas) == 2:
        orders.append([ideas[1], ideas[0]])
    c = counters(world, day)
    r = world.rules
    good: list[Draft] = []
    failure = ""
    broken: tuple[Draft, list[str]] | None = None
    for order in orders:
        for items in (lunch_variants(order) if lunch else [order]):
            built = schedule(world, day, window, kind, items)
            if isinstance(built, str):
                failure = failure or built
                continue
            main = next((i for i in ideas if i.role in MAIN_ROLES), None)
            built.kids_only = bool(
                built.out_of_town and r.adult_stop_required and main
                and not any(i.role == "adults" for i in ideas)
            )
            problems = validate(world, built)
            if problems:
                broken = broken or (built, problems)
                continue
            score(world, built, c)
            good.append(built)
    if good:
        best = max(good, key=lambda d: d.score)
        attach_backup(world, best)
        return best, []
    if broken:
        return broken
    return None, [failure]


def swap_choices(world: World, draft: Draft, index: int, limit: int = 8) -> list[Draft]:
    """Other places that could take one stop's slot and keep the plan inside every rule."""
    stop = draft.stops[index]
    if stop.idea_id is None:
        return []
    lunch = any(s.idea_id is None for s in draft.stops)
    same_role = MAIN_ROLES if stop.role in MAIN_ROLES else {stop.role}
    out: list[Draft] = []
    for idea in world.ideas.values():
        if idea.id in draft.idea_ids or idea.role not in same_role:
            continue
        ids = [idea.id if i == stop.idea_id else i for i in draft.idea_ids]
        built, problems = build(world, draft.date, draft.window, draft.kind, ids, lunch)
        if built and not problems:
            out.append(built)
    out.sort(key=lambda d: -d.score)
    return out[:limit]


def surprise(world: World, day: date, now: int, mode: str = "now",
             exclude_ideas: Iterable[int] = ()) -> list[Draft]:
    """One-stop ideas for right now or tonight, best first. Close to home, open, in budget."""
    r = world.rules
    if mode == "tonight":
        window = window_for(r, "evening")
        if now > window.leave_earliest:
            window = Window("evening", min(now + 10, window.end), min(now + 40, window.end), window.end)
    else:
        start = (now // LEAVE_STEP + 1) * LEAVE_STEP + 10
        window = Window("now", start, start + 20, min(start + 180, 21 * 60))
    c = counters(world, day, include_day=True)
    barred = set(exclude_ideas)
    out: list[Draft] = []
    for idea in world.ideas.values():
        if idea.id in barred or idea.role == "adults" or is_out_of_town(r, idea):
            continue
        if ineligible(world, idea, day, window, c.budget_left):
            continue
        built = schedule(world, day, window, "other", [idea])
        if isinstance(built, str):
            continue
        built.window = window.key
        score(world, built, c)
        if weather_fails(world, built):
            continue
        out.append(built)
    out.sort(key=lambda d: (-d.score, d.cost))
    return out
