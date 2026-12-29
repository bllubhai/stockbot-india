"""
The days NSE trades, and the dates that matter for a company: results, dividends,
splits, bonus shares.

The day of the week is not enough: NSE is closed on Christmas and was open on two Sundays
in 2026. So NSE's own holiday list decides. A copy of it is built in, which keeps the
answers right before the first download and when NSE cannot be reached.
"""

from __future__ import annotations

import re
import threading
from datetime import date, datetime, time, timedelta

from core import net, paths, universe

# Normal trading, the same for every stock. The biggest ones have a closing auction until 3:40 pm.
OPENS, CLOSES = time(9, 15), time(15, 30)
FILES_OUT = time(19, 0)        # NSE publishes the day's price file in the evening
DAYS_BACK = 120                # long enough to hold the last results day of nearly every company
DAYS_AHEAD = 90
SAME_RESULTS_DAYS = 45         # two results meetings closer than this are one meeting that moved

_API = "https://www.nseindia.com/api/"

# NSE's official list, read on 27 December 2026. Only days that change something: holidays
# on a weekday, and Diwali, when NSE opens for one short session even on a Sunday.
_HOLIDAYS = {
    "2025-02-26": "Mahashivratri",
    "2025-03-14": "Holi",
    "2025-03-31": "Id-Ul-Fitr (Ramadan Eid)",
    "2025-04-10": "Shri Mahavir Jayanti",
    "2025-04-14": "Dr. Baba Saheb Ambedkar Jayanti",
    "2025-04-18": "Good Friday",
    "2025-05-01": "Maharashtra Day",
    "2025-08-15": "Independence Day",
    "2025-08-27": "Ganesh Chaturthi",
    "2025-10-02": "Mahatma Gandhi Jayanti",
    "2025-10-21": "Diwali Laxmi Pujan",
    "2025-10-22": "Diwali-Balipratipada",
    "2025-11-05": "Prakash Gurpurb Sri Guru Nanak Dev",
    "2025-12-25": "Christmas",
    "2026-01-15": "Municipal Corporation Election - Maharashtra",
    "2026-01-26": "Republic Day",
    "2026-03-03": "Holi",
    "2026-03-26": "Shri Ram Navami",
    "2026-03-31": "Shri Mahavir Jayanti",
    "2026-04-03": "Good Friday",
    "2026-04-14": "Dr. Baba Saheb Ambedkar Jayanti",
    "2026-05-01": "Maharashtra Day",
    "2026-05-28": "Bakri Id",
    "2026-06-26": "Muharram",
    "2026-09-14": "Ganesh Chaturthi",
    "2026-10-02": "Mahatma Gandhi Jayanti",
    "2026-10-20": "Dussehra",
    "2026-11-08": "Diwali Laxmi Pujan",
    "2026-11-10": "Diwali-Balipratipada",
    "2026-11-24": "Prakash Gurpurb Sri Guru Nanak Dev",
    "2026-12-25": "Christmas",
    "2027-01-26": "Republic Day",
    "2027-03-10": "Id-Ul-Fitr (Ramadan Eid)",
    "2027-03-22": "Holi",
    "2027-03-26": "Good Friday",
    "2027-04-14": "Dr. Baba Saheb Ambedkar Jayanti",
    "2027-04-15": "Shri Ram Navami",
    "2027-04-19": "Shri Mahavir Jayanti",
    "2027-05-17": "Bakri Id",
    "2027-06-16": "Muharram",
    "2027-10-29": "Diwali Laxmi Pujan",
}

# Weekend days on which NSE held a normal session for the Union Budget.
_BUDGET_SESSIONS = {"2025-02-01", "2026-02-01"}

_file = universe.SavedFile(lambda: paths.market("calendar.json"))
_asking = threading.Lock()


# ── asking NSE ───────────────────────────────────────────────────────────────
def refresh(force: bool = False) -> dict:
    """Load holidays, board meetings and coming dividends, splits and bonuses. Asks NSE
    at most every 12 hours unless forced. A part that fails keeps what it had."""
    with _asking:
        saved = _file.read()
        if not universe.due(saved, force):
            return _summary(saved)
        today = paths.today_ist()
        parts = {"holidays": ("the holidays", lambda: _load_holidays(saved, today)),
                 "meetings": ("the company meetings", lambda: _load_meetings(saved, today)),
                 "actions": ("the coming dividends and splits", lambda: _load_actions(today))}
        got, problem = universe.load_all(parts)
        fresh = dict(saved)
        for news in got.values():
            fresh.update(news)
        fresh.update(
            checked_at=paths.stamp() if got else saved.get("checked_at"),
            ask_after=universe.ask_after(universe.ASK_EVERY_HOURS if got and all(p in fresh for p in parts)
                                         else universe.RETRY_HOURS),
            stale=bool(problem), note=problem)
        if got or saved:
            _file.write(fresh)
        return _summary(fresh)


def _summary(saved: dict) -> dict:
    return {
        "checked_at": saved.get("checked_at"),
        "meetings": len(saved.get("meetings") or []),
        "actions": len(saved.get("actions") or []),
        "stale": bool(saved.get("stale")),
        "note": saved.get("note"),
    }


def _rows(what: str, **params) -> list[dict]:
    rows = net.nse_json(_API + what, params=params, timeout=40)
    if not isinstance(rows, list):
        raise ValueError("NSE sent something else than a list")
    return [r for r in rows if isinstance(r, dict)]


def _nse_day(d: date) -> str:
    return d.strftime("%d-%m-%Y")


def _load_holidays(saved: dict, today: date) -> dict:
    years = dict(saved.get("holidays") or {})
    # Next year's list comes out in December. Asking for it early costs one small request.
    for year in (today.year, today.year + 1)[:2 if today.month >= 11 else 1]:
        answer = net.nse_json(_API + "holiday-master", params={"type": "trading", "year": year})
        found: dict[str, dict] = {}
        for row in (answer.get("CM") or []) if isinstance(answer, dict) else []:
            day = universe.nse_date(row.get("tradingDate"))
            if day:
                found.setdefault(day[:4], {})[day] = (row.get("description") or "a holiday").strip(" *")
        if not found and year == today.year:
            raise ValueError("NSE sent no holidays")
        years.update(found)
    return {"holidays": years}


def _load_meetings(saved: dict, today: date) -> dict:
    since = today - timedelta(days=DAYS_BACK)
    if saved.get("meetings_on"):
        since = max(since, date.fromisoformat(saved["meetings_on"]) - timedelta(days=7))
    rows = _rows("corporate-board-meetings", index="equities", from_date=_nse_day(since),
                 to_date=_nse_day(today + timedelta(days=DAYS_AHEAD)))
    if not rows:
        raise ValueError("NSE sent no board meetings")
    events, results = _read_meetings(rows)
    for symbol, days in (saved.get("results") or {}).items():
        older = [d for d in days if d < since.isoformat()]
        if older:
            results[symbol] = (older + results.get(symbol, []))[-4:]
    return {"meetings": [e for e in events if e["date"] >= today.isoformat()],
            "results": results, "meetings_on": today.isoformat()}


def _load_actions(today: date) -> dict:
    rows = _rows("corporates-corporateActions", index="equities", from_date=_nse_day(today),
                 to_date=_nse_day(today + timedelta(days=DAYS_AHEAD)))
    return {"actions": _read_actions(rows)}


# ── reading what NSE sent ────────────────────────────────────────────────────
_TOPICS = [      # kind, the words companies use, how a person would say it
    ("results", r"financial result|audited", None),
    ("bonus", r"\bbonus\b", "giving free bonus shares"),
    ("split", r"\bsplit\b|sub-?division", "splitting each share into smaller ones"),
    ("dividend", r"dividend", "paying a dividend"),
    ("rights", r"\brights\b", "selling new shares to its owners"),
    ("other", r"buy ?-?back", "buying back some of its shares"),
    ("other", r"fund[ -]?rais|rais\w* (?:of )?funds?|preferential|\bqip\b", "raising money"),
    ("other", r"amalgamation|merger|arrangement", "joining with or separating from another company"),
    ("other", r"delist", "leaving the stock exchange"),
]
_AUTOMATIC = "board meeting intimation"      # the machine-made copy of a company's own notice


def _read_meetings(rows: list[dict]) -> tuple[list[dict], dict[str, list[str]]]:
    """The meetings that still stand, and each company's results days, oldest first.

    NSE lists most meetings twice, once in the company's words and once machine-made.
    When a meeting moves, the old date stays in the list. So a cancelled date is dropped,
    and of two results dates close together only the one announced last counts.
    """
    meetings: dict[tuple, dict] = {}
    for row in rows:
        symbol, day = paths.bare(row.get("bm_symbol") or ""), universe.nse_date(row.get("bm_date"))
        if not symbol or not day:
            continue
        m = meetings.setdefault((symbol, day), {"topics": set(), "notice": "", "copy": "", "cancelled": ""})
        purpose = (row.get("bm_purpose") or "").lower()
        when = _moment(row.get("bm_timestamp"))
        if "rescheduled" in purpose:
            m["cancelled"] = max(m["cancelled"], when)
            continue
        part = "copy" if purpose == _AUTOMATIC else "notice"
        m[part] = max(m[part], when)
        words = f"{purpose} {row.get('bm_desc') or ''}"
        m["topics"].update(i for i, (_, pattern, _) in enumerate(_TOPICS) if re.search(pattern, words, re.I))

    events, dated = [], {}
    for (symbol, day), m in meetings.items():
        if m["cancelled"] and m["notice"] <= m["cancelled"]:
            continue
        if 0 in m["topics"]:
            dated.setdefault(symbol, []).append((m["notice"] or m["copy"], day, m["topics"]))
        elif m["topics"]:
            events.append(_meeting(symbol, day, m["topics"]))

    results = {}
    for symbol, found in dated.items():
        kept: list[str] = []
        for _, day, topics in sorted(found, key=lambda f: f[:2], reverse=True):
            if all(_days_apart(day, other) >= SAME_RESULTS_DAYS for other in kept):
                kept.append(day)
                events.append(_meeting(symbol, day, topics))
        results[symbol] = sorted(kept)
    return events, results


def _meeting(symbol: str, day: str, topics: set) -> dict:
    kinds = [_TOPICS[i][0] for i in sorted(topics)]
    plans = universe.in_words([_TOPICS[i][2] for i in sorted(topics) if i])
    if kinds[0] == "results":
        text = "Quarterly results are due" + (f", and the board will discuss {plans}." if plans else ".")
    else:
        text = f"The board will discuss {plans}."
    return {"symbol": symbol, "date": day, "kind": kinds[0], "text": text}


def _moment(text) -> str:
    """'26-Oct-2026 16:39:54' -> '2026-10-26 16:39:54', which sorts by time."""
    return f"{universe.nse_date(text) or ''} {str(text)[12:20]}"


def _days_apart(a: str, b: str) -> int:
    return abs((date.fromisoformat(a) - date.fromisoformat(b)).days)


def _read_actions(rows: list[dict]) -> list[dict]:
    """One entry per company, day and kind. Two dividends on one day are added up."""
    found: dict[tuple, list[str]] = {}
    for row in rows:
        symbol, day = paths.bare(row.get("symbol") or ""), universe.nse_date(row.get("exDate"))
        subject = " ".join((row.get("subject") or "").split())
        if symbol and day and subject and row.get("series") == "EQ":      # not government bonds
            subjects = found.setdefault((symbol, day, _action_kind(subject)), [])
            if subject not in subjects:
                subjects.append(subject)
    return [{"symbol": symbol, "date": day, "kind": kind, "text": _action_text(kind, subjects)}
            for (symbol, day, kind), subjects in found.items()]


def _action_kind(subject: str) -> str:
    s = subject.lower()
    if re.search(r"arrangement|ncrps|preference|debenture", s):     # "bonus" that is not free shares
        return "other"
    for word, kind in (("bonus", "bonus"), ("split", "split"), ("sub-division", "split"),
                       ("consolidation", "split"), ("rights", "rights"), ("dividend", "dividend")):
        if word in s:
            return kind
    return "other"


_NO_LOSS = "The price changes to match, so what you own is worth the same."


def _action_text(kind: str, subjects: list[str]) -> str:
    text = " / ".join(subjects)
    if kind == "dividend":
        amounts = re.findall(r"(?:r[se]\.? *([\d.]*\d))|([\d.]*\d) *per sh", text, re.I)
        total = round(sum(float(a or b) for a, b in amounts), 4)
        paid = f"Dividend of ₹{_rupees(total)} a share." if total else "Dividend."
        return f"{paid} You get it if you own the stock before this day."
    if kind == "bonus" and (m := re.search(r"(\d+) *: *(\d+)", text)):
        return f"Bonus shares: {m[1]} free for every {m[2]} you own. {_NO_LOSS}"
    if kind == "split" and (m := re.search(r"r[se]\.? *([\d.]*\d).*?r[se]\.? *([\d.]*\d)", text, re.I)):
        old, new = float(m[1]), float(m[2])
        if new and old > new:
            return f"Share split: each share becomes {old / new:g}. {_NO_LOSS}"
        if old and new > old:
            return f"Shares are merged: every {new / old:g} become 1. {_NO_LOSS}"
    if kind == "rights":
        m = re.search(r"(\d+) *: *(\d+)", text)
        offer = f"{m[1]} new shares for every {m[2]} they own" if m else "new shares"
        return f"Rights issue: owners can buy {offer} at a price the company has set."
    if re.search(r"buy ?-?back", text, re.I):
        return "Buyback: the company offers to buy some shares back from those who own them before this day."
    if re.search(r"demerger", text, re.I):
        return ("Part of the business becomes a separate company. The share price drops on this day, "
                "and owners get shares in the new company.")
    return f"Company event: {text}."


def _rupees(amount: float) -> str:
    return f"{amount:.2f}".removesuffix(".00") if round(amount, 2) == amount else f"{amount:g}"


# ── trading days ─────────────────────────────────────────────────────────────
def _holiday(d: date) -> str | None:
    """The name of the holiday, from NSE's newest list for that year or the built-in one."""
    years = _file.read().get("holidays") or {}
    return (years.get(str(d.year)) or _HOLIDAYS).get(d.isoformat())


def _normal_session(d: date) -> bool:
    return d.isoformat() in _BUDGET_SESSIONS or (d.weekday() < 5 and _holiday(d) is None)


def _diwali_session(d: date) -> bool:
    return "laxmi pujan" in (_holiday(d) or "").lower()


def is_trading_day(d: date) -> bool:
    """Does NSE publish prices for this day? True as well for the one-hour Diwali session
    and for the Budget sessions it held on a weekend."""
    if isinstance(d, datetime):
        d = d.date()
    return _normal_session(d) or _diwali_session(d)


def last_session(now: datetime | None = None) -> date:
    """The newest trading day whose price file should be out. Before 7 pm that is an
    earlier day, because NSE publishes in the evening."""
    now = _indian_time(now)
    d = now.date() if now.time() >= FILES_OUT else now.date() - timedelta(days=1)
    while not is_trading_day(d):
        d -= timedelta(days=1)
    return d


def market_status(now: datetime | None = None) -> dict:
    """``{"open": bool, "label": one plain sentence}``"""
    now = _indian_time(now)
    today = now.date()
    if _normal_session(today):
        if now.time() < OPENS:
            return {"open": False, "label": "The market opens today at 9:15 am."}
        if now.time() < CLOSES:
            return {"open": True, "label": "The market is open until 3:30 pm."}
        why = "The market is closed for today."
    elif _diwali_session(today):
        why = "The market is closed for Diwali, apart from one short special session."
    elif _holiday(today):
        why = f"The market is closed today: {_holiday(today)}."
    else:
        why = "The market is closed for the weekend."
    opens = today + timedelta(days=1)
    while not _normal_session(opens):
        opens += timedelta(days=1)
    when = "tomorrow" if (opens - today).days == 1 else f"on {opens:%A}, {opens.day} {opens:%B}"
    return {"open": False, "label": f"{why} It opens again {when} at 9:15 am."}


def _indian_time(now: datetime | None) -> datetime:
    if now is None:
        return paths.now_ist()
    return now.astimezone(paths.IST) if now.tzinfo else now.replace(tzinfo=paths.IST)


# ── dates for a company ──────────────────────────────────────────────────────
def upcoming(symbols=None, days: int = 45) -> list[dict]:
    """What is coming up, today included, soonest first. ``symbols=None`` means every
    stock on the list. One entry per company, day and kind."""
    first = paths.today_ist()
    last = (first + timedelta(days=days)).isoformat()
    first = first.isoformat()
    saved = _file.read()
    if symbols is None:
        wanted = {s for s, r in universe.all_stocks().items() if r["active"]}
    else:
        wanted = {universe.resolve(s) for s in symbols}
    out: dict[tuple, dict] = {}
    for event in (saved.get("actions") or []) + (saved.get("meetings") or []):
        if first <= event["date"] <= last:
            symbol = universe.resolve(event["symbol"])
            if symbol in wanted or (symbols is None and not wanted):
                out.setdefault((event["date"], symbol, event["kind"]), {**event, "symbol": symbol})
    return [out[key] for key in sorted(out)]


def last_results_date(symbol: str) -> str | None:
    """The newest day, before today, on which the company's board met about its results.
    Today never counts, because the numbers come out in the evening."""
    results = _file.read().get("results") or {}
    today = paths.today_ist().isoformat()
    names = [universe.resolve(symbol), *universe.former_names(symbol)]
    past = [day for name in names for day in results.get(name) or [] if day < today]
    return max(past, default=None)
