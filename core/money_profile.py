"""
The money questions and the owner's answers.

Ten plain questions, asked once and looked at again after a year. ``planner`` turns the
answers into an order for the money and limits for shares. The answers are private: they
stay in ``data/private/profile.json`` on this computer.

A question that was skipped is saved as None. "I don't know what my broker takes" must
never turn into "my broker takes nothing".
"""

from __future__ import annotations

import math
from datetime import date

from core import paths

QUESTIONS: list[dict] = [
    {"id": "spend", "type": "money", "text": "How much do you spend in a normal month?",
     "help": "Rent, food, travel, everything. A rough number is fine."},
    {"id": "steady", "type": "yesno", "text": "Does about the same income come in every month?",
     "help": "A salary or pension does. Income from a business or freelance work usually doesn't."},
    {"id": "emergency", "type": "money", "text": "How much have you put aside for emergencies?",
     "help": "Money you can reach within a day or two, for a hospital bill or a lost job. Write 0 if you have none."},
    {"id": "loans", "type": "money", "text": "How much do you still owe on costly loans?",
     "help": "Loans above about 12% interest a year: credit cards and many personal loans. "
             "Leave out a home loan. Write 0 if you have none."},
    {"id": "now", "type": "money", "text": "How much money do you want to invest?",
     "help": "All together, with what you already have in shares and funds. Leave out the emergency money from above."},
    {"id": "monthly", "type": "money", "text": "How much can you add every month?", "optional": True,
     "help": "Leave it empty if you don't know yet."},
    {"id": "goal", "type": "choice", "text": "What is this money for?",
     "help": "If there are several things, choose the one that comes first.",
     "options": [{"value": "grow", "label": "Just to grow"}, {"value": "retire", "label": "When I stop working"},
                 {"value": "house", "label": "A home"}, {"value": "study", "label": "Studies"},
                 {"value": "other", "label": "Something else"}]},
    {"id": "when", "type": "date", "text": "When will you need it?", "optional": True,
     "help": "A rough date is enough. Skip this only if the money is just meant to grow."},
    {"id": "feel", "type": "choice",
     "text": "Say you invest ₹45,000, and a year later it is worth ₹27,000. What would you do?",
     "help": "This can happen: in 2008 Indian shares lost more than half. Be honest, no answer is wrong.",
     "options": [{"value": "sell", "label": "Sell, before it falls more"}, {"value": "wait", "label": "Worry, but wait"},
                 {"value": "more", "label": "Stay calm, maybe buy more"}]},
    {"id": "order_charge", "type": "money", "text": "What does your broker take for each order, in rupees?", "optional": True,
     "help": "For shares you keep, not for day trading. Many take ₹0 to ₹20. Your broker app shows it under charges."},
]

REVIEW_AFTER_DAYS = 365
_MOST = {"order_charge": 1_000}            # beyond these, somebody typed a few zeros too many
_MOST_MONEY = 10_000_000_000
_MOST_YEARS = 60


# ── keeping the answers ──────────────────────────────────────────────────────
def load() -> dict | None:
    """The saved answers by question id, with ``saved_at``. None when the questions were
    never answered, or the file cannot be used, and then they have to be asked again."""
    saved = paths.read_json(_file())
    if not isinstance(saved, dict):
        return None
    answers, wrong = _read(saved)
    return None if wrong else {**answers, "saved_at": saved.get("saved_at")}


def save(answers: dict) -> dict:
    """Keep the answers and return them as ``load()`` would. ValueError when something in
    them has to be corrected first; what was saved before then stays as it is."""
    wrong = problems(answers)
    if wrong:
        raise ValueError(" ".join(wrong))
    profile = {**_read(answers)[0], "saved_at": paths.stamp()}
    paths.write_json(_file(), profile)
    return profile


def needs_review(profile: dict | None) -> bool:
    """True when the answers are more than a year old."""
    age = paths.age_hours((profile or {}).get("saved_at"))
    return age is not None and age > REVIEW_AFTER_DAYS * 24


def _file() -> str:
    return paths.private("profile.json")


# ── checking what was typed ──────────────────────────────────────────────────
def problems(answers: dict) -> list[str]:
    """One sentence for everything that is missing or cannot be right, in the order of the
    questions. An empty list means the answers can be used."""
    if not isinstance(answers, dict):
        return ["Answer the questions first."]
    clean, wrong = _read(answers)
    if clean["now"] == 0 and not clean["monthly"]:
        wrong["now"] = "Write how much you want to invest, or how much you can add every month."
    if clean["when"]:
        day, today = date.fromisoformat(clean["when"]), paths.today_ist()
        if day <= today:
            wrong["when"] = "The day you need the money has to be in the future."
        elif day.year - today.year > _MOST_YEARS:
            wrong["when"] = f"The day you need the money is more than {_MOST_YEARS} years away. Check the year."
    elif "when" not in wrong and clean["goal"] not in (None, "grow"):
        wrong["when"] = "When will you need the money? A rough date is enough."
    return [wrong[q["id"]] for q in QUESTIONS if q["id"] in wrong]


def _read(answers: dict) -> tuple[dict, dict[str, str]]:
    """The answers as real numbers, days and choices, None where there is none, and a
    sentence for each one that is missing or cannot be read. Both by question id."""
    clean, wrong = {}, {}
    for q in QUESTIONS:
        id, value = q["id"], answers.get(q["id"])
        if _blank(value):
            clean[id] = None
            if not q.get("optional"):
                wrong[id] = f"You still have to answer: {q['text']}"
            continue
        clean[id], complaint = _READ[q["type"]](value, q)
        if complaint:
            wrong[id] = f"{complaint} {q['text']}"
    return clean, wrong


def _blank(value) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _money(value, q: dict) -> tuple[float | None, str | None]:
    """'₹45,000' and 45000 are the same amount."""
    if isinstance(value, str):
        value = value.replace("₹", "").replace(",", "").strip()
    try:
        amount = math.nan if isinstance(value, bool) else float(value)
    except (TypeError, ValueError, OverflowError):
        amount = math.nan
    if not math.isfinite(amount):
        return None, "Write a number in rupees, like 12000:"
    if amount < 0:
        return None, "This can't be less than 0:"
    if amount == 0 and q["id"] == "spend":
        return None, "Write a number above 0, even a rough one:"
    if amount > _MOST.get(q["id"], _MOST_MONEY):
        return None, "This number looks too big, check the zeros:"
    return amount, None


def _choice(value, q: dict) -> tuple[str | None, str | None]:
    if any(value == option["value"] for option in q["options"]):
        return value, None
    return None, "Choose one of the answers:"


def _yes_or_no(value, q: dict) -> tuple[bool | None, str | None]:
    return (value, None) if isinstance(value, bool) else (None, "Answer yes or no:")


def _day(value, q: dict) -> tuple[str | None, str | None]:
    try:
        return date.fromisoformat(value.strip()).isoformat(), None
    except (AttributeError, ValueError):
        return None, "Choose a day, like 2035-06-30:"


_READ = {"money": _money, "choice": _choice, "yesno": _yes_or_no, "date": _day}
