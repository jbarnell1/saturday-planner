"""One test, at least, for every house rule. The engine runs with no database and no API."""

from __future__ import annotations

from datetime import date, timedelta

from helpers import HOURS_9_5, SAT, TODAY, base_ideas, idea, past, world

from saturday import engine
from saturday.engine import Blackout, Coverage, Equipment, Forecast, NoteEffect
from saturday.rules import minutes


def options(w, day=SAT, **kw):
    return engine.propose(w, day, **kw).options


# --- Options each week -------------------------------------------------------------------------


def test_empty_history_gives_one_nap_safe_and_one_nap_stretch_inside_budget():
    w = world()
    proposal = engine.propose(w, SAT)
    assert [o.kind for o in proposal.options] == ["nap_safe", "nap_stretch"]
    for option in proposal.options:
        assert option.cost <= proposal.counters.budget_left
        assert engine.validate(w, option) == []
        assert 2 <= len(option.reasons) <= 3 or option.reasons


def test_every_option_lists_stops_times_costs_and_reasons():
    option = options(world())[0]
    assert option.stops and option.reasons
    assert option.leave < option.stops[0].arrive < option.stops[0].depart <= option.home
    assert option.cost == sum(s.cost for s in option.stops)


# --- Outing window -----------------------------------------------------------------------------


def test_leave_time_is_between_eight_and_nine():
    for option in engine.ranked(world(), SAT, "saturday", "nap_safe"):
        assert minutes("08:00") <= option.leave <= minutes("09:00")


def test_nap_safe_is_home_by_one_or_one_thirty_for_the_grace_region():
    w = world()
    seen_grace = False
    for option in engine.ranked(w, SAT, "saturday", "nap_safe"):
        if option.region == "Big City":
            seen_grace = True
            assert option.home <= minutes("13:30")
        else:
            assert option.home <= minutes("13:00")
    assert seen_grace, "the city should fit a nap-safe morning with the grace"


def test_grace_applies_to_the_grace_region_only():
    w = world(rules={"grace_regions": []})
    assert all(o.home <= minutes("13:00") for o in engine.ranked(w, SAT, "saturday", "nap_safe"))


def test_the_drive_the_stops_and_the_gaps_all_fit_the_window():
    w = world()
    for option in engine.ranked(w, SAT, "saturday", "nap_safe"):
        first = w.ideas[option.stops[0].idea_id]
        assert option.stops[0].arrive >= option.leave + first.drive
        for a, b in zip(option.stops, option.stops[1:], strict=False):
            assert b.arrive - a.depart >= w.rules.between_stops_minutes
        last = next(s for s in reversed(option.stops) if s.idea_id)
        assert option.home >= option.stops[-1].depart + w.ideas[last.idea_id].drive


def test_a_two_hour_drive_is_nap_stretch_only():
    w = world()
    assert not any(o.region == "Far City" for o in engine.ranked(w, SAT, "saturday", "nap_safe"))
    assert any(o.region == "Far City" for o in engine.ranked(w, SAT, "saturday", "nap_stretch"))


def test_nap_stretch_gets_home_after_the_nap_and_carries_lunch_out_of_town():
    for option in engine.ranked(world(), SAT, "saturday", "nap_stretch"):
        assert option.home > engine.nap_safe_limit(world().rules, option.region)
        if option.out_of_town:
            assert any(s.role == "food" for s in option.stops)


# --- Nap-stretch days --------------------------------------------------------------------------


def test_after_two_nap_stretch_saturdays_a_third_is_never_offered():
    plans = [past(date(2027, 3, 6), kind="nap_stretch"), past(date(2027, 3, 13), kind="nap_stretch")]
    w = world(plans=plans, today=date(2027, 3, 17))
    proposal = engine.propose(w, date(2027, 3, 20))
    assert proposal.options and all(o.kind == "nap_safe" for o in proposal.options)
    assert any("allowance" in n for n in proposal.notes)
    stretch, problems = engine.build(w, date(2027, 3, 20), "saturday", "nap_stretch", [30, 31], lunch=True)
    assert any("nap-stretch" in p for p in problems)


def test_a_holiday_weekend_month_allows_one_nap_stretch_day():
    # February 2027 has Presidents' Day weekend.
    w = world(plans=[past(date(2027, 2, 6), kind="nap_stretch")], today=date(2027, 2, 10))
    c = engine.counters(w, date(2027, 2, 13))
    assert c.nap_stretch_limit == 1 and "Presidents" in c.busy_reason
    assert all(o.kind == "nap_safe" for o in options(w, date(2027, 2, 13)))


def test_a_month_with_a_blackout_date_allows_one_nap_stretch_day():
    w = world(blackouts=[Blackout(date(2027, 3, 14), "Birthday party", "no_nap_stretch")])
    assert engine.counters(w, SAT).nap_stretch_limit == 1


def test_an_ordinary_month_allows_two():
    assert engine.counters(world(), SAT).nap_stretch_limit == 2


# --- Out-of-town Saturdays ---------------------------------------------------------------------


def test_last_saturday_with_no_trip_yet_must_offer_out_of_town():
    plans = [past(date(2027, 3, d)) for d in (6, 13, 20)]
    w = world(plans=plans, today=date(2027, 3, 24))
    proposal = engine.propose(w, date(2027, 3, 27))
    assert proposal.counters.must_out_of_town
    assert any(o.out_of_town for o in proposal.options)
    assert engine.option_set_problems(w, date(2027, 3, 27), proposal.options) == []


def test_in_town_only_options_fail_the_set_check_when_a_trip_is_owed():
    plans = [past(date(2027, 3, d)) for d in (6, 13, 20)]
    w = world(plans=plans, today=date(2027, 3, 24))
    in_town = [o for o in engine.ranked(w, date(2027, 3, 27), "saturday", "nap_safe") if not o.out_of_town]
    assert engine.option_set_problems(w, date(2027, 3, 27), in_town[:2])


def test_no_trip_is_forced_early_in_the_month():
    assert not engine.counters(world(), SAT).must_out_of_town


def test_a_third_out_of_town_saturday_is_never_offered():
    plans = [past(date(2027, 3, 6), oot=True), past(date(2027, 3, 13), oot=True)]
    w = world(plans=plans, today=date(2027, 3, 17))
    for kind in ("nap_safe", "nap_stretch"):
        assert not any(o.out_of_town for o in engine.ranked(w, date(2027, 3, 20), "saturday", kind))


def test_the_in_town_regions_setting_decides_what_counts_as_out_of_town():
    w = world(rules={"in_town_regions": ["Home", "Lakeside"]})
    lakeside = [o for o in engine.ranked(w, SAT, "saturday", "nap_safe") if o.region == "Lakeside"]
    assert lakeside and not any(o.out_of_town for o in lakeside)


# --- Adult stop --------------------------------------------------------------------------------


def test_every_out_of_town_option_has_an_adult_stop_unless_the_kid_stop_is_new_and_it_says_so():
    w = world()
    for kind in ("nap_safe", "nap_stretch"):
        for option in engine.ranked(w, SAT, "saturday", kind):
            if not option.out_of_town:
                continue
            has_adult = any(s.role == "adults" for s in option.stops)
            if not has_adult:
                assert engine.is_new(w, option.main_id)
                assert any("Kids-only" in r for r in option.reasons)


def test_kids_only_is_refused_once_the_kid_stop_has_been_visited():
    w = world(visits={10: [date(2026, 6, 1)]})
    draft, problems = engine.build(w, SAT, "saturday", "nap_safe", [10])
    assert any("adult stop" in p for p in problems)
    assert not any(o.idea_ids == (10,) for o in engine.ranked(w, SAT, "saturday", "nap_safe"))


def test_kids_only_exception_can_be_switched_off():
    w = world(rules={"kids_only_exception": False})
    for option in engine.ranked(w, SAT, "saturday", "nap_safe"):
        if option.out_of_town:
            assert any(s.role == "adults" for s in option.stops)


def test_out_of_town_stops_share_an_area():
    w = world()
    for option in engine.ranked(w, SAT, "saturday", "nap_safe"):
        towns = {w.ideas[i].town for i in option.idea_ids}
        if option.out_of_town:
            assert len(towns) == 1


# --- Novelty -----------------------------------------------------------------------------------


def test_an_idea_visited_in_the_last_eight_weeks_is_never_proposed():
    recent = SAT - timedelta(weeks=7)
    w = world(visits={1: [recent]})
    for kind in ("nap_safe", "nap_stretch"):
        assert not any(1 in o.idea_ids for o in engine.ranked(w, SAT, "saturday", kind))
    _, problems = engine.build(w, SAT, "saturday", "nap_safe", [1, 4])
    assert any("inside 8 weeks" in p for p in problems)


def test_an_idea_visited_nine_weeks_ago_may_come_back():
    w = world(visits={1: [SAT - timedelta(weeks=9)]})
    assert any(1 in o.idea_ids for o in engine.ranked(w, SAT, "saturday", "nap_safe"))


def test_new_places_rank_first():
    ideas = [idea(1, "Old Favorite", role="kids", cost=0), idea(2, "Brand New", role="kids", cost=0)]
    w = world(ideas, visits={1: [date(2026, 6, 6)]})
    assert engine.ranked(w, SAT, "saturday", "nap_safe")[0].main_id == 2


# --- Budget and cost ---------------------------------------------------------------------------


def test_no_option_can_push_the_month_past_the_budget():
    w = world(plans=[past(date(2027, 3, 6), cost=140)], today=date(2027, 3, 10))
    c = engine.counters(w, date(2027, 3, 13))
    assert c.budget_left == 10
    for kind in ("nap_safe", "nap_stretch"):
        for option in engine.ranked(w, date(2027, 3, 13), "saturday", kind):
            assert option.cost <= 10
    _, problems = engine.build(w, date(2027, 3, 13), "saturday", "nap_safe", [20, 22])
    assert any("budget" in p or "left this month" in p for p in problems)


def test_the_estimate_counts_until_the_actual_is_logged():
    w = world(plans=[past(date(2027, 3, 6), cost=42, status="decided")], today=date(2027, 3, 10))
    assert engine.counters(w, date(2027, 3, 13)).spent == 42


def test_cheapest_first_when_all_else_is_equal():
    ideas = [idea(1, "Pricey Place", role="kids", cost=30), idea(2, "Free Place", role="kids", cost=0)]
    assert engine.ranked(world(ideas), SAT, "saturday", "nap_safe")[0].main_id == 2


def test_member_admissions_count_as_zero():
    ideas = [idea(2, "City Zoo", role="kids", cost=37)]
    cover = [Coverage(pass_id=1, pass_name="zoo membership", idea_id=2, coverage="free",
                      expiry=date(2027, 12, 31))]
    option = engine.ranked(world(ideas, coverages=cover), SAT, "saturday", "nap_safe")[0]
    assert option.cost == 0 and option.stops[0].covered_by == "zoo membership"
    assert "card and a photo ID" in " ".join(option.packing)


def test_an_expired_membership_no_longer_covers():
    ideas = [idea(2, "City Zoo", role="kids", cost=37)]
    cover = [Coverage(1, "zoo membership", 2, "free", expiry=date(2027, 1, 31))]
    assert engine.ranked(world(ideas, coverages=cover), SAT, "saturday", "nap_safe")[0].cost == 37


def test_a_once_a_year_pass_visit_is_kept_when_a_membership_is_nearly_as_good():
    ideas = [idea(2, "Other Zoo", role="kids", cost=16)]
    cover = [
        Coverage(1, "zoo membership", 2, "half"),
        Coverage(2, "city pass", 2, "free", visits_allowed=1),
    ]
    p = engine.price(world(ideas, coverages=cover), ideas[0], SAT)
    assert (p.cost, p.covered_by, p.uses_visit) == (8, "zoo membership", False)


def test_the_pass_visit_is_spent_when_it_saves_enough():
    ideas = [idea(2, "Science Hall", role="kids", cost=64)]
    cover = [Coverage(1, "museum card", 2, "half"), Coverage(2, "city pass", 2, "free", visits_allowed=1)]
    p = engine.price(world(ideas, coverages=cover), ideas[0], SAT)
    assert (p.cost, p.covered_by, p.uses_visit) == (0, "city pass", True)


def test_a_used_up_pass_visit_is_not_offered():
    ideas = [idea(2, "Science Hall", role="kids", cost=64)]
    cover = [Coverage(2, "city pass", 2, "free", visits_allowed=1, visits_used=1)]
    assert engine.price(world(ideas, coverages=cover), ideas[0], SAT).cost == 64


def test_an_idea_with_no_known_price_is_not_proposed():
    ideas = [idea(1, "Mystery Museum", role="kids", cost=None), idea(2, "Library", role="kids", cost=0)]
    w = world(ideas)
    assert all(o.main_id == 2 for o in engine.ranked(w, SAT, "saturday", "nap_safe"))


def test_soft_target_spreads_the_budget_over_the_saturdays_left():
    c = engine.counters(world(), SAT)
    assert c.saturdays_left == 4 and c.soft_target == 37.5


def test_gas_is_not_counted_unless_switched_on():
    ideas = [idea(10, "Nature Center", town="Lakeside", region="Lakeside", drive=30, role="kids", cost=0),
             idea(11, "Main Street", town="Lakeside", region="Lakeside", drive=30, role="adults", cost=10,
                  minutes=40)]
    assert engine.ranked(world(ideas), SAT, "saturday", "nap_safe")[0].cost == 10
    w = world(ideas, rules={"count_gas": True, "gas_per_drive_minute": 0.1})
    assert engine.ranked(w, SAT, "saturday", "nap_safe")[0].cost == 16


def test_a_pass_purchase_counts_only_when_the_setting_says_so():
    purchases = [(date(2027, 3, 1), 100.0)]
    assert engine.counters(world(pass_purchases=purchases), SAT).spent == 0
    w = world(pass_purchases=purchases, rules={"pass_cost_in_budget": True})
    assert engine.counters(w, SAT).spent == 100


# --- Open and closed ---------------------------------------------------------------------------


def test_a_venue_closed_that_month_is_never_proposed():
    ideas = [idea(1, "Summer Farm", role="kids", cost=0, months=frozenset({4, 5, 6, 7, 8, 9, 10})),
             idea(2, "Library", role="kids", cost=0)]
    w = world(ideas)
    assert all(1 not in o.idea_ids for o in engine.ranked(w, SAT, "saturday", "nap_safe"))
    _, problems = engine.build(w, SAT, "saturday", "nap_safe", [1])
    assert any("closed that month" in p for p in problems)


def test_a_venue_closed_that_day_is_never_proposed():
    ideas = [idea(1, "Weekday Museum", role="kids", cost=0, hours={"default": ["09:00", "17:00"], "sat": None}),
             idea(2, "Library", role="kids", cost=0)]
    w = world(ideas)
    assert all(1 not in o.idea_ids for o in engine.ranked(w, SAT, "saturday", "nap_safe"))


def test_a_seasonal_idea_follows_its_own_date_range():
    lights = idea(1, "Zoo Lights", role="both", cost=0, season=("11-21", "12-31"),
                  hours={"default": ["17:00", "21:00"]})
    w = world([lights], today=date(2026, 12, 14))
    assert engine.propose(w, date(2026, 12, 16), "evening").options
    assert not engine.propose(world([lights], today=date(2027, 1, 18)), date(2027, 1, 20), "evening").options


def test_a_place_that_opens_too_late_for_the_window_is_not_proposed():
    ideas = [idea(1, "Late Museum", role="kids", cost=0, hours={"default": ["12:30", "17:00"]})]
    assert engine.ranked(world(ideas), SAT, "saturday", "nap_safe") == []


def test_arrivals_wait_for_the_door_and_never_long():
    ideas = [idea(20, "Science Hall", town="Big City", region="Big City", drive=65, role="kids", cost=0,
                  minutes=90, hours={"default": ["10:00", "17:00"]}),
             idea(22, "Roastery", town="Big City", region="Big City", drive=65, role="adults", cost=5,
                  minutes=30, hours={"default": ["07:00", "18:00"]})]
    for option in engine.ranked(world(ideas), SAT, "saturday", "nap_safe"):
        hall = next(s for s in option.stops if s.idea_id == 20)
        assert hall.arrive >= minutes("10:00")


def test_paused_and_retired_ideas_are_never_proposed():
    ideas = [idea(1, "Paused Place", role="kids", cost=0, status="paused"),
             idea(2, "Inbox Place", role="kids", cost=0, status="inbox"),
             idea(3, "Library", role="kids", cost=0)]
    assert all(o.main_id == 3 for o in engine.ranked(world(ideas), SAT, "saturday", "nap_safe"))


# --- Equipment ---------------------------------------------------------------------------------

BIKES = Equipment("bikes", "Bikes", months=frozenset(range(3, 12)), min_feels_like=50, max_wind=20,
                  dry=True, packing=("Helmets",))
KAYAKS = Equipment("kayaks", "Kayaks", months=frozenset({6, 7, 8, 9}), min_feels_like=75, max_wind=10,
                   no_storms=True, packing=("Life jackets for both children",))


def bike_world(day_today=TODAY, forecast=None, **kw):
    ideas = [idea(1, "Park Loop Ride", role="both", cost=0, setting="outdoor", equipment="bikes",
                  hours={"default": ["07:00", "20:00"]}),
             idea(2, "Library", role="kids", cost=0)]
    return world(ideas, today=day_today, equipment={"bikes": BIKES, "kayaks": KAYAKS}, forecast=forecast, **kw)


def test_a_bike_idea_is_never_proposed_outside_its_season():
    w = bike_world(day_today=date(2027, 1, 13))
    assert all(1 not in o.idea_ids for o in engine.ranked(w, date(2027, 1, 16), "saturday", "nap_safe"))


def test_a_bike_idea_is_never_proposed_under_its_weather_limits():
    cold = Forecast(feels_like=45, precip=0, wind=5)
    assert all(1 not in o.idea_ids for o in engine.ranked(bike_world(forecast=cold), SAT, "saturday", "nap_safe"))
    windy = Forecast(feels_like=65, precip=0, wind=25)
    assert all(1 not in o.idea_ids for o in engine.ranked(bike_world(forecast=windy), SAT, "saturday", "nap_safe"))
    fine = Forecast(feels_like=65, precip=0, wind=5)
    ok = engine.ranked(bike_world(forecast=fine), SAT, "saturday", "nap_safe")
    assert any(1 in o.idea_ids for o in ok)
    assert "Helmets" in next(o for o in ok if 1 in o.idea_ids).packing


def test_a_kayak_idea_needs_its_season_and_no_storms():
    ideas = [idea(1, "Lake Paddle", role="both", cost=0, setting="outdoor", equipment="kayaks",
                  hours={"default": ["07:00", "20:00"]})]
    gear = {"kayaks": KAYAKS}
    july = date(2027, 7, 10)
    calm = Forecast(feels_like=85, precip=10, wind=5)
    storm = Forecast(feels_like=85, precip=10, wind=5, storms=True)
    assert engine.ranked(world(ideas, today=date(2027, 7, 7), equipment=gear, forecast=calm), july,
                         "saturday", "nap_safe")
    assert not engine.ranked(world(ideas, today=date(2027, 7, 7), equipment=gear, forecast=storm), july,
                             "saturday", "nap_safe")
    assert not engine.ranked(world(ideas, equipment=gear, forecast=calm), SAT, "saturday", "nap_safe")


def test_equipment_the_family_does_not_own_rules_an_idea_out():
    ideas = [idea(1, "Ski Hill", role="both", cost=0, equipment="skis")]
    assert engine.ranked(world(ideas), SAT, "saturday", "nap_safe") == []


def test_equipment_that_cannot_travel_keeps_out_of_town_rides_paused():
    ideas = [idea(1, "Lakeside Trail", town="Lakeside", region="Lakeside", drive=35, role="both", cost=0,
                  setting="outdoor", equipment="bikes", hours={"default": ["07:00", "20:00"]}),
             idea(11, "Main Street", town="Lakeside", region="Lakeside", drive=35, role="adults", cost=5,
                  minutes=30)]
    gear = {"bikes": BIKES}
    assert not engine.ranked(world(ideas, equipment=gear), SAT, "saturday", "nap_safe")
    travels = {"bikes": Equipment("bikes", "Bikes", months=frozenset(range(3, 12)), travels=True)}
    assert engine.ranked(world(ideas, equipment=travels), SAT, "saturday", "nap_safe")


# --- Weather -----------------------------------------------------------------------------------


def test_an_outdoor_stop_in_bad_weather_is_flagged_and_ranked_down():
    cold = Forecast(feels_like=30, precip=10)
    ranked = engine.ranked(world(forecast=cold), SAT, "saturday", "nap_safe")
    zoo = next(o for o in ranked if 2 in o.idea_ids)
    assert any(f.startswith("Weather") for f in zoo.flags)
    assert ranked[0].has_outdoor is False


def test_rain_fails_the_weather_rule_too():
    wet = Forecast(feels_like=60, precip=55)
    zoo = next(o for o in engine.ranked(world(forecast=wet), SAT, "saturday", "nap_safe") if 2 in o.idea_ids)
    assert "rain" in " ".join(zoo.flags)


def test_the_forecast_only_counts_inside_seven_days():
    cold = Forecast(feels_like=10, precip=90)
    w = world(forecast=cold, today=date(2027, 2, 1))
    zoo = next(o for o in engine.ranked(w, SAT, "saturday", "nap_safe") if 2 in o.idea_ids)
    assert zoo.forecast is None and not zoo.flags


def test_an_option_with_an_outdoor_stop_carries_an_indoor_backup():
    ideas = [idea(2, "City Zoo", role="kids", cost=0, category="zoo", setting="outdoor"),
             idea(3, "Library", role="kids", cost=0, category="library", status="active")]
    w = world(ideas, visits={3: [date(2026, 5, 2)]})
    option = options(w)[0]
    assert option.main_id == 2 and option.has_outdoor
    assert option.backup is not None and not option.backup.has_outdoor
    assert engine.validate(w, option.backup) == []


def test_an_indoor_option_has_no_backup():
    ideas = [idea(3, "Library", role="kids", cost=0)]
    assert options(world(ideas))[0].backup is None


# --- Blackout dates ----------------------------------------------------------------------------


def test_a_no_outing_blackout_gives_no_options():
    w = world(blackouts=[Blackout(SAT, "Family wedding", "no_outing")])
    proposal = engine.propose(w, SAT)
    assert proposal.options == [] and "Family wedding" in proposal.notes[0]
    _, problems = engine.build(w, SAT, "saturday", "nap_safe", [1])
    assert any("blacked out" in p for p in problems)


def test_a_no_nap_stretch_blackout_offers_nap_safe_only():
    w = world(blackouts=[Blackout(SAT, "Party at 2:00", "no_nap_stretch")])
    assert all(o.kind == "nap_safe" for o in options(w))


def test_a_no_out_of_town_blackout_keeps_the_day_in_town():
    w = world(blackouts=[Blackout(SAT, "Staying close", "no_out_of_town")])
    assert options(w) and not any(o.out_of_town for o in options(w))


# --- Ranking -----------------------------------------------------------------------------------


def test_a_different_category_from_the_last_two_saturdays_ranks_higher():
    ideas = [idea(1, "Museum A", role="kids", cost=0, category="museum"),
             idea(2, "Nature Walk", role="kids", cost=0, category="nature")]
    visits = {1: [date(2026, 6, 6)], 2: [date(2026, 6, 6)]}
    plans = [past(date(2027, 2, 20), categories=("museum",)), past(date(2027, 2, 27), categories=("museum",))]
    w = world(ideas, visits=visits, plans=plans)
    assert engine.ranked(w, SAT, "saturday", "nap_safe")[0].main_id == 2


def test_a_pass_about_to_expire_ranks_higher():
    ideas = [idea(1, "Zoo A", role="kids", cost=0), idea(2, "Zoo B", role="kids", cost=0)]
    visits = {1: [date(2026, 6, 6)], 2: [date(2026, 6, 6)]}
    cover = [Coverage(1, "zoo membership", 2, "free", expiry=SAT + timedelta(days=20))]
    top = engine.ranked(world(ideas, visits=visits, coverages=cover), SAT, "saturday", "nap_safe")[0]
    assert top.main_id == 2 and any("runs out" in r for r in top.reasons)


def test_a_good_past_rating_lifts_a_repeat():
    ideas = [idea(1, "Liked", role="kids", cost=0), idea(2, "Disliked", role="kids", cost=0)]
    visits = {1: [date(2026, 6, 6)], 2: [date(2026, 6, 6)]}
    w = world(ideas, visits=visits, ratings={1: 3.0, 2: 1.0})
    assert engine.ranked(w, SAT, "saturday", "nap_safe")[0].main_id == 1


def test_weights_come_from_settings():
    ideas = [idea(1, "Old Free Place", role="kids", cost=0), idea(2, "New Pricey Place", role="kids", cost=30)]
    visits = {1: [date(2026, 6, 6)]}
    assert engine.ranked(world(ideas, visits=visits), SAT, "saturday", "nap_safe")[0].main_id == 2
    w = world(ideas, visits=visits, rules={"w_new_main": 0.0})
    assert engine.ranked(w, SAT, "saturday", "nap_safe")[0].main_id == 1


# --- Learning and wildcards --------------------------------------------------------------------


def test_a_learned_note_reorders_choices():
    ideas = [idea(1, "Zoo", role="kids", cost=0, setting="outdoor", category="zoo"),
             idea(2, "Museum", role="kids", cost=0)]
    mild = Forecast(feels_like=43, precip=0)
    plain = engine.ranked(world(ideas, forecast=mild), SAT, "saturday", "nap_safe")
    note = NoteEffect(1, {"setting": "outdoor", "feels_like_lt": 45}, -3.0, "outdoor plans under 45 get turned down")
    learned = engine.ranked(world(ideas, forecast=mild, note_effects=[note]), SAT, "saturday", "nap_safe")
    assert plain[0].score == plain[1].score
    assert learned[0].main_id == 2


def test_learned_notes_cannot_loosen_a_house_rule():
    note = NoteEffect(1, {"region": "Far City"}, +50.0, "the family loves Far City")
    w = world(note_effects=[note])
    assert not any(o.region == "Far City" for o in engine.ranked(w, SAT, "saturday", "nap_safe"))
    spent = world(note_effects=[note], plans=[past(date(2027, 3, 13), cost=145, status="decided")])
    for kind in ("nap_safe", "nap_stretch"):
        for option in engine.ranked(spent, SAT, "saturday", kind):
            assert option.cost <= 5


def test_one_option_in_four_is_a_wildcard():
    w = world(rules={"wildcard_every": 4})
    flags = []
    seq = 0
    for week in range(8):
        opts = options(w, SAT, seq=seq)
        flags.extend(o.wildcard for o in opts)
        seq += len(opts)
        del week
    assert len(flags) == 16 and sum(flags) == 4


def test_a_wildcard_ignores_the_learned_notes_and_still_passes_every_rule():
    note = NoteEffect(1, {"town": "Home"}, -50.0, "stay away from home")
    w = world(rules={"wildcard_every": 1}, note_effects=[note])
    opts = options(w)
    assert opts and all(o.wildcard for o in opts)
    assert all(engine.validate(w, o) == [] for o in opts)
    assert "learned" not in opts[0].factors


# --- Re-roll, swap and plans Claude chooses -----------------------------------------------------


def test_reroll_returns_a_different_option_that_passes_every_rule():
    w = world()
    first = options(w)
    again = engine.reroll(w, SAT, "saturday", "nap_safe", [o.signature for o in first], keep=first[1:])
    assert again is not None and again.signature != first[0].signature
    assert again.kind == "nap_safe" and engine.validate(w, again) == []


def test_reroll_runs_dry_instead_of_breaking_a_rule():
    ideas = [idea(1, "Only Place", role="kids", cost=0)]
    w = world(ideas)
    first = options(w)
    assert engine.reroll(w, SAT, "saturday", "nap_safe", [o.signature for o in first]) is None


def test_swap_choices_keep_the_plan_valid():
    w = world()
    option = engine.ranked(w, SAT, "saturday", "nap_safe")[0]
    index = next(i for i, s in enumerate(option.stops) if s.role in engine.MAIN_ROLES)
    choices = engine.swap_choices(w, option, index)
    assert choices
    for choice in choices:
        assert option.stops[index].idea_id not in choice.idea_ids
        assert engine.validate(w, choice) == []


def test_a_plan_that_breaks_a_rule_comes_back_with_its_violations():
    w = world()
    draft, problems = engine.build(w, SAT, "saturday", "nap_safe", [30, 31])
    assert problems, "Far City cannot be nap-safe"
    draft, problems = engine.build(w, SAT, "saturday", "nap_safe", [4])
    assert any("stop for the kids" in p for p in problems)
    draft, problems = engine.build(w, SAT, "saturday", "nap_safe", [999])
    assert draft is None and problems


def test_build_works_out_the_times_and_cost_itself():
    w = world()
    draft, problems = engine.build(w, SAT, "saturday", "nap_safe", [1, 4])
    assert problems == [] and draft.cost == 12
    assert draft.leave >= minutes("08:00") and draft.home <= minutes("13:00")


# --- Other dates -------------------------------------------------------------------------------


def test_plan_a_day_produces_a_plan_for_a_weekday_evening():
    ideas = [*base_ideas(), idea(40, "Riverfront Playground", role="kids", cost=0, setting="outdoor",
                                 category="park", hours=None, minutes=60)]
    w = world(ideas)
    wednesday = date(2027, 3, 10)
    proposal = engine.propose(w, wednesday, "evening")
    assert proposal.options
    option = proposal.options[0]
    assert option.kind == "other" and option.leave >= minutes("17:00") and option.home <= minutes("20:00")


def test_the_afternoon_window_runs_three_thirty_to_six():
    option = options(world(), date(2027, 3, 10), window_key="afternoon")[0]
    assert option.leave >= minutes("15:30") and option.home <= minutes("18:00")


def test_a_full_day_counts_as_a_nap_stretch_day():
    option = options(world(), date(2027, 3, 10), window_key="full_day")[0]
    assert option.kind == "nap_stretch" and option.home <= minutes("18:00")


def test_a_weekday_plan_does_not_use_up_an_out_of_town_saturday():
    w = world(plans=[past(date(2027, 3, 10), oot=True)], today=date(2027, 3, 11))
    assert engine.counters(w, date(2027, 3, 13)).out_of_town_used == 0


def test_surprise_me_returns_open_in_town_ideas_for_right_now():
    w = world(today=SAT)
    found = engine.surprise(w, SAT, now=minutes("10:00"))
    assert found and all(not o.out_of_town and len(o.stops) == 1 for o in found)
    assert all(o.leave >= minutes("10:00") for o in found)
    assert engine.surprise(w, SAT, now=minutes("19:30")) == []


def test_unchecked_hours_come_from_the_setting_and_are_flagged():
    ideas = [idea(1, "Unchecked Museum", role="kids", cost=0, hours=None),
             idea(4, "Corner Coffee", role="adults", cost=5, minutes=40, hours={"default": ["07:00", "18:00"]})]
    option = engine.ranked(world(ideas), SAT, "saturday", "nap_safe")[0]
    museum = next(s for s in option.stops if s.idea_id == 1)
    assert museum.hours_assumed and museum.arrive >= minutes("09:00")
    cautious = world(ideas, rules={"assumed_open": "10:00"})
    for option in engine.ranked(cautious, SAT, "saturday", "nap_safe"):
        museum = next(s for s in option.stops if s.idea_id == 1)
        assert museum.hours_assumed and museum.arrive >= minutes("10:00")
    checked = [idea(1, "Checked Museum", role="kids", cost=0, hours={"default": ["09:00", "17:00"]})]
    assert not engine.ranked(world(checked), SAT, "saturday", "nap_safe")[0].stops[0].hours_assumed


def test_claudes_note_file_is_read_with_or_without_the_separator_line():
    from saturday.memory import parse
    assert parse("evidence: 4\n---\nCoffee after the kid stop rates best.") == ("Coffee after the kid stop rates best.", 4)
    assert parse("evidence: 1\nA Lawrence plan was turned down as too far.") == ("A Lawrence plan was turned down as too far.", 1)
    assert parse("status: tentative\nevidence: 2\nfirst_seen: 2026-12-01\n\nTwo lines\nof text.") == ("Two lines of text.", 2)
    assert parse("Just the note.") == ("Just the note.", None)


def test_counters_leave_out_the_day_being_planned():
    w = world(plans=[past(SAT, cost=60, status="decided", oot=True, kind="nap_stretch")])
    c = engine.counters(w, SAT)
    assert (c.spent, c.out_of_town_used, c.nap_stretch_used) == (0, 0, 0)
    c = engine.counters(w, SAT, include_day=True)
    assert (c.spent, c.out_of_town_used, c.nap_stretch_used) == (60, 1, 1)


def test_today_fixture_is_before_the_first_saturday():
    assert TODAY < SAT and SAT.weekday() == 5 and HOURS_9_5


def test_lunch_lands_near_noon_instead_of_always_last():
    option = next(o for o in engine.ranked(world(), SAT, "saturday", "nap_stretch") if o.region == "Far City")
    lunch = next(s for s in option.stops if s.idea_id is None)
    assert minutes("11:00") <= lunch.arrive <= minutes("13:30")
    draft, problems = engine.build(world(), SAT, "saturday", "nap_stretch", [30, 31], lunch=True)
    assert problems == [] and any(s.idea_id is None for s in draft.stops)
