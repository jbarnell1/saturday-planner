"""Local suggestions and readings. No household text, network or model calls."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, time

from .db import DB


@dataclass(frozen=True)
class Slot:
    name: str
    start: int
    end: int
    default: str


SLOTS = (
    Slot("Morning", 6, 11, "07:15"),
    Slot("Afternoon", 12, 16, "12:30"),
    Slot("Evening", 17, 21, "17:30"),
)

# Pair an invitation with an action. The person supplies the words and the particular memory.
IDEAS = {
    "Compliments": {
        "partner": (
            (
                "Notice a quiet strength",
                "Name a moment when your partner was patient and say what you admired about it.",
            ),
            (
                "Bring back a laugh",
                "Tell your partner which joke you’re still smiling about and why you love their wit.",
            ),
            (
                "Say what you noticed",
                "Tell your partner about a small thing they did this week that made you feel loved.",
            ),
            ("See them beyond parenting", "Name a talent of your partner’s that you’d love to see more of. Say why."),
        ),
        "kids": (
            ("Catch a second try", "Tell a child exactly where you saw them keep going when something was hard."),
            ("Notice a kind choice", "Describe a kind thing your child did when they thought nobody was looking."),
            (
                "Admire their imagination",
                "Point out a detail you love in something your child made. Ask how they chose it.",
            ),
            (
                "Name their courage",
                "Tell a child about a time you saw them try something new even though it felt scary.",
            ),
        ),
    },
    "Gifts": {
        "partner": (
            (
                "Three songs, three memories",
                "Make your partner a tiny playlist. Write a line about why each song belongs.",
            ),
            ("A photo with a story", "Find an old photo of you two. Add a note about a detail you still remember."),
            ("Save the best bite", "Plate a favorite snack from the pantry and bring it to your partner with a note."),
            (
                "A pocket love letter",
                "Fold a little note about a day you’d live all over again. Slip it into their bag.",
            ),
        ),
        "kids": (
            (
                "Make a tiny treasure hunt",
                "Draw a map to a hidden favorite toy. Be the first mate while your child leads.",
            ),
            ("A bookmark just for them", "Draw a character your child loves on scrap paper. Hide it in their book."),
            (
                "Give them a golden ticket",
                "Make a ticket for a game of their choice. Set aside time to redeem it today.",
            ),
            ("A story starring them", "Draw a three-panel comic with your child as the hero and you as the sidekick."),
        ),
    },
    "Time": {
        "partner": (
            (
                "A date in the kitchen",
                "Make something warm to drink. Sit together for ten minutes with the phones away.",
            ),
            ("Take the long way", "Invite your partner on a short walk. Ask what they’ve been looking forward to."),
            (
                "Revisit a first",
                "Tell your side of a favorite early date. Ask what your partner remembers differently.",
            ),
            ("Make room for a dream", "Ask what your partner would try with a free afternoon. Listen before planning."),
        ),
        "kids": (
            ("Let a child lead", "Put the phone away for ten minutes and play by your child’s rules."),
            ("Trade places", "Ask a child to teach you a game or skill. Be a curious student."),
            ("Just the two of you", "Take a child on a short walk. Let them choose which turns to take."),
            (
                "A story in two voices",
                "Start a silly story. Take turns adding one sentence until you both like the ending.",
            ),
        ),
    },
    "Kindness": {
        "partner": (
            (
                "Protect a quiet half hour",
                "Offer to take the kids while your partner takes a break. Handle the cleanup.",
            ),
            ("Take dinner off the list", "Check what is on hand and make a plan you can cook and clean up yourself."),
            ("Follow up on a small detail", "Ask how something your partner mentioned this week turned out."),
            ("Keep a small promise", "Think back to something you told your partner you’d handle. Take the next step."),
        ),
        "kids": (
            ("Make a hard thing smaller", "Offer to do the first step of something tricky alongside your child."),
            (
                "Make space for a project",
                "Clear a spot where your child can leave something unfinished to enjoy later.",
            ),
            ("Go back and repair", "If you were short with a child, own your part. Apologize and let them respond."),
            (
                "Remember what mattered",
                "Follow up on a worry your child mentioned. Ask if they want help or a listener.",
            ),
        ),
    },
    "Affection": {
        "partner": (
            ("Make the hello count", "Pause what you’re doing when you see your partner. Smile and offer a hug."),
            ("One song together", "Put on a song you both love. Invite your partner to dance in the kitchen."),
            ("A moment of closeness", "Ask your partner if they’d like to sit close or hold hands for a little while."),
            ("Say it out loud", "Tell your partner what you missed about them the last time you were apart."),
        ),
        "kids": (
            ("Let them pick the greeting", "Offer a hug, high five or silly wave. Go with whatever your child wants."),
            (
                "Make a secret handshake",
                "Let your child invent the last move. Try it again the next time you say hello.",
            ),
            ("Love without conditions", "Tell your child you love being their parent, even on a hard day."),
            ("Bring back a favorite", "Ask your child if they’d like a familiar song, a cuddle or a story together."),
        ),
    },
}


@dataclass(frozen=True)
class Verse:
    reference: str
    chapter: str
    text: str


# World English Bible, Protestant Edition. https://ebible.org/engwebp/
VERSES = (
    Verse("1 Corinthians 16:14", "1CO16", "Let all that you do be done in love."),
    Verse("Galatians 6:2", "GAL06", "Bear one another’s burdens, and so fulfill the law of Christ."),
    Verse("Proverbs 15:1", "PRO15", "A gentle answer turns away wrath, but a harsh word stirs up anger."),
    Verse("1 Thessalonians 5:17", "1TH05", "Pray without ceasing."),
    Verse("James 1:22", "JAS01", "But be doers of the word, and not only hearers, deluding your own selves."),
    Verse(
        "1 Thessalonians 5:18",
        "1TH05",
        "In everything give thanks, for this is the will of God in Christ Jesus toward you.",
    ),
    Verse(
        "James 1:19",
        "JAS01",
        "So, then, my beloved brothers, let every man be swift to hear, slow to speak, and slow to anger;",
    ),
)


def current_slot(now: datetime) -> Slot:
    return next((slot for slot in SLOTS if now.hour <= slot.end), SLOTS[-1])


def selection(day: date, slot: Slot) -> tuple[str, str, int]:
    # Five categories and two audiences cycle through all ten pairings before repeating.
    index = day.toordinal() * len(SLOTS) + SLOTS.index(slot) + 1
    return tuple(IDEAS)[index % len(IDEAS)], ("partner", "kids")[index % 2], index // (2 * len(IDEAS))


def suggestion(day: date, slot: Slot, offset: int = 0, gesture: str = "", audience: str = "") -> tuple[str, str]:
    category, person, turn = selection(day, slot)
    choices = IDEAS[gesture or category][audience or person]
    return choices[(turn + offset) % len(choices)]


def reading(day: date, slot: Slot) -> Verse:
    return VERSES[(day.toordinal() * len(SLOTS) + SLOTS.index(slot)) % len(VERSES)]


def schedule(db: DB) -> dict[str, str]:
    return json.loads(db.meta("daily_slots") or "{}")


def save_schedule(db: DB, values: dict[str, str]) -> None:
    selected = {}
    for slot in SLOTS:
        raw = values.get(slot.name)
        if raw is not None:
            at = time.fromisoformat(raw)
            if raw != at.strftime("%H:%M") or not slot.start <= at.hour <= slot.end:
                raise ValueError("Outside the slot")
            selected[slot.name] = raw
    db.set_meta("daily_slots", json.dumps(selected))


def due(db: DB, now: datetime) -> Slot | None:
    slot = current_slot(now)
    raw = schedule(db).get(slot.name)
    if raw:
        at = time.fromisoformat(raw)
        elapsed = (now.hour - at.hour) * 60 + now.minute - at.minute
        if 0 <= elapsed < 30:
            return slot
    return None
