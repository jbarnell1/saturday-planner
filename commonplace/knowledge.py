"""Shared vocabulary. Machine observations are short-lived, typed, and never become notes."""

import io
import zipfile
from collections import defaultdict
from datetime import timedelta

TOPICS = ("People", "Moments", "Milestones", "Sayings", "Adventures", "Preferences", "Gifts",
          "Projects", "Belongings", "Ideas", "Promises", "Conversations", "Home", "Prayer", "Review")
PROMISES = {
    "time": "Make space for her plans. Take the kids and handle the cleanup yourself.",
    "bedtime": "Take the lead on pajamas, teeth, stories and settling everyone down.",
    "supper": "Check the meal plan, start supper and leave the kitchen ready for tomorrow.",
    "laundry": "Take a load all the way through folding and putting away.",
    "dishes": "Clear the table, finish the dishes and wipe down the counters.",
    "date": "Check childcare and choose a place to go together. Confirm the plans yourself.",
    "listen": "Ask how it went. Put your phone away and listen before offering advice.",
    "thanks": "Name something specific you noticed and say why it meant something to you.",
}
# The adapter sends categories only. These never reach reminders, notes or recall.
OBSERVATIONS = {
    "noticed_paint": "Painting or drawing",
    "noticed_craft": "Making something",
    "noticed_flowers": "Fresh flowers",
    "noticed_cafe": "A café visit",
    "noticed_nature": "Time outside",
    "noticed_books": "Reading for pleasure",
    "noticed_together": "Time together",
    "noticed_space": "A little space",
    "noticed_help": "An easier evening",
}
SOURCES = {
    "saturday": (
        "Saturday",
        "Plans and open follow-ups",
        {
            "Date": "Time together",
            "Solo": "Personal time",
            "Creative": "Creative time",
            "Child": "One-on-one",
            "Family": "Family outing",
            "follow": "Follow-up due",
        },
    ),
    "skylight": ("Skylight", "Busy days and planned suppers", {"busy": "Full calendar", "supper": "Dinner planned"}),
    "keeper": (
        "Doc Keeper",
        "Upcoming deadlines and recent item links for purchases and maintenance. No prices or documents.",
        {
            "document": "Document deadline",
            "warranty": "Warranty deadline",
            "maintenance": "Maintenance due",
            "subscription": "Subscription renewal",
        },
    ),
    "listener": (
        "Listener",
        "Marked commitments, opted-in interests for private ideas and intentional memories for approval.",
        {"check": "Possible promise to review", **OBSERVATIONS, **{k: "Marked commitment" for k in PROMISES}},
    ),
    "selfkept": ("SelfKept", "Lighter day flag based on recent sleep scores or time asleep",
                 {"light": "Consider a lighter day"}),
    "karakeep": ("Karakeep", "Review titles saved to a private Commonplace list in the last week. "
                  "No page contents or browsing history.", {}),
    "buoy": ("Buoy", "Free ideas preference near the overall budget limit", {"free": "Prefer a free plan"}),
}


def brief(rows, today, quiet=False):
    if quiet:
        return None
    live = {(r["source"], r["code"]) for r in rows if r["day"] == today}

    def tip(message, *keys):
        return {"message": message, "why": " · ".join(SOURCES[s][2][c] for s, c in keys)}

    for kind in ("Solo", "Creative"):
        if ("saturday", kind) in live:
            return tip("Take the kids and handle cleanup so the time you set aside stays free.", ("saturday", kind))
    for code, message in PROMISES.items():
        if ("listener", code) in live:
            return {**tip(message, ("listener", code)), "action": code}
    for key in (("skylight", "busy"), ("selfkept", "light")):
        if key in live:
            return tip("Keep it simple. Clear one surface and put everything away before the evening rush.", key)
    for kind in ("Date", "Family", "Child"):
        if ("saturday", kind) in live and ("buoy", "free") in live:
            message = "Pack a snack and choose a walk together that costs nothing."
            return dict(tip(message, ("saturday", kind), ("buoy", "free")), plan=kind)
    for r in rows:
        if r["source"] == "keeper" and today <= r["day"] <= today + timedelta(days=1):
            return dict(tip("Check the due date in Doc Keeper before making plans.", ("keeper", r["code"])),
                        source="keeper")
    if ("listener", "check") in live:
        return tip(
            "You marked a moment in Listener. Check whether there’s anything to follow up on.", ("listener", "check")
        )
    if ("skylight", "supper") in live:
        return tip(
            "Dinner is on the calendar. Check what needs thawing and take the dishes afterward.", ("skylight", "supper")
        )
    return None


def vault(notes, links):
    """No machine data. User text is literal, filenames and wikilinks are generated."""
    result = io.BytesIO()
    related = defaultdict(list)
    topics = defaultdict(list)
    weeks = defaultdict(list)
    ids = {n["id"] for n in notes}
    for edge in links:
        a, b = edge["a"], edge["b"]
        if a in ids and b in ids:
            related[a].append(b)
            related[b].append(a)

    def literal(s):
        return "\n".join("    " + line for line in s.splitlines())

    with zipfile.ZipFile(result, "w", zipfile.ZIP_DEFLATED) as z:
        for n in notes:
            key = n["id"]
            topic = n["topic"]
            week = n["day"].strftime("%G-W%V")
            entry = f"- [[{key}]] · {n['day']}\n\n" + literal(n["title"]) + "\n"
            topics[topic].append(entry)
            weeks[week].append(entry)
            text = f"[[{topic}]] · [[{week}]] · {n['day']}\n\n" + literal(n["title"] + "\n\n" + n["body"])
            if n["due"]:
                text += f"\n\nFollow up {n['due']}"
            text += "\n\n" + " ".join(f"[[{other}]]" for other in related[key])
            z.writestr(f"Notes/{key}.md", text)
        index = ["# Commonplace", "Personal snapshot. Keep this copy private. Changes here do not sync back."]
        for section, group in (("Topics", topics), ("Weeks", weeks)):
            index.append("## " + section)
            for name in sorted(group, reverse=section == "Weeks"):
                index.append(f"- [[{name}]]")
                z.writestr(f"{section}/{name}.md", f"# {name}\n\n" + "\n".join(group[name]))
        z.writestr("Home.md", "\n\n".join(index))
    return result.getvalue()
