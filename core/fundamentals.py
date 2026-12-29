"""
Facts about companies: gets them, keeps them, and hands them out cleaned.

    refresh()          profit, sales, debt ... from Yahoo, one request per company
    refresh_years()    the last four yearly accounts, also one request, every two months
    refresh_pledges()  how much the promoters own and have pledged, from their NSE filing
    fill_gaps()        for the few that could be a BUY: one-time gains in their profit (Yahoo),
                       and what is still missing (Screener.in)

Every answer is saved the moment it arrives, so stopping halfway loses nothing. Being
refused is never saved as "no facts": the old facts stay and the company is reported as
``failed``. The answers are saved raw. ``core/clean_facts.py`` turns them into figures
each time they are read, so they always go with NSE's newest price and share count.
"""

from __future__ import annotations

import csv
import io
import math
import threading
import time
import zipfile
import zlib
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone

from core import bank_quality, clean_facts, company_db, net, paths, screener, yahoo

_WORKERS = 4                               # Yahoo's speed limit is shared, more would only wait
_GIVE_UP_AFTER = 8                         # failures in a row mean the internet is gone, not the company
_PATIENCE = (5,)                           # waits when a person is watching one stock
_UNKNOWN_FOR = 3                           # days before asking again about a company Yahoo does not know
_KEEP_OLD_FOR = 45                         # days that good facts outlive an empty answer
_RATIO_FOR = 300                           # days a balance sheet ratio is kept after Yahoo drops it

_QUARTER_ENDS = ("03-31", "06-30", "09-30", "12-31")
_SHARES_URL = "https://nsearchives.nseindia.com/archives/equities/bhavcopy/pr/PR{:%d%m%y}.zip"
_OWNERS_URL = "https://www.nseindia.com/api/corporate-share-holdings-master"
_RATES_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{}INR=X"
_GAINS_URL = "https://query2.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/{}"
_GAINS, _TAX_ON_THEM = "trailingTotalUnusualItems", "trailingTaxEffectOfUnusualItems"


# ── reading ──────────────────────────────────────────────────────────────────
def get(symbol: str) -> dict | None:
    """Everything known about one company, or None when it was never asked for."""
    return get_many([symbol]).get(paths.bare(symbol))


def get_many(symbols) -> dict[str, dict]:
    """``{symbol: {"symbol", "fetched_at", "fields", "missing", "completeness", "notes",
    "figures_to"}}`` for those that were asked for before. Uses no internet.

    ``fields`` always has every key of ``clean_facts.KEYS``. ``missing`` names the ones a
    judgement needs and nobody had. ``figures_to`` is the last day of the newest accounts:
    facts fetched today can still describe the company of three months ago.
    """
    names = _names(symbols)
    facts = company_db.load("yahoo", names)
    yearly, pages = company_db.load("yearly", names), company_db.load("screener", names)
    listed, owners = company_db.load("nse", names), company_db.load("owners", names)
    banks, gains = company_db.load("bank", names), company_db.load("gains", names)
    rates, actions = _rates(), _actions()
    today = paths.today_ist()
    nothing = {"body": {}}
    out = {}
    for symbol in names:
        if symbol not in facts:
            continue
        fetched_at = facts[symbol]["at"]
        out[symbol] = {"symbol": symbol, "fetched_at": fetched_at} | clean_facts.figures(
            facts[symbol]["body"], fetched_at, today,
            years=_year_rows(yearly.get(symbol), pages.get(symbol), rates),
            listed=listed.get(symbol, nothing)["body"], filing=owners.get(symbol, nothing)["body"],
            actions=actions.get(symbol, ()), rates=rates, page=pages.get(symbol, nothing)["body"],
            filed=bank_quality.newest(banks.get(symbol, nothing)["body"]), gains=gains.get(symbol, nothing)["body"])
    return out


def years(symbol: str) -> list[dict]:
    """Yearly accounts in rupees, oldest first: ``{"year": 2026, "revenue", "profit",
    "op_cash", "fcf", "debt", "equity"}``. [] when they were not read or do not exist."""
    rows = _year_rows(company_db.one("yearly", symbol), company_db.one("screener", symbol), _rates())
    return [{k: r[k] for k in ("year", "revenue", "profit", "op_cash", "fcf", "debt", "equity")} for r in rows]


def _year_rows(yearly: dict | None, page: dict | None, rates: dict) -> list[dict]:
    """Yahoo's yearly accounts, or Screener's when Yahoo has none."""
    rows = clean_facts.year_rows(yearly["body"], rates) if yearly else []
    return rows or (page["body"].get("years") or [] if page else [])


def pledge(symbol: str) -> dict | None:
    """What the promoters own and have pledged, from the company's newest filing with NSE.

    ``pledged_pct`` is the part of *their* shares that is pledged or locked up in another way,
    mostly as security for loans, ``promoter_change`` the points their stake moved in the last
    quarter. None = not checked, or only filed long ago: NSE's newest one of Sicagen is from 2021.
    """
    saved = company_db.one("owners", symbol)
    if not saved or not saved["body"] or (paths.today_ist() - date.fromisoformat(saved["body"]["as_of"])).days > clean_facts.LATE:
        return None
    return {k: saved["body"].get(k) for k in ("pledged_pct", "promoter_pct", "promoter_change", "as_of")} \
        | {"checked_at": saved["at"]}


# ── refreshing ───────────────────────────────────────────────────────────────
def refresh(symbols, max_age_days=7, progress=None, stop=None) -> dict:
    """Get the facts that are due, in the order given, so put the important ones first.

    Facts are due after 60 to 100% of ``max_age_days``, a different moment for each
    company, so that they do not all expire on one day, and right after new results came
    out. ``max_age_days=0`` asks for all of them. Returns ``{"fetched", "fresh",
    "unknown", "failed", "blocked", "stopped"}``. ``failed`` lists every company that was
    due and was not read, whatever the reason. Its old facts are untouched.
    """
    names = _names(symbols)
    _refresh_share_counts(stop)
    saved = company_db.load("yahoo", names)
    due = [s for s in names if _facts_due(s, saved.get(s), max_age_days)]

    def ask(symbol: str, halt, pauses) -> dict:
        raw = _first_known(symbol, lambda name: yahoo.summary(name, stop=halt, pauses=pauses))
        return {k: raw[k] for k in clean_facts.YAHOO_KEYS if k in raw}

    out = _collect("yahoo", names, due, ask, lambda s, raw: _worth_keeping(raw, saved.get(s)),
                   progress, stop, "Reading company facts")
    _refresh_rates(stop)
    return out


def refresh_years(symbols, max_age_days=60, progress=None, stop=None) -> dict:
    """Get the last four yearly accounts. Same rules and same answer as ``refresh()``.

    Worth calling for every company: free cash flow is only known from here, and so is the
    current ratio for the half of the year in which Yahoo leaves it out.
    """
    names = _names(symbols)
    saved = company_db.load("yearly", names)

    def ask(symbol: str, halt, pauses) -> dict:
        return _first_known(symbol, lambda name: yahoo.yearly(name, clean_facts.YEARLY_KINDS, stop=halt, pauses=pauses))

    return _collect("yearly", names, [s for s in names if _years_due(s, saved.get(s), max_age_days)], ask,
                    lambda s, raw: raw or not saved.get(s, {}).get("body"), progress, stop, "Reading yearly accounts")


def fill_gaps(symbols, progress=None, stop=None) -> dict:
    """What is only worth asking about a few companies. From Yahoo, how much of the profit was
    a one-time gain. From Screener.in, what a judgement still misses, or newer figures when
    Yahoo's are old. Same answer as ``refresh()``, about Screener. ``blocked`` counts for both."""
    names = _names(symbols)

    def half(before: int):                  # two jobs, one bar
        return progress and (lambda done, total, text: progress(before + done, 2 * total, text))

    first, second = half(0), half(len(names))
    blocked = _refresh_gains(names, first, stop)["blocked"]
    pages = company_db.load("screener", names)
    due = [s for s, r in get_many(names).items() if (r["missing"] or _is_late(r)) and
           (_age(pages.get(s)) > 30 or _new_results(s, pages[s]["at"]))]
    out = _report(names, due)
    for done, symbol in enumerate(due):
        if second:
            second(len(names) - len(due) + done, len(names), f"Looking for missing facts: {symbol}")
        _one_by_one(out, symbol, "screener", screener.page, stop)
    out = _finish(out, "screener", names, second, "Looking for missing facts")
    return out | {"blocked": out["blocked"] or blocked}


def _refresh_gains(names: list[str], progress, stop) -> dict:
    """One-time gains of the last twelve months: one request per company and quarter. Yahoo has
    them a few days after the results, or never, so an old answer is asked for again."""
    saved, facts = company_db.load("gains", names), get_many(names)

    def is_due(symbol: str) -> bool:
        upto = facts.get(symbol, {}).get("figures_to")
        known = (saved.get(symbol) or {"body": {}})["body"]
        return bool(upto) and upto not in known and _age(saved.get(symbol)) >= _UNKNOWN_FOR

    return _collect("gains", names, [s for s in names if is_due(s)], _ask_gains, lambda *_: True,
                    progress, stop, "Looking for one-time gains")


def refresh_pledges(symbols, max_age_days=10, progress=None, stop=None) -> dict:
    """Read who owns these companies from the shareholding filing each sends NSE every
    quarter. Two requests per company, so meant for a few. Same answer as ``refresh()``.

    Not Screener: its page mentions a pledge only when it is large, so silence there does
    not mean that nothing is pledged.
    """
    names = _names(symbols)
    saved = company_db.load("owners", names)
    due = [s for s in names if _age(saved.get(s)) >= max_age_days]
    out = _report(names, due)
    for done, symbol in enumerate(due):
        if progress:
            progress(len(names) - len(due) + done, len(names), f"Checking pledged shares: {symbol}")
        _one_by_one(out, symbol, "owners", lambda s: _owners(s, (saved.get(s) or {}).get("body") or {}), stop)
    return _finish(out, "owners", names, progress, "Checking pledged shares")


# ── what is due ──────────────────────────────────────────────────────────────
def _age(saved: dict | None) -> float:
    """Days since an answer was saved. Endless when there is none."""
    hours = paths.age_hours(saved["at"]) if saved else None
    return math.inf if hours is None else hours / 24


def _facts_due(symbol: str, saved: dict | None, max_age_days: float) -> bool:
    age = _age(saved)
    if saved and not saved["body"]:
        return age >= min(max_age_days, _UNKNOWN_FOR)
    return age >= max_age_days * _spread(symbol) or _new_results(symbol, saved["at"])


def _years_due(symbol: str, saved: dict | None, max_age_days: float) -> bool:
    age = _age(saved)
    if age >= max_age_days * _spread(symbol):
        return True
    newest = max(saved["body"].get("currency") or {}, default=None)
    late = newest is not None and (paths.today_ist() - date.fromisoformat(newest)).days > 440
    return late and age >= 7               # next year's accounts should be out by now


def _is_late(record: dict) -> bool:
    """True when newer accounts than these should be out."""
    upto = record["figures_to"]
    return upto is not None and (paths.today_ist() - date.fromisoformat(upto)).days > clean_facts.LATE


def _spread(symbol: str) -> float:
    """Between 0.6 and 1, always the same for one company."""
    return 0.6 + 0.4 * (zlib.crc32(symbol.encode()) % 1000) / 1000


def _new_results(symbol: str, asked_at: str) -> bool:
    """True when the company reported after, or just before, it was asked about. Yahoo
    needs a day or two, so facts read on the day of the results or the next one are read again."""
    try:
        from core import nse_calendar
    except ImportError:
        return False
    met = nse_calendar.last_results_date(symbol)
    if not met:
        return False
    asked = datetime.fromisoformat(asked_at).date()
    return asked <= date.fromisoformat(met) + timedelta(days=1) and paths.today_ist() > asked


def _worth_keeping(raw: dict, old: dict | None) -> bool:
    """False for an answer that lost what the last one had. A company does not lose its
    accounts overnight, so that is a hiccup at Yahoo and the better answer is kept.

    Also carries over the current ratio, which Yahoo drops after the June and December
    results because those come without a balance sheet.
    """
    before = (old or {}).get("body") or {}
    had = before.get("netIncomeToCommon") is not None
    if had and raw.get("netIncomeToCommon") is None and _age(old) < _KEEP_OLD_FOR:
        return False
    if raw and raw.get("currentRatio") is None and before.get("currentRatio") is not None:
        upto = clean_facts.quarter(before)
        seen = before.get("currentRatioOn") or (upto.isoformat() if upto else None)
        if seen and (paths.today_ist() - date.fromisoformat(seen)).days <= _RATIO_FOR:
            raw |= {"currentRatio": before["currentRatio"], "currentRatioOn": seen}
    return True


def _first_known(symbol: str, ask) -> dict:
    """The answer for a stock, under its newest symbol or else under an earlier one:
    Yahoo can take weeks to follow a new symbol."""
    answer = ask(symbol)
    if answer:
        return answer
    try:
        from core import universe
    except ImportError:
        return answer
    return next((found for old in universe.former_names(symbol) if (found := ask(old))), {})


# ── asking many at once ──────────────────────────────────────────────────────
class _Halt:
    """Set by the caller's ``stop`` or by us, when going on makes no sense."""

    def __init__(self, stop):
        self._stop, self._own = stop, threading.Event()

    def set(self) -> None:
        self._own.set()

    def is_set(self) -> bool:
        return self._own.is_set() or (self._stop is not None and self._stop.is_set())


def _collect(kind: str, names: list[str], due: list[str], ask, worth_keeping, progress, stop, doing: str) -> dict:
    """Ask Yahoo about every company that is due, saving each answer as it arrives."""
    out = _report(names, due)
    halt, in_a_row = _Halt(stop), 0
    pauses = yahoo._PAUSES if len(due) > 5 else _PATIENCE
    if progress:
        progress(out["fresh"], len(names), doing)

    def work(symbol: str) -> dict:
        if halt.is_set():
            raise net.Unavailable("stopped")
        try:
            return ask(symbol, halt, pauses)
        except net.Blocked:
            halt.set()
            raise

    failed = set()
    with ThreadPoolExecutor(_WORKERS) as pool:
        jobs = {pool.submit(work, s): s for s in due}
        try:
            for done, job in enumerate(as_completed(jobs), out["fresh"] + 1):
                symbol = jobs[job]
                try:
                    answer = job.result()
                except net.Unavailable as e:
                    failed.add(symbol)
                    in_a_row += 1
                    out["blocked"] = out["blocked"] or isinstance(e, net.Blocked)
                    if in_a_row >= _GIVE_UP_AFTER:
                        halt.set()
                else:
                    in_a_row = 0
                    if worth_keeping(symbol, answer):
                        company_db.save(kind, {symbol: answer})
                        out["fetched"] += 1
                    else:
                        failed.add(symbol)
                if progress:
                    progress(done, len(names), f"{doing}: {symbol}")
        finally:
            halt.set()                      # also when Ctrl+C or a bug ends the loop: no more requests
    out["failed"] = [s for s in due if s in failed]
    out["stopped"] = bool(stop is not None and stop.is_set())
    return _finish(out, kind, names, None, doing)


def _report(names: list[str], due: list[str]) -> dict:
    return {"fetched": 0, "fresh": len(names) - len(due), "unknown": [], "failed": [], "blocked": False, "stopped": False}


def _one_by_one(out: dict, symbol: str, kind: str, ask, stop) -> None:
    if stop is not None and stop.is_set():
        out["stopped"] = True
    if out["stopped"] or out["blocked"]:
        out["failed"].append(symbol)
        return
    try:
        answer = ask(symbol)
    except net.Unavailable as e:
        out["failed"].append(symbol)
        out["blocked"] = isinstance(e, net.Blocked)
        return
    company_db.save(kind, {symbol: answer})
    out["fetched"] += 1


def _finish(out: dict, kind: str, names: list[str], progress, doing: str) -> dict:
    if progress:
        progress(len(names), len(names), doing)
    out["unknown"] = [s for s, r in company_db.load(kind, names).items() if not r["body"]]
    return out


# ── share counts, from NSE's file of the day ─────────────────────────────────
def _refresh_share_counts(stop=None) -> None:
    """One small file has the share count and closing price of every company. Asked at most
    twice a day. When NSE does not answer, the last ones are used."""
    mark = company_db.one("nse", "")
    if _age(mark) < 0.5:
        return
    have = (mark or {"body": {}})["body"].get("on") or ""
    day = paths.today_ist() if paths.now_ist().hour >= 19 else paths.today_ist() - timedelta(days=1)
    try:
        for _ in range(7):                  # holidays have no file
            if day.isoformat() <= have or (stop is not None and stop.is_set()):
                break
            if day.weekday() < 5:
                r = net.get(_SHARES_URL.format(day), timeout=60)
                if r.status_code == 200:
                    counts = read_share_counts(r.content)
                    company_db.save("nse", counts | {"": {"on": max(c["on"] for c in counts.values())}})
                    return
            day -= timedelta(days=1)
        if mark:
            company_db.save("nse", {"": mark["body"]})     # nothing newer: do not ask again for a while
    except net.Unavailable:
        return


def read_share_counts(content: bytes) -> dict[str, dict]:
    """``{symbol: {"shares", "close", "on"}}`` from NSE's daily "PR" zip file."""
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as z:
            name = next(n for n in z.namelist() if n.lower().startswith("mcap"))
            rows = list(csv.reader(z.read(name).decode("latin-1").splitlines()))
        head = [h.strip() for h in rows[0]]
        at = {k: head.index(k) for k in ("Trade Date", "Symbol", "Series", "Issue Size")}
        price = next(i for i, h in enumerate(head) if h.startswith("Close Price"))
    except (zipfile.BadZipFile, StopIteration, IndexError, ValueError) as e:
        raise net.Unavailable("NSE sent an unreadable file of share counts") from e
    out = {}
    for row in rows[1:]:
        cells = [c.strip() for c in row]
        if len(cells) < len(head) or cells[at["Series"]] not in ("EQ", "BE", "BZ"):
            continue
        shares, close = float(cells[at["Issue Size"]] or 0), float(cells[price] or 0)
        if shares > 0 and close > 0:
            on = datetime.strptime(cells[at["Trade Date"]], "%d %b %Y").date().isoformat()
            out[paths.bare(cells[at["Symbol"]])] = {"shares": shares, "close": close, "on": on}
    if len(out) < 1000:
        raise net.Unavailable("NSE sent an incomplete file of share counts")
    return out


# ── exchange rates, for the few that report in dollars ───────────────────────
def _rates() -> dict[str, dict]:
    return {code: r["body"] for code, r in company_db.load("rate").items()}


def _refresh_rates(stop=None) -> None:
    """Rupees per dollar, now and for each month, when a saved company needs it."""
    saved = company_db.load("rate")
    codes = {r["body"].get("financialCurrency") for r in company_db.load("yahoo").values()} - {None, "", "INR"}
    for code in codes:
        if _age(saved.get(code)) < 3:
            continue
        try:
            r = yahoo._get(_RATES_URL.format(code), {"range": "6y", "interval": "1mo"}, stop=stop, pauses=_PATIENCE)
            company_db.save("rate", {code: _read_rates(r)})
        except net.Unavailable:
            continue


def _read_rates(r) -> dict[str, float]:
    try:
        chart = r.json()["chart"]["result"][0]
        closes = zip(chart["timestamp"], chart["indicators"]["quote"][0]["close"])
        # A month starts at midnight in London, which in summer is 23:00 the day before in UTC.
        table = {f"{datetime.fromtimestamp(t + 43200, timezone.utc):%Y-%m}": float(c) for t, c in closes if c}
        return table | {"now": float(chart["meta"]["regularMarketPrice"])}
    except (ValueError, KeyError, TypeError, IndexError) as e:
        raise net.Unavailable("Yahoo sent an unreadable exchange rate") from e


# ── gains that come once ─────────────────────────────────────────────────────
def _ask_gains(symbol: str, halt, pauses) -> dict[str, float]:
    """``{"2026-09-30": what was left of one-time gains after tax, in the twelve months to that
    day}``, in the company's own currency. Below 0 for one-time losses, {} = Yahoo does not say."""
    def ask(name: str) -> dict:
        ticker = paths.yahoo(name)
        r = yahoo._get(_GAINS_URL.format(ticker), {"symbol": ticker, "type": f"{_GAINS},{_TAX_ON_THEM}",
                       "period1": 1420070400, "period2": int(time.time())}, stop=halt, pauses=pauses)
        if r.status_code == 404:
            return {}
        if r.status_code != 200:
            raise net.Unavailable(f"Yahoo answered {r.status_code}", r.status_code)
        return _read_gains(r)
    return _first_known(symbol, ask)


def _read_gains(r) -> dict[str, float]:
    try:
        found = {kind: {p["asOfDate"]: float(p["reportedValue"]["raw"]) for p in series.get(kind) or [] if p}
                 for series in r.json()["timeseries"]["result"] or [] for kind in (_GAINS, _TAX_ON_THEM) if kind in series}
    except (ValueError, KeyError, TypeError) as e:
        raise net.Unavailable("Yahoo sent an unreadable answer") from e
    tax = found.get(_TAX_ON_THEM, {})
    return {day: gain - tax.get(day, 0.0) for day, gain in found.get(_GAINS, {}).items()}


# ── promoters and pledged shares ─────────────────────────────────────────────
def _owners(symbol: str, saved: dict) -> dict:
    """The newest shareholding filing of one company. {} when NSE has none."""
    rows = net.nse_json(_OWNERS_URL, params={"index": "equities", "symbol": symbol},
                        referer="https://www.nseindia.com/companies-listing/corporate-filings-shareholding-pattern")
    if not isinstance(rows, list):
        raise net.Unavailable("NSE sent an unreadable list of shareholding filings")
    filings: dict[str, dict] = {}
    for row in rows:
        day = datetime.strptime(row["date"], "%d-%b-%Y").date().isoformat()
        if day not in filings or int(row["recordId"]) > int(filings[day]["recordId"]):   # a correction replaces
            filings[day] = row
    if not filings:
        return {}
    as_of = max(filings)
    row, owned = filings[as_of], float(filings[as_of]["pr_and_prgrp"])
    # Compare with the last quarter's filing, not with an extra one sent in between.
    before = filings.get(max((d for d in filings if d < as_of and d[5:] in _QUARTER_ENDS), default=""))
    if saved.get("filing") == row["recordId"]:
        found = {k: saved[k] for k in ("shares", "pledged_pct")}
    else:
        r = net.get(row["xbrl"].replace("nsearchives.nseindia.in", "nsearchives.nseindia.com"), timeout=60)
        if r.status_code != 200:
            raise net.Unavailable(f"NSE answered {r.status_code}", r.status_code)
        found = read_owners(r.content)
        if not owned:                       # nobody to pledge anything
            found["pledged_pct"] = 0.0
    return found | {"promoter_pct": owned, "as_of": as_of, "filing": row["recordId"],
                    "promoter_change": round(owned - float(before["pr_and_prgrp"]), 2) if before else None}


def read_owners(content: bytes) -> dict:
    """``shares`` (all there are) and ``pledged_pct`` (of the promoters' own) from a filing."""
    promoters: dict[str, str] = {}
    everyone: dict[str, str] = {}
    answers = []
    for fact in bank_quality.read_xbrl(content):
        if fact["about"] == ("ShareholdingOfPromoterAndPromoterGroupMember",):
            promoters.setdefault(fact["name"], fact["value"])
        elif fact["about"] == ("ShareholdingPatternMember",):
            everyone.setdefault(fact["name"], fact["value"])
        elif not fact["about"] and fact["name"].startswith("WhetherAnySharesHeldByPromotersAreEncumbered"):
            answers.append(fact["value"].lower())
    part, count = promoters.get("EncumberedSharesHeldAsPercentageOfTotalNumberOfShares"), everyone.get("NumberOfShares")
    if part is not None:
        pledged = round(100 * float(part), 2)
    else:                                   # the number is only there when something is pledged
        pledged = 0.0 if answers and "true" not in answers else None
    return {"shares": float(count) if count else None, "pledged_pct": pledged}


# ── small helpers ────────────────────────────────────────────────────────────
def _names(symbols) -> list[str]:
    return list(dict.fromkeys(paths.bare(s) for s in symbols if paths.bare(s)))


def _actions() -> dict[str, list[dict]]:
    """Splits, bonuses and demergers by symbol."""
    try:
        from core import prices
    except ImportError:
        return {}
    out: dict[str, list[dict]] = {}
    for a in prices.actions():
        if a["kind"] in ("split", "bonus", "demerger"):
            out.setdefault(a["symbol"], []).append(a)
    return out
