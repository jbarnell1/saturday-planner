"""A small invented town for the engine tests. No database, no network."""

from __future__ import annotations

from datetime import date

from saturday.engine import Blackout, Coverage, Equipment, Forecast, Idea, PastPlan, World
from saturday.rules import Rules

# December 2026: Saturdays fall on the 5th, 12th, 19th and 26th. Christmas is a Friday, so it is
# a holiday-weekend month. February 2027 has four Saturdays (6, 13, 20, 27) and Presidents' Day.
# March 2027 has four Saturdays (6, 13, 20, 27) and no federal holiday.
SAT = date(2027, 3, 6)
TODAY = date(2027, 3, 3)

HOURS_9_5 = {"default": ["09:00", "17:00"]}
HOURS_10_5 = {"default": ["10:00", "17:00"]}
HOURS_7_6 = {"default": ["07:00", "18:00"]}


def idea(id: int, name: str, **kw) -> Idea:
    kw.setdefault("town", "Home")
    kw.setdefault("region", "Home")
    kw.setdefault("drive", 10)
    kw.setdefault("hours", HOURS_9_5)
    kw.setdefault("category", "museum")
    return Idea(id=id, name=name, **kw)


def base_ideas() -> list[Idea]:
    return [
        idea(1, "Discovery Museum", role="kids", cost=0, minutes=120),
        idea(2, "City Zoo", role="kids", cost=20, minutes=120, category="zoo", setting="outdoor"),
        idea(3, "Library", role="kids", cost=0, minutes=75, category="library"),
        idea(4, "Corner Coffee", role="adults", cost=12, minutes=40, category="coffee", hours=HOURS_7_6),
        idea(5, "Thrift Loop", role="adults", cost=15, minutes=45, category="thrift"),
        # Lakeside, 35 minutes away
        idea(10, "Lakeside Nature Center", town="Lakeside", region="Lakeside", drive=35, role="kids",
             cost=0, minutes=90, category="nature"),
        idea(11, "Lakeside Main Street", town="Lakeside", region="Lakeside", drive=35, role="adults",
             cost=15, minutes=45, category="shopping", hours=HOURS_7_6),
        # The city, an hour away, with the later home-by time
        idea(20, "Science Hall", town="Big City", region="Big City", area="Big City: Center", drive=65,
             role="kids", cost=64, minutes=150, category="science", hours=HOURS_10_5),
        idea(21, "Art Workshop", town="Big City", region="Big City", area="Big City: Center", drive=65,
             role="kids", cost=0, minutes=60, category="art"),
        idea(22, "Roastery", town="Big City", region="Big City", area="Big City: Center", drive=65,
             role="adults", cost=12, minutes=40, category="coffee", hours=HOURS_7_6),
        # Far City: two hours out, a nap-stretch day whatever happens
        idea(30, "Far City Zoo", town="Far City", region="Far City", drive=130, role="kids", cost=40,
             minutes=180, category="zoo", setting="outdoor"),
        idea(31, "Far City Old Town", town="Far City", region="Far City", drive=130, role="adults",
             cost=15, minutes=45, category="shopping", hours=HOURS_7_6),
    ]


def world(ideas: list[Idea] | None = None, *, today: date = TODAY, rules: dict | None = None,
          plans: list[PastPlan] | None = None, visits: dict | None = None,
          blackouts: list[Blackout] | None = None, coverages: list[Coverage] | None = None,
          equipment: dict[str, Equipment] | None = None, forecast: Forecast | None = None,
          **kw) -> World:
    overrides = {"grace_regions": ["Big City"], "in_town_regions": ["Home"], "wildcard_every": 0}
    overrides.update(rules or {})
    return World(
        rules=Rules(overrides),
        ideas={i.id: i for i in (ideas if ideas is not None else base_ideas())},
        today=today,
        plans=plans or [],
        visits=visits or {},
        blackouts=blackouts or [],
        coverages=coverages or [],
        equipment=equipment or {},
        forecast_fn=(lambda town, day: forecast),
        **kw,
    )


def past(day: date, *, kind: str = "nap_safe", oot: bool = False, cost: float = 0.0,
         ideas: tuple[int, ...] = (), categories: tuple[str, ...] = (), status: str = "done") -> PastPlan:
    return PastPlan(date=day, status=status, kind=kind, window="saturday", out_of_town=oot, cost=cost,
                    idea_ids=ideas, categories=categories)
