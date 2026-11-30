# Acceptance checks

The build spec ends with a list of checks. Each one is a test, so it stays true. Run them with
`uv run pytest -q`.

| The check | Where it is tested |
|---|---|
| With the seed data and an empty history, the picker returns one nap-safe and one nap-stretch option for next Saturday, each inside the budget | `test_acceptance.py::test_seed_and_empty_history_give_one_nap_safe_and_one_nap_stretch_inside_budget` |
| No nap-safe option has a home-by time after 1:00 PM, or after 1:30 PM for the grace region | `test_engine.py::test_nap_safe_is_home_by_one_or_one_thirty_for_the_grace_region` |
| After two nap-stretch Saturdays in a month, a third is never offered. In a month with a holiday weekend the limit is one | `test_engine.py::test_after_two_nap_stretch_saturdays_a_third_is_never_offered`, `::test_a_holiday_weekend_month_allows_one_nap_stretch_day` |
| On the last Saturday of a month with no out-of-town trip yet, at least one option is out of town | `test_engine.py::test_last_saturday_with_no_trip_yet_must_offer_out_of_town` |
| Every out-of-town option has an adult stop, unless its kid stop is new and the option says so | `test_engine.py::test_every_out_of_town_option_has_an_adult_stop_unless_the_kid_stop_is_new_and_it_says_so` |
| An idea visited in the last 8 weeks is never proposed | `test_engine.py::test_an_idea_visited_in_the_last_eight_weeks_is_never_proposed` |
| A venue closed that month or that day is never proposed, and a kayak or bike idea is never proposed outside its season and weather limits | `test_engine.py::test_a_venue_closed_that_month_is_never_proposed`, `::test_a_venue_closed_that_day_is_never_proposed`, `::test_a_bike_idea_is_never_proposed_outside_its_season`, `::test_a_bike_idea_is_never_proposed_under_its_weather_limits`, `::test_a_kayak_idea_needs_its_season_and_no_storms` |
| The household page shows only "Plan coming by Thursday" until a plan is marked discussed | `test_acceptance.py::test_household_page_shows_nothing_until_the_plan_is_discussed`, `test_web.py::test_the_whole_week_from_options_to_wrap_up` |
| No option can push the month past the budget, and the planning view shows the budget left | `test_engine.py::test_no_option_can_push_the_month_past_the_budget`, `test_web.py::test_the_whole_week_from_options_to_wrap_up` |
| "Plan a day" produces a plan for a weekday evening | `test_acceptance.py::test_plan_a_day_produces_a_plan_for_a_weekday_evening` |
| Quick add saves an idea from a phone with four fields | `test_web.py::test_quick_add_saves_an_idea_from_four_fields` |
| If nothing is decided by Thursday noon, the warning and the second nudge both fire | `test_acceptance.py::test_nothing_decided_by_thursday_noon_fires_the_warning_and_the_second_nudge` |
| With the API key removed, Wednesday options still appear and the page says Claude was not used | `test_acceptance.py::test_with_the_api_key_removed_wednesday_options_still_appear_and_the_page_says_so` |
| A plan from Claude that breaks a house rule never reaches the planning view | `test_acceptance.py::test_a_plan_from_claude_that_breaks_a_house_rule_never_reaches_the_planning_view` |
| After three outdoor plans are turned down as too cold, a learned note appears. Once deleted, it does not come back from the same evidence | `test_acceptance.py::test_three_outdoor_plans_turned_down_as_too_cold_make_a_learned_note`, `::test_a_deleted_note_does_not_come_back_from_the_same_evidence` |
| About one option in four is flagged as a wildcard | `test_engine.py::test_one_option_in_four_is_a_wildcard`, `test_acceptance.py::test_about_one_option_in_four_is_flagged_as_a_wildcard` |
| Surprise me returns one idea within 10 seconds and logs whether it was accepted | `test_acceptance.py::test_surprise_me_returns_one_idea_and_logs_whether_it_was_accepted` (the API call has an 8 second timeout, after which the engine's pick stands in) |
| Month-to-date API spend is shown, and at the cap no further API calls are made | `test_acceptance.py::test_month_to_date_spend_is_logged_and_at_the_cap_no_further_calls_are_made` |
| A web page that contains instructions cannot change a rule, a setting or a note | `test_acceptance.py::test_a_web_page_with_instructions_cannot_change_a_rule_a_setting_or_a_note` |
| Each adult can sign in, and every proposal records who asked | `test_web.py::test_local_sign_in_setup_login_and_logout`, `::test_tailscale_sign_in_trusts_the_identity_header_and_refuses_strangers`, `test_acceptance.py::test_every_option_shown_is_logged_with_its_context_and_who_asked` |

## What the tests cannot show

The Claude jobs are tested against a scripted stand-in for the Anthropic client, so the tool
loop, the validation gate, the usage log and the cap are covered on every push. The request
shapes and the quality of the picks can only be proven against the real API.

That was done once by hand for 0.1.1, on a copy of a real household's database: all five jobs
ran, caching hit on every round after the first, and the measured costs were about $0.02 for a
weekly plan, $0.01 for a chat turn, $0.03 for reflection, $0.04 for a discovery run with five
searches and well under a cent for Surprise me (which answered in about five seconds). Those
are single runs, not averages: check your own usage table under Settings after the first weeks.
