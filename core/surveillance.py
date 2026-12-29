"""
NSE's own warnings about a stock: insolvency, strict watch lists, restricted groups.

They come from three places, because none of them is complete:

    the daily file     every mark for every stock. The only full list of insolvent
                       companies, but a day behind on the two watch lists.
    the ASM page       watch list for unusual price moves, up to date
    the GSM page       strictest watch list, up to date, and only half of the insolvent ones

A mark is only dropped after NSE was reached and no longer shows it. A failed download
never makes a stock look safe.
"""

from __future__ import annotations

import re
import threading
from datetime import timedelta

from core import net, nse_calendar, paths, universe

CODES = ("IBC", "GSM", "ASM_LONG", "ASM_SHORT")
NEVER_EMPTY = ("IBC", "GSM", "ASM_LONG")       # an empty one is a broken answer, not good news
FILES_BACK = 4                 # how many sessions to go back for the newest daily file

_FILE = "https://nsearchives.nseindia.com/content/cm/REG1_IND{:%d%m%y}.csv"
_API = "https://www.nseindia.com/api/"
_COLUMNS = {"IBC": "insolvency", "GSM": "gsm", "ASM_LONG": "long_term_add", "ASM_SHORT": "short_term_add"}
_STEPS = {"I": 1, "II": 2, "III": 3, "IV": 4}

_WATCHED = "NSE is watching this stock closely because of unusual price moves"
_MEANING = {       # code: (level, plain sentence), the most serious first
    "IBC": ("block", "This company is, or was until recently, in insolvency: a court process for companies "
                     "that cannot pay their debts. Shareholders can lose everything."),
    "GSM": ("block", "NSE has put this stock on its strictest watch list, because the price does not fit "
                     "the company's weak finances."),
    "BZ": ("block", "NSE has moved this stock to a restricted group, because the company broke the "
                    "stock exchange's rules."),
    "ASM_LONG": ("block", _WATCHED + " (long-term watch list, step {step} of 4)."),
    "ASM_SHORT": ("block", _WATCHED + " (short-term watch list, step {step} of 2)."),
    "BE": ("info", "Delivery only: you can't buy and sell it on the same day."),
}

_file = universe.SavedFile(lambda: paths.market("surveillance.json"))
_asking = threading.Lock()


# ── asking NSE ───────────────────────────────────────────────────────────────
def refresh(force: bool = False) -> dict:
    """Load the watch lists. Asks NSE at most every 12 hours unless forced."""
    with _asking:
        saved = _file.read()
        if not universe.due(saved, force):
            return _summary(saved)
        found, problem = universe.load_all({
            "file": ("the list of insolvent companies", _daily_file),
            "asm": ("the watch list for unusual price moves", _asm_page),
            "gsm": ("the strictest watch list", _gsm_page)})
        old = saved.get("marks") or {}
        marks = {code: _marks(code, old.get(code), found) for code in CODES}
        # Until every list was loaded once, nobody may think the stocks were checked.
        checked = bool(found) and all(marks[code] is not None for code in CODES)
        fresh = {
            "marks": marks,
            "file_date": found["file"]["date"] if "file" in found else saved.get("file_date"),
            "checked_at": paths.stamp() if checked else saved.get("checked_at"),
            "ask_after": universe.ask_after(universe.ASK_EVERY_HOURS if checked else universe.RETRY_HOURS),
            "stale": bool(problem),
            "note": problem,
        }
        if found or saved:
            _file.write(fresh)
        return _summary(fresh)


def _summary(saved: dict) -> dict:
    marks = saved.get("marks") or {}
    return {
        "checked_at": saved.get("checked_at"),
        "counts": {code: len(marks.get(code) or {}) for code in CODES},
        "file_date": saved.get("file_date"),
        "stale": bool(saved.get("stale")),
        "note": saved.get("note"),
    }


def _daily_file() -> dict:
    """Marks from the newest daily file, which comes out around 8 pm on trading days."""
    day = nse_calendar.last_session()
    for _ in range(FILES_BACK):
        try:
            return {**_read_file(universe.download(_FILE.format(day))), "date": day.isoformat()}
        except net.Unavailable as e:
            if e.status != 404:
                raise
        day -= timedelta(days=1)
        while not nse_calendar.is_trading_day(day):
            day -= timedelta(days=1)
    raise ValueError("NSE's daily file of marks is not there")


def _asm_page() -> dict:
    answer = net.nse_json(_API + "reportASM?json=true", referer="https://www.nseindia.com/reports/asm")
    long, short = answer["longterm"]["data"], answer["shortterm"]["data"]
    return _whole({"ASM_LONG": _steps(long), "ASM_SHORT": _steps(short),
                   "IBC": _insolvent([*long, *short])}, "ASM_LONG")


def _gsm_page() -> dict:
    rows = net.nse_json(_API + "reportGSM?json=true", referer="https://www.nseindia.com/reports/gsm")
    return _whole({"GSM": _steps(rows), "IBC": _insolvent(rows)}, "GSM")


def _whole(found: dict, *codes: str) -> dict:
    if not all(found[code] for code in codes):
        raise ValueError("NSE sent an empty list")
    return found


# ── reading what NSE sent: {code: {symbol: step}} ────────────────────────────
def _read_file(text: str) -> dict:
    """In this file 100 means "no mark" and any other number is the step."""
    rows = universe.table(text)
    names = {code: next((c for c in rows[0] if c.lower().startswith(start)), None)
             for code, start in _COLUMNS.items()} if rows else {}
    if len(rows) < universe.MIN_STOCKS or not all(names.values()):
        raise ValueError("NSE's daily file of marks looks different than expected")
    out: dict[str, dict[str, int]] = {code: {} for code in CODES}
    for row in rows:
        for code, column in names.items():
            if row[column].isdigit() and row[column] != "100":
                out[code][paths.bare(row["Symbol"])] = int(row[column])
    return _whole(out, *NEVER_EMPTY)


def _steps(rows: list) -> dict[str, int]:
    """The step sits in the sentence: '... Surveillance Measure (LTASM) - Stage IV'.
    NSE lists some stocks twice, so the highest step counts."""
    out: dict[str, int] = {}
    for row in rows:
        symbol = paths.bare(row["symbol"])
        step = re.search(r"stage\s+([IV]+)\b", row.get("survDesc") or "", re.I)
        out[symbol] = max(out.get(symbol, 0), _STEPS.get(step[1].upper(), 0) if step else 0)
    return out


def _insolvent(rows: list) -> dict[str, int]:
    return {paths.bare(r["symbol"]): 0 for r in rows
            if re.search(r"\bIBC\b|insolvency", f"{r.get('survCode')} {r.get('survDesc')}", re.I)}


def _marks(code: str, old: dict | None, found: dict) -> dict | None:
    """``{symbol: {"step", "since"}}`` for one list, or None while it was never loaded.

    ``since`` is the day StockBot first saw the mark. It is None for marks that were
    already there at the first look, because NSE does not say when they began.
    """
    file = found.get("file", {}).get(code)
    pages = [found[page][code] for page in ("asm", "gsm") if code in found.get(page, {})]
    if code == "IBC":
        # Only the daily file has them all. Without it the saved ones stay.
        if file is None and old is None:
            return None
        full = file if file is not None else {s: m["step"] for s, m in old.items()}
        now = {s: step for part in (*pages, full) for s, step in part.items()}
    elif pages or file is not None:
        now = pages[0] if pages else file
    else:
        return old
    today = paths.today_ist().isoformat()
    began = {s: m["since"] for s, m in (old or {}).items()}
    return {s: {"step": step, "since": began.get(s, today) if old is not None else None}
            for s, step in now.items()}


# ── questions about one stock ────────────────────────────────────────────────
def checked_at() -> str | None:
    """When the watch lists were last checked. None while they were never loaded in full,
    and then no stock may be called free of warnings."""
    return _file.read().get("checked_at")


def flags(symbol: str) -> list[dict]:
    """NSE's warnings about a stock, the most serious first."""
    symbol = universe.resolve(symbol)
    names = [symbol, *universe.former_names(symbol)]
    marks = _file.read().get("marks") or {}
    series = (universe.get(symbol) or {}).get("series")
    out = []
    for code, (level, text) in _MEANING.items():
        mark = next((marks[code][n] for n in names if n in (marks.get(code) or {})), None)
        if mark or code == series:
            step = max(1, mark["step"]) if mark else None
            out.append({"code": code, "level": level, "text": text.format(step=step),
                        "since": mark["since"] if mark else None})
    return out
