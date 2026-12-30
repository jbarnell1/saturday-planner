"""The schedule: what runs when, without anyone remembering to start it.

    Wednesday 6:00 AM      build this Saturday's options, then nudge "options ready"
    Thursday noon          nudge again if nothing is decided
    Thursday and Friday    re-check the forecast at 6:00 PM
    Sunday 9:00 AM         remind about wrap-up
    Sunday night           reflection
    Monday morning         discovery (when switched on)
    The 1st                last month's summary

Every time is a setting. Each run is recorded once per slot, so a restart never repeats a job,
and a job missed while the app was down still runs if it is not too late to matter.
"""

from __future__ import annotations

import logging
import threading
from datetime import date, datetime, timedelta

from . import care, daily, delivery, engine, routines
from .claude import Claude
from .notify import Notifier
from .places import PlacesError, is_activity
from .plans import Planner, clock_label
from .rules import DAYS, parse_when

log = logging.getLogger("saturday.scheduler")

# job -> (the setting that holds its time, hours after the slot it is still worth running)
SCHEDULE: dict[str, tuple[str, int]] = {
    "weekly_plan": ("plan_at", 60),
    "undecided": ("undecided_at", 30),
    "forecast_check": ("forecast_at", 6),
    "wrapup_reminder": ("wrapup_at", 36),
    "reflect": ("reflect_at", 24),
    "discover": ("discover_at", 24),
    "verify": ("verify_at", 24),
    "monthly_summary": ("summary_at", 72),
}


def latest_slot(when: str, now: datetime) -> datetime:
    """The most recent moment at or before `now` that a schedule like 'thu 18:00, fri 18:00' names."""
    best: datetime | None = None
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    for day, minute in parse_when(when):
        if day in DAYS:
            back = (now.weekday() - DAYS.index(day)) % 7
            moment = midnight - timedelta(days=back) + timedelta(minutes=minute)
            if moment > now:
                moment -= timedelta(days=7)
        else:
            moment = midnight.replace(day=int(day)) + timedelta(minutes=minute)
            if moment > now:
                last_month = (midnight.replace(day=1) - timedelta(days=1)).replace(day=int(day))
                moment = last_month + timedelta(minutes=minute)
        if best is None or moment > best:
            best = moment
    assert best is not None
    return best


class Jobs:
    def __init__(self, planner: Planner, claude: Claude, notifier: Notifier):
        self.planner = planner
        self.claude = claude
        self.notifier = notifier
        self.db = planner.db

    def run(self, job: str) -> str:
        return getattr(self, job)()

    def daily_prompt(self, day: date, slot: daily.Slot) -> str:
        verse = daily.reading(day, slot)
        title, detail = daily.suggestion(day, slot)
        body = f"{verse.reference} (WEB)"
        if self.db.meta("reference_only") != "yes" and not self.notifier.settings.care_enabled:
            body = (f"{verse.text} ({verse.reference}, WEB)\n\n{daily.PRACTICE[verse.reference]}"
                    f"\n\n{title}. {detail}")
        review = self.notifier.settings.care_enabled and day.weekday() == 6 and slot.name == "Evening"
        self.notifier.send("daily", f"{slot.name} reflection", body,
                           path="/review" if review else "/today", dedupe=f"daily:{day}:{slot.name}", tags="book")
        return verse.reference

    # --- the jobs -----------------------------------------------------------------------------

    def weekly_plan(self) -> str:
        planner = self.planner
        day = planner.this_saturday()
        if planner.current(day):
            return f"{day} already has a plan"
        world = planner.world(warm=False)
        if "no_outing" in engine.blackout_effects(world, day):
            reason = next((b.reason for b in world.blackouts if b.date == day), "")
            self.notifier.send("options", f"No outing this Saturday ({day:%b %d})", reason or "Blacked out.",
                               path="/plan", dedupe=f"options:{day}")
            return "blackout: no outing"
        # Options someone already built by hand this week are left alone.
        result = {"used": True, "note": ""} if planner.options(day) else self.claude.weekly_plan(day)
        options = planner.options(day)
        lines = [f"{'Nap-safe' if p['kind'] == 'nap_safe' else 'Nap-stretch'}: "
                 f"{' + '.join(s['name'] for s in p['stops'])} (${p['est_cost']:.0f}, home "
                 f"{clock_label(p['home'])})" for p in options]
        if not result["used"]:
            lines.append(result["note"])
        self.notifier.send(
            "options", f"Options ready for Saturday {day:%b %d}" if options else f"No options fit Saturday {day:%b %d}",
            "\n".join(lines) or "Nothing in the idea bank fits. Add ideas or check the budget.",
            path="/plan", dedupe=f"options:{day}")
        return f"{len(options)} options. {result['note'] or 'Options were already on the table.'}"[:300]

    def undecided(self) -> str:
        planner = self.planner
        day = planner.this_saturday()
        if not planner.undecided(day):
            return "nothing to nudge"
        if not planner.options(day):
            self.claude.weekly_plan(day)
        self.notifier.send("undecided", f"Not decided yet: Saturday {day:%b %d}",
                           "Pick an option and talk it over by this evening.", path="/plan",
                           dedupe=f"undecided:{day}", tags="warning")
        return "nudged"

    def forecast_check(self) -> str:
        planner = self.planner
        day = planner.this_saturday()
        result = planner.recheck_forecast(day)
        if result is None:
            return "no settled plan to check"
        if result["hours"]:
            self.notifier.send("hours", f"Check the hours for Saturday {day:%b %d}", "\n".join(result["hours"]),
                               path="/plan", dedupe=f"hours:{day}:{planner.today()}", tags="warning")
        if not result["problem"]:
            hours = "; hours need a look: " + "; ".join(result["hours"]) if result["hours"] else ""
            return "forecast is fine" + hours
        backup = result["backup"]
        body = f"The forecast now says: {result['problem']}."
        if backup:
            body += " Backup, one tap away: " + " + ".join(s["name"] for s in backup["stops"]) + "."
        self.notifier.send("weather", f"Weather flag for Saturday {day:%b %d}", body, path="/plan",
                           dedupe=f"weather:{day}:{planner.today()}", tags="cloud_with_rain")
        return f"flagged: {result['problem']}"

    def wrapup_reminder(self) -> str:
        waiting = self.planner.needs_wrap_up()
        if not waiting:
            return "nothing to wrap up"
        plan = waiting[-1]
        self.notifier.send("wrapup", "How did the outing go?",
                           f"Log what was spent and a quick rating for {plan['date']}.",
                           path=f"/wrapup/{plan['id']}", dedupe=f"wrapup:{plan['id']}", tags="memo")
        return f"{len(waiting)} waiting"

    def reflect(self) -> str:
        result = self.claude.reflect()
        return f"{len(result['changed'])} note changes; {result['note']}"

    def discover(self) -> str:
        if not self.planner.rules().discovery_enabled:
            return "discovery is switched off"
        result = self.claude.discover()
        if result["found"]:
            self.notifier.send("inbox", f"{result['found']} new ideas to review", result["note"],
                               path="/ideas?status=inbox", dedupe=f"inbox:{self.planner.today()}", tags="bulb")
        return f"{result['found']} filed; {result['note']}"

    def verify(self) -> str:
        """Tuesday morning: look up this week's hours on Google Maps for every idea it can match,
        and let Claude search for a few missing prices, so Wednesday's options are built on
        checked facts and nobody has to type them in."""
        planner = self.planner
        places = planner.places
        rules = planner.rules()
        today = planner.today()
        out: list[str] = []
        ok, why = places.available()
        if ok:
            linked = missed = failed = 0
            closed: list[str] = []
            for idea in self.db.ideas(["active", "paused"]):
                cache = idea["places"] if isinstance(idea.get("places"), dict) else None
                if cache and cache.get("fetched_on") == today.isoformat():
                    continue
                if not idea.get("place_id") and ((cache or {}).get("blocked") or is_activity(idea["name"])):
                    continue  # a person unlinked it, or it is a stroll or a loop with no one place
                if cache and not cache.get("matched") and not idea.get("place_id") and \
                        (today - date.fromisoformat(cache["fetched_on"])).days < 30:
                    continue  # Google had no match last time: ask again next month, not every week
                if not places.available()[0]:
                    out.append("the month's Google Maps lookups ran out part way")
                    break
                try:
                    new = places.refresh(idea)
                except PlacesError as exc:
                    failed += 1
                    log.warning("lookup for %s failed: %s", idea["name"], exc)
                    if failed >= 3 or "429" in str(exc):  # a quota is used up: asking again cannot help
                        out.append(f"Google Maps lookups are failing: {exc}")
                        break
                    continue
                if not new.get("matched"):
                    missed += 1
                    continue
                linked += 1
                if new.get("status") == "CLOSED_PERMANENTLY" and idea["status"] == "active":
                    self.db.update_idea(idea["id"], status="paused")
                    closed.append(idea["name"])
            places.forget_stale()
            out.insert(0, f"{linked} places checked on Google Maps, {missed} with no clear match")
            if closed:
                self.notifier.send("closed", "A place in the idea bank has closed",
                                   "Google Maps lists as permanently closed: " + ", ".join(closed) +
                                   ". Paused in the idea bank.", path="/ideas?status=paused",
                                   dedupe=f"closed:{today}", tags="warning")
                out.append("paused as permanently closed: " + ", ".join(closed))
        else:
            out.append(f"no Google Maps lookups: {why}")
        if rules.price_lookup_enabled:
            ideas = self.db.ideas(["active"])
            unpriced = [i for i in ideas if i["cost"] is None]
            unpriced += [i for i in ideas if price_is_stale(i, today, rules)]
            unpriced = unpriced[: rules.price_lookups_per_run]
            if unpriced:
                result = self.claude.lookup_prices(unpriced)
                out.append(f"{len(result['priced'])} of {len(unpriced)} prices found online"
                           if result["used"] else result["note"])
        return "; ".join(out)

    def monthly_summary(self) -> str:
        planner = self.planner
        today = planner.today()
        last = today.replace(day=1) - timedelta(days=1)
        prefix = last.strftime("%Y-%m")
        done = self.db.plans("date LIKE ? AND status = 'done'", [prefix + "%"])
        spent = sum(p["actual_cost"] or 0 for p in done)
        rules = planner.rules()
        lines = [f"{len(done)} outings, ${spent:.0f} of ${rules.monthly_budget:.0f}.",
                 f"{sum(1 for p in done if p['out_of_town'])} out of town, "
                 f"{sum(1 for p in done if p['kind'] == 'nap_stretch')} nap-stretch."]
        best = max(done, key=lambda p: (p["rating_kids"] or 0) + (p["rating_adults"] or 0), default=None)
        if best and best["stops"]:
            lines.append("Best rated: " + " + ".join(s["name"] for s in best["stops"]) + ".")
        lines += pass_warnings(self.db, today, rules.pass_warn_days)
        stale = len(verification_queue(self.db, today, rules.verify_months))
        if stale:
            lines.append(f"{stale} ideas need their hours and prices checked.")
        lines.append(f"API spend: ${self.db.usage_cost(prefix):.2f}.")
        self.notifier.send("summary", f"{last:%B} in outings", "\n".join(lines), path="/settings",
                           dedupe=f"summary:{prefix}", tags="bar_chart")
        return "; ".join(lines)


def pass_warnings(db, today: date, warn_days: int) -> list[str]:
    out = []
    for p in db.passes():
        if not p["held"] or not p["expiry_date"]:
            continue
        expiry = date.fromisoformat(p["expiry_date"])
        left = (expiry - today).days
        when = f"{expiry:%b} {expiry.day}, {expiry.year}"
        if left < 0:
            out.append(f"{p['name']} expired on {when}.")
        elif left <= warn_days:
            out.append(f"{p['name']} expires in {left} days ({when}).")
    return out


def price_is_stale(idea: dict, today: date, rules) -> bool:
    """A price found online is looked up again when it is older than the re-verify span, or when
    a child has had a birthday since it was found (admission is priced by age)."""
    if idea["cost"] is None or idea["cost_source"] != "web" or not idea["cost_checked_on"]:
        return False
    found = date.fromisoformat(idea["cost_checked_on"])
    if (today - found).days > rules.verify_months * 30.4:
        return True
    for person in rules.family or []:
        if person.get("role") != "child" or not person.get("born"):
            continue
        born = date.fromisoformat(str(person["born"]))
        for year in (found.year, today.year):
            try:
                birthday = born.replace(year=year)
            except ValueError:  # 29 February
                birthday = date(year, 3, 1)
            if found < birthday <= today:
                return True
    return False


def verification_queue(db, today: date, months: int) -> list[dict]:
    """Ideas never verified, not verified in the last `months` months, or with no known price."""
    cutoff = (today - timedelta(days=months * 30.4)).isoformat()
    return [i for i in db.ideas(["active"])
            if not i["verified_on"] or i["verified_on"] < cutoff or i["cost"] is None]


class Scheduler:
    """A small loop in a daemon thread. No extra process, no cron on the host."""

    def __init__(self, jobs: Jobs, interval: float = 30.0):
        self.jobs = jobs
        self.interval = interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, name="saturday-scheduler", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.wait(self.interval if self._thread else 0):
            try:
                self.tick()
            except Exception:  # the loop must outlive any one job
                log.exception("scheduler tick failed")

    def due(self, now: datetime | None = None) -> list[tuple[str, str]]:
        """(job, slot) pairs that should run now."""
        planner = self.jobs.planner
        now = now or planner.now()
        rules = planner.rules()
        out = []
        settings = self.jobs.notifier.settings
        paused = self.jobs.db.meta("pause_daily") == now.date().isoformat()
        if not paused and (settings.daily_ntfy_url or settings.reminder_topics):
            if settings.reminder_topics:
                slots = sorted(f"{at}/{owner}" for owner, at in routines.due_by_owner(self.jobs.db, now)
                               if owner in settings.reminder_topics)
            else:
                slots = routines.due_alerts(self.jobs.db, now)
            for slot in slots:
                key = f"{now.date()}T{slot}"
                if not self.jobs.db.job_ran("routine", key):
                    out.append(("routine", key))
        daily_slot = None if paused else daily.due(self.jobs.db, now)
        if daily_slot:
            name = f"daily_{daily_slot.name.lower()}"
            key = now.date().isoformat()
            if not self.jobs.db.job_ran(name, key):
                out.append((name, key))
        for job, (setting, grace_hours) in SCHEDULE.items():
            slot = latest_slot(rules.get(setting), now)
            if now - slot > timedelta(hours=grace_hours):
                continue
            key = slot.strftime("%Y-%m-%dT%H:%M")
            if not self.jobs.db.job_ran(job, key):
                out.append((job, key))
        return out

    def tick(self, now: datetime | None = None) -> list[tuple[str, str, str]]:
        ran = []
        with self._lock:
            for job, slot in self.due(now):
                # Record first, so a crash or a slow job cannot start the same slot twice.
                self.jobs.db.record_job(job, slot, "running")
                try:
                    if job == "routine":
                        owner = int(slot.partition("/")[2] or 0)
                        day, _, at = slot.partition("/")[0].partition("T")
                        if delivery.phone_has(self.jobs.db, self.jobs.notifier.settings, owner,
                                              date.fromisoformat(day), at, now or self.jobs.planner.now()):
                            detail = "On the phone"
                        else:
                            self.jobs.notifier.send("routine", "A reminder for today", "Open Today to check your list.",
                                                    path="/today", dedupe=f"routine:{slot}", tags="clock3", owner=owner)
                            detail = "Routine reminder"
                    elif job.startswith("daily_"):
                        period = next(s for s in daily.SLOTS if job == f"daily_{s.name.lower()}")
                        if delivery.phone_has_daily(self.jobs.db, self.jobs.notifier.settings,
                                                    date.fromisoformat(slot), period,
                                                    now or self.jobs.planner.now()):
                            detail = "On the phone"
                        elif care.can_prompt(self.jobs.db, self.jobs.notifier.settings, now or self.jobs.planner.now()):
                            detail = self.jobs.daily_prompt(date.fromisoformat(slot), period)
                        else:
                            detail = "Quiet"
                    else:
                        detail = self.jobs.run(job)
                    self.jobs.db.record_job(job, slot, "ok", detail)
                except Exception as exc:
                    log.exception("job %s failed", job)
                    detail = f"{type(exc).__name__}: {exc}"
                    self.jobs.db.record_job(job, slot, "failed", detail)
                ran.append((job, slot, detail))
            for owner, key in delivery.overdue(self.jobs.db, now or self.jobs.planner.now()):
                self.jobs.notifier.send("routine", "A reminder for today", "Open Today to check your list.",
                                        path="/today", dedupe=f"phone:{owner}:{key}", tags="clock3", owner=owner,
                                        fleeting=True)
                ran.append(("phone_fallback", key, "sent"))
        return ran
