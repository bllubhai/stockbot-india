"""
Every stock on NSE's list, and what happened to it since StockBot last looked.

This module exists so that new listings show up by themselves. NSE publishes its list
early every trading morning. StockBot compares it with the list it saved before, and
that is how it can tell four things apart that look alike:

    a new listing      a company that was not on NSE before
    a renamed stock    the same company under a new symbol, so it keeps its history
    a stock that left  kept here for good, marked ``active: False``
    one that came back active again, and not called new

If NSE cannot be reached the saved list is used, however old it is, and says so.
"""

from __future__ import annotations

import copy
import csv
import io
import os
import re
import threading
from datetime import date, timedelta

from core import net, paths

ASK_EVERY_HOURS = 12
RETRY_HOURS = 1 / 6            # after a failed try, so no page has to wait for NSE twice in a row
MIN_STOCKS = 1000              # NSE lists about 2,700. A shorter answer is a broken download.
SCANNED = ("EQ", "BE")         # BE is delivery only. BZ is for companies that broke NSE's rules.
WAITS = (2, 5)                 # seconds before trying a download again

# NSE cannot be reached, or sends something we do not understand. Both mean: keep what we have.
TROUBLE = (net.Unavailable, AttributeError, KeyError, TypeError, ValueError)

_LISTS = "https://nsearchives.nseindia.com/content/"
_MONTHS = {m: i for i, m in enumerate(
    "JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split(), start=1)}


# ── shared by the three modules that keep NSE's lists ────────────────────────
class SavedFile:
    """A JSON file that is read again only when it changes on disk.

    ``where`` is a function, so the data folder can move. What ``read`` returns is
    shared by everybody: copy it before changing it.
    """

    def __init__(self, where):
        self._where = where
        self._lock = threading.Lock()
        self._version = None
        self._value: dict = {}

    def read(self) -> dict:
        path = self._where()
        try:
            s = os.stat(path)
        except OSError:
            return {}
        version = (path, s.st_ino, s.st_mtime_ns, s.st_size)
        with self._lock:
            if version != self._version:
                value = paths.read_json(path)
                self._value = value if isinstance(value, dict) else {}
                self._version = version
            return self._value

    def write(self, value: dict) -> None:
        paths.write_json(self._where(), value)


def due(saved: dict, force: bool) -> bool:
    """Is it time to ask NSE again? ``ask_after`` was set when we last asked."""
    if force or not saved.get("checked_at"):
        return True
    age = paths.age_hours(saved.get("ask_after"))
    # More than the longest wait away means the computer's clock was wrong then.
    return age is None or age >= 0 or age < -ASK_EVERY_HOURS


def ask_after(hours: float) -> str:
    return (paths.now_ist() + timedelta(hours=hours)).isoformat(timespec="seconds")


def nse_date(text) -> str | None:
    """'24-DEC-2026' -> '2026-12-24'. None when it is not a date."""
    try:
        day, month, year = str(text).strip()[:11].split("-")
        return date(int(year), _MONTHS[month[:3].upper()], int(day)).isoformat()
    except (KeyError, ValueError):
        return None


def day_text(iso: str) -> str:
    """'2026-12-24' or a full time stamp -> '24 December 2026'."""
    d = date.fromisoformat(iso[:10])
    return f"{d.day} {d:%B %Y}"


def download(url: str) -> str:
    """A text file from NSE. Raises ``net.Unavailable`` for anything but the file."""
    r = net.get(url, waits=WAITS)
    if r.status_code != 200:
        raise net.Unavailable(f"NSE answered {r.status_code}", r.status_code)
    try:
        return r.content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return r.content.decode("latin-1")


def table(text: str) -> list[dict]:
    """CSV rows. NSE puts blanks in front of its column names and values."""
    rows = csv.DictReader(io.StringIO(text))
    return [{k.strip(): (v or "").strip() for k, v in row.items() if k} for row in rows]


def in_words(items: list[str]) -> str:
    """['a', 'b', 'c'] -> 'a, b and c'"""
    return " and ".join([", ".join(items[:-1]), items[-1]] if len(items) > 1 else items)


def load_all(parts: dict[str, tuple]) -> tuple[dict, str | None]:
    """Load several lists from NSE: ``{key: (what to call it, function)}``.

    Returns the lists that arrived, and one plain sentence about those that did not. When
    the internet is down the rest is not tried: finding that out takes half a minute each time.
    """
    got, failed, offline = {}, [], False
    for key, (name, load) in parts.items():
        if not offline:
            try:
                got[key] = load()
                continue
            except TROUBLE as e:
                offline = type(e) is net.Unavailable and e.status is None
        failed.append(name)
    return got, f"Could not load {in_words(failed)} from NSE this time." if failed else None


# ── asking NSE ───────────────────────────────────────────────────────────────
_file = SavedFile(lambda: paths.data("universe.json"))
_asking = threading.Lock()


def refresh(force: bool = False) -> dict:
    """Bring the list up to date. Asks NSE at most every 12 hours unless forced.

    ``added``, ``removed``, ``renamed`` and ``returned`` are what the newest good answer
    changed. They stay the same until NSE is asked again, so a second caller sees them too.
    """
    with _asking:
        saved = _file.read()
        if not due(saved, force):
            return _summary(saved)
        try:
            listed = _fetch_listed(saved.get("stocks") or {})
        except TROUBLE:
            if not saved.get("checked_at"):
                return _summary({"stale": True, "note": "NSE's stock list could not be loaded. "
                                 "Check your internet connection and try again."})
            saved = {**saved, "stale": True, "ask_after": ask_after(RETRY_HOURS),
                     "note": "NSE's stock list could not be loaded, so this is the one from "
                             f"{day_text(saved['checked_at'])}. Newer listings may be missing."}
            _file.write(saved)
            return _summary(saved)

        extra, problem = load_all({"renames": ("the list of renamed stocks", _fetch_renames),
                                   "top500": ("the Nifty 500 list", _fetch_nifty500)})
        fresh = _merge(saved, listed, extra.get("renames"), extra.get("top500"),
                       {} if saved.get("stocks") else _old_sightings())
        have_all = fresh["renames"] and any(r["nifty500"] for r in fresh["stocks"].values())
        fresh.update(checked_at=paths.stamp(), stale=False, note=problem,
                     ask_after=ask_after(ASK_EVERY_HOURS if have_all else RETRY_HOURS))
        _file.write(fresh)
        return _summary(fresh)


def _summary(saved: dict) -> dict:
    changes = saved.get("changes") or {}
    return {
        "count": sum(r["active"] for r in (saved.get("stocks") or {}).values()),
        **{k: copy.deepcopy(changes.get(k) or []) for k in ("added", "removed", "renamed", "returned")},
        "checked_at": saved.get("checked_at"),
        "stale": bool(saved.get("stale")),
        "note": saved.get("note"),
    }


def _fetch_listed(before: dict) -> dict[str, dict]:
    listed = {}
    for row in table(download(_LISTS + "equities/EQUITY_L.csv")):
        symbol = paths.bare(row.get("SYMBOL", ""))
        if symbol and row.get("SERIES"):
            listed[symbol] = {
                "symbol": symbol,
                "name": row.get("NAME OF COMPANY") or symbol,
                "series": row["SERIES"].upper(),
                "isin": row.get("ISIN NUMBER") or None,
                "listed_on": nse_date(row.get("DATE OF LISTING")),
            }
    # Half a file would mark hundreds of healthy stocks as gone.
    active = sum(r["active"] for r in before.values())
    if len(listed) < max(MIN_STOCKS, 0.8 * active):
        raise ValueError(f"NSE's list has only {len(listed)} stocks")
    return listed


def _fetch_renames() -> list[list[str]]:
    """``[old, new, date]``, oldest first. NSE also lists "renames" to the same symbol."""
    out = []
    for row in csv.reader(io.StringIO(download(_LISTS + "equities/symbolchange.csv"))):
        if len(row) >= 4 and (day := nse_date(row[-1])):
            old, new = paths.bare(row[-3]), paths.bare(row[-2])
            if old and new and old != new:
                out.append([old, new, day])
    if not out:
        raise ValueError("NSE's list of renamed stocks is empty")
    return sorted(out, key=lambda r: r[2])


def _fetch_nifty500() -> dict[str, str]:
    """Industry by symbol and by ISIN, because the two files can disagree for a day."""
    out = {}
    for row in table(download(_LISTS + "indices/ind_nifty500list.csv")):
        for key in (row.get("Symbol"), row.get("ISIN Code")):
            if key:
                out[key] = row.get("Industry") or None
    if not out:
        raise ValueError("NSE's Nifty 500 list is empty")
    return out


def _old_sightings() -> dict[str, str]:
    """The day each stock first turned up in the scans of the first StockBot.

    NSE dates some stocks weeks or months after they began to trade. Mafatlal Industries was
    in the scan of 1 May 2026, yet NSE says it was listed on 30 November. To the owner that
    is not a new stock.
    """
    from core import history
    return history.old_scans().groupby("symbol")["scan_date"].min().to_dict()


# ── comparing the new list with the saved one ────────────────────────────────
def _merge(saved: dict, listed: dict, renames: list | None, top500: dict | None, sighted: dict) -> dict:
    today = paths.today_ist().isoformat()
    old = saved.get("stocks") or {}
    by_isin = {r["isin"]: s for s, r in old.items() if r.get("isin")}
    isins_now = {r["isin"] for r in listed.values()}
    known = _all_renames(saved.get("renames") or [], renames)
    changes = {"added": [], "removed": [], "renamed": [], "returned": []}
    stocks, carried_on = {}, set()

    for symbol, row in listed.items():
        same = []                                        # what we called this company until now
        if row["isin"] in by_isin:
            same.append(by_isin[row["isin"]])
        elif symbol in old and _same_company(old[symbol], row, isins_now):
            same.append(symbol)                          # a split gives a share a new ISIN
        for name in _earlier(symbol, known):             # symbol and ISIN changed together
            if name in old and name not in listed and name not in same:
                same.append(name)

        if same:
            first = min((old[s] for s in same), key=lambda r: r["first_seen"])
            record = {**old[same[0]], "first_seen": first["first_seen"], "joined_on": first["joined_on"]}
            dates = [old[s]["listed_on"] for s in same]
            carried_on.update(same)
            for name in same:
                if name != symbol:
                    changes["renamed"].append([name, symbol])
                    if _latest(name, known) != symbol:   # NSE's rename list does not have it yet
                        known.append([name, symbol, today])
            if not any(old[s]["active"] for s in same):
                changes["returned"].append(symbol)
        else:
            # On the very first look every stock is new to us, but none of them is news.
            dates = [sighted[s] for s in [symbol, *_earlier(symbol, known)] if s in sighted]
            record = {"first_seen": min(dates, default=today), "joined_on": today if old else None,
                      "nifty500": False, "industry": None}
            if old:
                changes["added"].append(symbol)

        # NSE sometimes moves a listing date forward. The earliest one we know of stays.
        listed_on = min((d for d in [*dates, row["listed_on"]] if d), default=None)
        record.update(row, listed_on=listed_on, last_seen=today, active=True)
        if top500 is not None:
            hit = symbol if symbol in top500 else row["isin"]
            record["nifty500"] = hit in top500
            record["industry"] = top500.get(hit) or record["industry"]
        stocks[symbol] = record

    for symbol, record in old.items():
        if symbol not in stocks and symbol not in carried_on:
            stocks[symbol] = {**record, "active": False, "nifty500": False}
            if record["active"]:
                changes["removed"].append(symbol)

    return {"changes": {k: sorted(v) for k, v in changes.items()}, "renames": known, "stocks": stocks}


def _all_renames(saved: list, official: list | None) -> list:
    """NSE's list, plus the renames we noticed ourselves because the ISIN stayed the same."""
    if official is None:
        return [list(r) for r in saved]
    pairs = {(old, new) for old, new, _ in official}
    return sorted(official + [list(r) for r in saved if (r[0], r[1]) not in pairs], key=lambda r: r[2])


def _same_company(before: dict, row: dict, isins_now: set) -> bool:
    """Is the stock we knew under this symbol still the same company, with a new ISIN?

    Not if its old ISIN lives on under another symbol, and not if NSE says this one was
    listed after we last saw the old one: then a new company has taken over the symbol.
    """
    if before["isin"] and before["isin"] in isins_now:
        return before["isin"] == row["isin"]
    return not row["listed_on"] or row["listed_on"] <= before["last_seen"]


def _latest(symbol: str, renames: list) -> str:
    """Follow renames forward in time. Dates matter: a freed symbol can be given to
    another company, whose own renames must not be mixed in."""
    since, seen = None, {symbol}
    while True:
        steps = [(day, new) for old, new, day in renames
                 if old == symbol and new not in seen and (since is None or day >= since)]
        if not steps:
            return symbol
        since, symbol = max(steps) if since is None else min(steps)
        seen.add(symbol)


def _earlier(symbol: str, renames: list) -> list[str]:
    """Follow renames back in time: the symbols a stock had before, newest first."""
    names, current, until = [], symbol, "9999"
    while True:
        # Until the day a symbol was given up it belonged to another company.
        freed = max((day for old, _, day in renames if old == current and day < until), default="")
        steps = [(day, old) for old, new, day in renames
                 if new == current and freed < day <= until and old != symbol and old not in names]
        if not steps:
            return names
        until, current = max(steps)
        names.append(current)


# ── questions about the saved list ───────────────────────────────────────────
def _stocks() -> dict[str, dict]:
    return _file.read().get("stocks") or {}


def _renames() -> list:
    return _file.read().get("renames") or []


def all_stocks() -> dict[str, dict]:
    """Every stock we know, by symbol, including those that left (``active: False``).

    ``listed_on`` is NSE's listing date, or the day we first saw the stock if that was earlier.
    ``joined_on`` is the day it appeared on NSE's list while StockBot was watching, and None
    for stocks that were already there at the first look.
    """
    return {symbol: dict(record) for symbol, record in _stocks().items()}


def get(symbol: str) -> dict | None:
    stocks = _stocks()
    record = stocks.get(resolve(symbol)) or stocks.get(paths.bare(symbol))
    return dict(record) if record else None


def resolve(symbol: str) -> str:
    """The symbol a stock has today: 'HEG' -> 'HEGAM'. Unknown ones come back unchanged."""
    symbol = paths.bare(symbol)
    if _stocks().get(symbol, {}).get("active"):
        return symbol
    return _latest(symbol, _renames())


def former_names(symbol: str) -> list[str]:
    """Earlier symbols of a stock, newest first. A symbol that belongs to another
    company today is left out, so two companies' prices are never joined."""
    stocks = _stocks()
    return [name for name in _earlier(resolve(symbol), _renames())
            if not stocks.get(name, {}).get("active")]


def scan_list() -> list[str]:
    return sorted(s for s, r in _stocks().items() if r["active"] and r["series"] in SCANNED)


def recent_listings(days: int = 180) -> list[dict]:
    """Stocks that listed on NSE in the last ``days`` days, newest first."""
    since = (paths.today_ist() - timedelta(days=days)).isoformat()
    return _newest_first(r for r in _stocks().values() if (r["listed_on"] or "") >= since)


def added_since(iso_date: str) -> list[dict]:
    """Stocks listed on or after a day, or that joined NSE's list since then, newest first."""
    try:
        since = date.fromisoformat(str(iso_date)[:10]).isoformat()
    except ValueError:
        return []
    return _newest_first(r for r in _stocks().values()
                         if max(r["listed_on"] or "", r["joined_on"] or "") >= since)


def _newest_first(records) -> list[dict]:
    today = paths.today_ist()
    out = []
    for r in records:
        if r["active"]:
            listed = date.fromisoformat(r["listed_on"]) if r["listed_on"] else None
            out.append({**r, "days_listed": max(0, (today - listed).days) if listed else None})
    out.sort(key=lambda r: r["symbol"])
    out.sort(key=lambda r: r["listed_on"] or "", reverse=True)
    return out


# ── search ───────────────────────────────────────────────────────────────────
def search(text: str, limit: int = 12) -> list[dict]:
    """Stocks by symbol, name or former symbol, best match first.

    The text is compared letter by letter, never used as a pattern, so nothing a person
    types can break it. Old symbols work too: 'zomato' finds ETERNAL.
    """
    words = _words(paths.bare(text or ""))
    typed = words.replace(" ", "")
    if not typed:
        return []
    stocks = _stocks()
    was_called: dict[str, int] = {}
    for old, _, _ in _renames():
        old_typed = _words(old).replace(" ", "")
        if old_typed.startswith(typed):
            now = resolve(old)
            was_called[now] = min(was_called.get(now, 9), 1 if old_typed == typed else 7)

    found = []
    for symbol, r in stocks.items():
        rank = min(_match(symbol, r["name"], words, typed), was_called.get(symbol, 9))
        if rank < 9:
            found.append(((rank, not r["active"], not r["nifty500"], len(r["name"]), symbol), r))
    found.sort(key=lambda pair: pair[0])
    return [dict(r) for _, r in found[:limit]]


def _words(text: str) -> str:
    """"Dr. Reddy's" -> 'dr reddy s': small letters and digits, one blank between words."""
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def _match(symbol: str, name: str, words: str, typed: str) -> int:
    """How well a stock fits what was typed: 0 is best, 9 is not at all."""
    symbol, name = _words(symbol).replace(" ", ""), _words(name)
    if symbol == typed:
        return 0
    if symbol.startswith(typed):
        return 2
    if name.startswith(words):
        return 3
    if all(any(part.startswith(word) for part in name.split()) for word in words.split()):
        return 4
    if typed in symbol:
        return 5
    if words in name:
        return 6
    return 9
