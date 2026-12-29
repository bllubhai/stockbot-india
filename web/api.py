"""
What the page can ask StockBot: one small function per address.

Each takes what the page sent and returns what the page shows, both plain dicts, so
the tests can call them without a web server. Nothing is decided here. Every answer
comes from ``core/``; this file puts the pieces of a page together, follows stocks
that changed their symbol, and turns a failure into a sentence the owner can use.

When one piece of a page cannot be loaded, the rest still comes. The missing piece is
None, never 0 and never "you own nothing", and ``problems`` says what is missing.
"""

from __future__ import annotations

import contextlib
import math
import os
import re
import threading
import traceback
from datetime import date, timedelta
from functools import lru_cache

from core import net, paths

_ALMOST = 12                               # how many "nearly made it" stocks Discover shows
_FOUND = 8                                 # how many companies a search shows
_NEW_FOR = 180                             # days a company counts as new on NSE
_JUST_JOINED = 31                          # days it is counted in the top bar
_CHART = 250                               # trading days on the chart, about a year
_AVERAGE = 200                             # trading days in the chart's slow line
_PATIENCE = 15                             # seconds a page waits for something new from NSE
_LOG_LIMIT = 1_000_000

_SYMBOL = re.compile(r"[A-Z0-9&_-]{1,30}")
_CARD = ("name", "sector", "industry", "size", "selling", "price", "price_date", "change_1d", "ret_12m",
         "headline", "verdict", "code", "rank", "pillars", "why", "risks", "flip", "listed_on")
_COLUMNS = ("symbol", "name", "verdict", "code", "rank", "company", "price_rank", "trend", "price", "change_1d",
            "ret_12m", "size", "sector", "market_cap_cr", "pe", "roe", "debt_equity")
_FILINGS = "what the company told NSE"
_OLD_LIST = "NSE did not answer just now, so this is the list StockBot saved before. Newer companies may be missing."
_ON_TRIAL = "The BUY rule is on trial: nobody knows yet if its picks do better than a simple index fund."

# One change to the owner's stocks at a time, or two quick clicks could lose one of them.
_changing = threading.Lock()
_starting = threading.Lock()
_checking = threading.Lock()
_listing = threading.Lock()
# Answers the owner asked for one by one: symbol -> (the update it was compared with, answer).
_asked_for: dict[str, tuple[str | None, dict]] = {}


# ── running one address ──────────────────────────────────────────────────────
class Problem(Exception):
    """Something the owner can put right. The sentence is shown on the page as it is."""

    def __init__(self, sentence: str, status: int = 400, **more):
        super().__init__(sentence)
        self.status = status
        self.more = more


def answer(method: str, address: str, sent: dict) -> tuple[int, dict]:
    """Status and content for one request. A failure that has a known reason becomes a
    sentence. Anything else is a bug: it is raised, and the server writes it down."""
    here, elsewhere = (_POST, _GET) if method == "POST" else (_GET, _POST)
    if address not in here:
        if address in elsewhere:
            return 405, {"error": "This address works differently. Load the page again."}
        return 404, {"error": "StockBot has no such address. Load the page again."}
    try:
        return 200, here[address](sent)
    except Problem as p:
        return p.status, {"error": str(p), **p.more}
    except paths.AlreadyRunning:
        return 409, {"error": "StockBot is updating right now. Try again when it has finished."}
    except net.Blocked:
        return 503, {"error": "NSE or Yahoo asked StockBot to slow down. Wait about 10 minutes, then try again."}
    except net.Unavailable:
        return 503, {"error": "NSE or Yahoo could not be reached. Check your internet connection, then try again."}
    except OSError:
        log_problem(address)
        return 500, {"error": "StockBot could not read or save its files. Check that this computer's disk "
                              "is not full, then try again."}


def _piece(problems: list[str], what: str, ask, otherwise=None):
    """One part of a page. If it fails, the rest still loads and the page is told."""
    try:
        return ask()
    except net.Unavailable:
        pass
    except Exception:
        log_problem(what)
    _missing(problems, what)
    return otherwise


def _in_time(problems: list[str], what: str, ask, otherwise):
    """The same for a website that may not answer at all: after a while the page goes on
    without it. The question itself carries on, so the next page finds its answer."""
    answers: list = []
    asking = threading.Thread(target=lambda: answers.append(_piece(problems, what, ask, otherwise)), daemon=True)
    asking.start()
    asking.join(_PATIENCE)
    if not answers:
        _missing(problems, what)
    return answers[0] if answers else otherwise


def _missing(problems: list[str], what: str) -> None:
    sentence = f"StockBot could not load {what} just now."
    if sentence not in problems:
        problems.append(sentence)


def log_problem(where: str) -> None:
    """Write the error being handled to ``data/run/web.log``. The older half is dropped
    before the file reaches 1 MB."""
    entry = f"{paths.stamp()}  {where}\n{traceback.format_exc()[-20_000:]}\n".encode("utf-8", "replace")
    with _log_lock, contextlib.suppress(OSError):
        path = paths.run("web.log")
        if os.path.exists(path) and os.path.getsize(path) + len(entry) > _LOG_LIMIT:
            with open(path, "rb") as f:
                f.seek(-_LOG_LIMIT // 2, os.SEEK_END)
                newer = f.read()
            with open(path, "wb") as f:
                f.write(newer[newer.find(b"\n") + 1:])
        with open(path, "ab") as f:
            f.write(entry)


_log_lock = threading.Lock()


def close() -> None:
    """The page is being closed. Let a change that is being saved finish, and stop an
    update that was started from the page: nothing may keep running afterwards."""
    from core import scan
    if _changing.acquire(timeout=10):
        _changing.release()
    scan.stop_background()


# ── stocks, whatever they are called today ───────────────────────────────────
def _scan() -> dict | None:
    """The newest update. None before the first one, or when its file is damaged."""
    from core import scan
    newest = scan.latest()
    return newest if isinstance(newest, dict) and isinstance(newest.get("stocks"), list) else None


def _symbol(sent: dict) -> str:
    """The stock the page asked about, by the symbol it has today."""
    from core import universe
    symbol = sent.get("symbol")
    symbol = paths.bare(symbol) if isinstance(symbol, str) else ""
    if not _SYMBOL.fullmatch(symbol):
        raise Problem("Which stock is it? Use its NSE symbol, for example TCS or M&M.")
    return universe.resolve(symbol)


def _listed() -> dict:
    """NSE's list. If it was never loaded, it is loaded now, so that a brand-new StockBot
    can already find companies."""
    from core import universe
    if not universe.all_stocks():
        with _listing:
            if not universe.all_stocks():
                universe.refresh()
    return universe.all_stocks()


def _company(symbol: str) -> dict:
    """NSE's entry for one stock."""
    from core import universe
    entry = universe.get(symbol)
    if entry:
        return entry
    if not _listed():
        raise Problem("NSE's list of companies could not be loaded. Check your internet connection, then try again.", 503)
    entry = universe.get(symbol)
    if not entry:
        raise Problem(f"NSE has no stock called {symbol}. Try the company's name in the search box.", 404)
    return entry


def _record(symbol: str) -> dict | None:
    """The newest answer for one stock, also if it was judged under an older symbol."""
    from core import scan, universe
    newest = _scan()
    if newest is None:
        return None
    compared_with, fresh = _asked_for.get(symbol, (None, None))
    if fresh and compared_with == newest.get("finished_at"):
        return fresh
    found = scan.stocks()
    if symbol in found:
        return found[symbol]
    for old in universe.former_names(symbol):
        if old in found:
            return {**found[old], "symbol": symbol, "name": (universe.get(symbol) or found[old])["name"]}
    return None


def _not_checked(entry: dict, problems: list[str]) -> dict:
    """A stock without an answer, in the same shape as one that was judged."""
    from core import surveillance
    symbol = entry["symbol"]
    row = _piece(problems, "the share price", lambda: _last_close(symbol), {})
    flags = _piece(problems, "NSE's watch lists", lambda: surveillance.flags(symbol), [])
    blocked = next((f["text"] for f in flags if f.get("level") == "block"), None)
    flip = "Press “Check it now” and StockBot will look at it."
    if not entry.get("active", True):
        headline, flip = "This stock is no longer on NSE's list, so it can't be bought there.", None
    elif blocked:
        headline, flip = blocked, "Nothing for now. NSE has to lift this first."
    elif _scan() is None:
        headline, flip = "StockBot hasn't checked the market yet.", "Update StockBot first. It compares every company with all the others."
    else:
        headline = "StockBot hasn't checked this stock yet."
    return {
        "symbol": symbol, "name": entry.get("name") or symbol, "series": entry.get("series"), "isin": entry.get("isin"),
        "sector": None, "industry": entry.get("industry"), "kind": None,
        "listed_on": entry.get("listed_on"), "nifty500": bool(entry.get("nifty500")),
        "price": _number(row.get("close")), "price_date": row.get("date"), "change_1d": _number(row.get("change_pct")),
        "ret_1m": None, "ret_6m": None, "ret_12m": None, "vol": None, "high_52w": None, "low_52w": None,
        "worst_fall_1y": None, "above_200dma": None, "days_below_200dma": None, "sessions": None,
        "traded_today": None, "traded_126": None, "market_cap_cr": None, "size": None, "turnover_cr": None, "selling": None,
        "fields": {}, "completeness": None, "missing": [], "facts_date": None, "factors": {}, "years": [],
        "pledge": None, "bank": None, "flags": flags, "serious": [],
        "pillars": {}, "rank": None, "verdict": "DON'T BUY", "code": "NOT_CHECKED", "headline": headline,
        "why": [], "risks": [], "blockers": [], "flip": flip, "careful": False,
    }


def _last_close(symbol: str):
    from core import prices
    newest = prices.latest()
    return newest.loc[symbol] if symbol in newest.index else {}


def _card(record: dict, owned: set, saved: set) -> dict:
    """The short version of a stock, for Discover and My stocks."""
    from core import universe
    symbol = universe.resolve(record["symbol"])
    return {"symbol": symbol, **{key: record.get(key) for key in _CARD}, "isin": (universe.get(symbol) or {}).get("isin"),
            "owned": symbol in owned, "saved": symbol in saved}


def _owned() -> set[str]:
    from core import holdings, universe
    return {universe.resolve(lot["symbol"]) for lot in holdings.lots()}


def _saved() -> list[str]:
    from core import holdings, universe
    return list(dict.fromkeys(universe.resolve(s) for s in holdings.saved()))


def _positions() -> list[dict]:
    """What the owner has, with KEEP, WATCH or SELL, at the last closing prices."""
    from core import my_stocks
    return my_stocks.overview(live=False)["positions"]


# ── reading: the pages ───────────────────────────────────────────────────────
def home(sent: dict) -> dict:
    """The top of every page: how fresh the answers are, and the counts."""
    from core import nse_calendar, scan as updates, universe

    problems: list[str] = []
    scan, running = _scan(), updates.progress_now()
    positions = _piece(problems, "your stocks", _positions)
    saved = _piece(problems, "your saved stocks", _saved)
    joined = _piece(problems, "the new companies on NSE", lambda: universe.recent_listings(_JUST_JOINED))
    needs_look = None if positions is None else [
        p for p in positions if (p.get("answer") or {}).get("answer") in ("SELL", "WATCH")]
    return {
        "scan": scan and _about(scan, problems),
        "due": _piece(problems, "NSE's calendar", updates.is_due),
        "update": running,
        "counts": {
            "buy": scan and sum(r.get("verdict") == "BUY" for r in scan["stocks"]),
            "judged": scan and _judged(scan),
            "mine": _count(positions), "needs_look": _count(needs_look),
            "new": _count(joined), "saved": _count(saved),
        },
        "market": {**((scan or {}).get("market") or {}),
                   **_piece(problems, "NSE's opening hours", nse_calendar.market_status, {})},
        "trial": _piece(problems, "the BUY rule's record", lambda: _trial(
            (paths.data(), scan and scan.get("finished_at"), bool(running.get("running")))), _ON_TRIAL),
        "problems": problems,
    }


def _about(scan: dict, problems: list[str]) -> dict:
    coverage = scan.get("coverage") or {}
    return {
        "price_date": scan.get("price_date"), "finished_at": scan.get("finished_at"),
        "complete": bool(scan.get("complete")), "judged": _judged(scan), "listed": coverage.get("listed"),
        "sessions_old": _piece(problems, "NSE's calendar", lambda: _sessions_since(scan["price_date"])),
        "note": coverage.get("note"), "rules": scan.get("rules"),
    }


def _judged(scan: dict) -> int:
    judged = (scan.get("coverage") or {}).get("judged")
    return len(scan["stocks"]) if judged is None else judged


def _count(items) -> int | None:
    return None if items is None else len(items)


def _sessions_since(day: str) -> int:
    """How many trading days have finished since the prices of ``day``."""
    from core import nse_calendar
    at, newest, passed = date.fromisoformat(day), nse_calendar.last_session(), 0
    while at < newest:
        at += timedelta(days=1)
        passed += bool(nse_calendar.is_trading_day(at))
    return passed


@lru_cache(maxsize=1)
def _trial(update) -> str:
    """The record of the BUY rule in one sentence. It only changes with an update, and
    working it out takes a while, so it is remembered until the next one."""
    from core import track
    return track.scoreboard()["headline"]


def discover(sent: dict) -> dict:
    """Every BUY, best first, and the ones that came closest."""
    stocks = (_scan() or {}).get("stocks", [])
    problems: list[str] = []
    owned = _piece(problems, "your stocks", _owned, set())
    saved = set(_piece(problems, "your saved stocks", _saved, []))
    ranked = sorted(stocks, key=lambda r: -(r.get("rank") or 0))
    return {
        "picks": [_card(r, owned, saved) for r in ranked if r.get("verdict") == "BUY"],
        "almost": [_card(r, owned, saved) for r in ranked if r.get("code") == "NOT_BEST"][:_ALMOST],
        "problems": problems,
    }


def stock(sent: dict) -> dict:
    """Everything about one company."""
    from core import money_profile, nse_calendar, portfolio, prices, technical_analysis, universe

    symbol = _symbol(sent)
    problems: list[str] = []
    record = _record(symbol) or _not_checked(_company(symbol), problems)
    hist = _piece(problems, "the price chart", lambda: prices.history(symbol, days=_CHART + _AVERAGE))
    has_prices = hist is not None and len(hist) > 0
    positions = _piece(problems, "your stocks", _positions)
    listing = universe.get(symbol)
    return {
        "stock": record,
        "chart": _chart(hist) if has_prices else {"dates": [], "close": [], "avg200": []},
        "mine": next((p for p in positions or [] if universe.resolve(p["symbol"]) == symbol), None),
        "saved": symbol in _piece(problems, "your saved stocks", _saved, []),
        "suggest": None if positions is None else _piece(
            problems, "the suggested amount",
            lambda: portfolio.suggest_amount(record, money_profile.load(), positions)),
        "dates": _piece(problems, "the coming dates", lambda: nse_calendar.upcoming([symbol]), []),
        "chart_read": _piece(problems, "the chart's signals",
                             lambda: technical_analysis.analyze_chart(hist)) if has_prices else None,
        "listing": listing and {**listing, "former_names": universe.former_names(symbol)},
        "problems": problems,
    }


def _chart(hist) -> dict:
    close = hist["Close"]
    average = close.rolling(_AVERAGE).mean()
    return {
        "dates": [f"{day:%Y-%m-%d}" for day in close.index[-_CHART:]],
        "close": [_number(v, 2) for v in close.iloc[-_CHART:]],
        "avg200": [_number(v, 2) for v in average.iloc[-_CHART:]],
    }


def news(sent: dict) -> dict:
    """Headlines and filings. Kept apart from ``stock`` because websites have to be asked.
    ``checked`` tells "there is no news" from "nobody could look"."""
    from core import news as headlines, nse_announcements

    symbol = _symbol(sent)
    name = (_record(symbol) or _company(symbol))["name"]
    problems: list[str] = []
    asking = threading.Thread(target=_piece, args=(problems, _FILINGS, nse_announcements.refresh), daemon=True)
    filings_known = bool(nse_announcements.checked_at())
    if filings_known:                      # the very first load takes minutes and belongs to an update
        asking.start()
    found = _piece(problems, "the news", lambda: headlines.headlines(symbol, name), [])
    # News is looked up again after 6 hours, so an older time stamp means it failed just now.
    age = paths.age_hours(headlines.checked(symbol))
    checked = age is not None and age < 7
    if filings_known:
        asking.join(_PATIENCE)
    filings = _piece(problems, _FILINGS, lambda: nse_announcements.filings(symbol), [])
    if not checked:
        _missing(problems, "the news")
    if not filings_known or asking.is_alive():
        _missing(problems, _FILINGS)
    return {"news": [_safe_link(item) for item in found], "filings": [_safe_link(item) for item in filings],
            "checked": checked, "problems": problems}


def _safe_link(item: dict) -> dict:
    """Links come from other websites. Only ordinary web addresses are passed on."""
    url = item.get("url")
    good = isinstance(url, str) and url.lower().startswith(("https://", "http://"))
    return {**item, "url": url if good else None}


def search(sent: dict) -> dict:
    """Companies by name or symbol. ``verdict`` is None when StockBot has no answer yet."""
    from core import universe
    text = str(sent.get("q") or "").strip()[:80]
    results = []
    for entry in universe.search(text, limit=_FOUND) if text and _listed() else []:
        record = _record(entry["symbol"]) or {}
        results.append({"symbol": entry["symbol"], "name": entry["name"], "verdict": record.get("verdict"),
                        "code": record.get("code", "NOT_CHECKED"), "size": record.get("size"), "rank": record.get("rank")})
    return {"results": results}


def mine(sent: dict) -> dict:
    """What the owner has, what it is worth, and KEEP, WATCH or SELL for each."""
    from core import my_stocks, universe
    try:
        view = my_stocks.overview(live=True)
    except net.Unavailable:
        view = my_stocks.overview(live=False)
    problems: list[str] = []
    owned, saved = _owned(), _saved()
    records = [_record(s) or _not_checked(universe.get(s) or {"symbol": s}, problems) for s in saved]
    return {**view, "saved": [_card(r, owned, set(saved)) for r in records], "problems": problems}


def new(sent: dict) -> dict:
    """Companies that joined NSE lately, and what else changed on its list."""
    from core import nse_calendar, prices, rules, universe

    problems: list[str] = []
    changes = _in_time(problems, "NSE's newest list of companies", universe.refresh, {"stale": True, "note": _OLD_LIST})
    needed = rules.section("buy")["min_sessions"]
    closes = _piece(problems, "the share prices", lambda: prices.panel("close", days=_NEW_FOR))
    ahead = _piece(problems, "NSE's calendar", lambda: _next_sessions(nse_calendar, needed), [])
    listings = []
    for entry in universe.recent_listings(_NEW_FOR):
        symbol, record = entry["symbol"], _record(entry["symbol"]) or {}
        first, now, sessions = _since_first_day(closes, symbol)
        missing = needed - sessions if closes is not None else 0
        listings.append({
            "symbol": symbol, "name": entry["name"], "listed_on": entry["listed_on"], "days_listed": entry["days_listed"],
            "first_price": first, "price": now, "change_pct": _number((now / first - 1) * 100, 1) if first else None,
            "verdict": record.get("verdict"), "code": record.get("code", "NOT_CHECKED"),
            "judged_from": ahead[missing - 1] if 0 < missing <= len(ahead) else None,
            "size": record.get("size"),
        })
    since = (paths.today_ist() - timedelta(days=_NEW_FOR)).isoformat()
    left = [r for r in universe.all_stocks().values() if not r["active"] and (r["last_seen"] or "") >= since]
    renamed = [*(changes.get("renamed") or []), *(((_scan() or {}).get("universe") or {}).get("renamed") or [])]
    return {
        "listings": listings,
        "renamed": [list(pair) for pair in dict.fromkeys(tuple(pair) for pair in renamed)],
        "removed": [{"symbol": r["symbol"], "name": r["name"], "last_seen": r["last_seen"]}
                    for r in sorted(left, key=lambda r: r["last_seen"], reverse=True)],
        "checked_at": changes.get("checked_at"), "stale": bool(changes.get("stale")), "note": changes.get("note"),
        "problems": problems,
    }


def _since_first_day(closes, symbol: str) -> tuple[float | None, float | None, int]:
    """First and newest closing price of a new stock, and how many trading days lie between."""
    known = closes[symbol].dropna() if closes is not None and symbol in closes else []
    if not len(known):
        return None, None, 0
    return _number(known.iloc[0], 2), _number(known.iloc[-1], 2), len(closes) - closes.index.get_loc(known.index[0])


def _next_sessions(calendar, count: int) -> list[str]:
    """The coming trading days, as far as NSE's holidays are known."""
    day, found = calendar.last_session(), []
    while len(found) < count:
        day += timedelta(days=1)
        if calendar.is_trading_day(day):
            found.append(day.isoformat())
    return found


def scoreboard(sent: dict) -> dict:
    """How the rules did so far, losses included, and how the owner did."""
    from core import track
    problems: list[str] = []
    return {
        "rules": track.scoreboard(),
        "replay": _piece(problems, "the practice run", track.replay),
        "mine": _piece(problems, "your stocks", _own_result),
        "problems": problems,
    }


def _own_result() -> dict | None:
    """Everything the owner bought, sold or not, next to the same money in an index fund.
    A sum is None as soon as one price it needs is not known."""
    from core import holdings
    positions, sales = _positions(), holdings.sales()
    if not positions and not sales:
        return None
    still = holdings.totals(positions)
    paid = [sale["qty"] * sale["buy_price"] for sale in sales]
    gains = [still["gain"], *(sale["gain"] for sale in sales)]
    ahead = [still["vs_index"] if positions else 0] + [
        None if sale.get("index_pct") is None else sale["gain"] - cost * sale["index_pct"] / 100
        for sale, cost in zip(sales, paid)]
    return {
        "invested": still["invested"] + sum(paid), "gain": None if None in gains else sum(gains),
        "vs_index": None if None in ahead else sum(ahead), "open": len(positions), "sold": len(sales),
    }


def all_stocks(sent: dict) -> dict:
    """Every judged stock on one short row each."""
    from core import universe
    rows = []
    for r in (_scan() or {}).get("stocks", []):
        pillars, fields = r.get("pillars") or {}, r.get("fields") or {}
        ranks = [_number((pillars.get(p) or {}).get("rank"), 1) for p in ("company", "price", "trend")]
        rows.append([
            universe.resolve(r["symbol"]), r.get("name") or r["symbol"], r.get("verdict"), r.get("code"),
            _number(r.get("rank"), 1), *ranks, _number(r.get("price"), 2), _number(r.get("change_1d"), 2),
            _number(r.get("ret_12m"), 1), r.get("size"), r.get("sector"), _number(r.get("market_cap_cr"), 1),
            _number(fields.get("pe"), 2), _number(fields.get("roe"), 4), _number(fields.get("debt_equity"), 1),
        ])
    return {"columns": list(_COLUMNS), "rows": rows}


def progress(sent: dict) -> dict:
    from core import scan
    return scan.progress_now()


def plan(sent: dict) -> dict:
    """The money questions, the owner's answers, and what follows from them."""
    from core import money_profile, planner
    answers = money_profile.load()
    return {
        "questions": money_profile.QUESTIONS, "answers": answers,
        "plan": planner.plan(answers) if answers else None,
        "needs_review": bool(answers and money_profile.needs_review(answers)),
    }


# ── changing: what the owner tells StockBot ──────────────────────────────────
def save_plan(sent: dict) -> dict:
    from core import money_profile
    answers = sent.get("answers")
    if not isinstance(answers, dict):
        raise Problem("Answer the questions first.")
    wrong = money_profile.problems(answers)
    if wrong:
        raise Problem(wrong[0], problems=wrong)
    with _changing:
        money_profile.save(answers)
    return plan({})


def check(sent: dict) -> dict:
    """Judge one stock again now, with fresh facts."""
    from core import scan
    symbol = _symbol(sent)
    if not _company(symbol).get("active", True):
        raise Problem("This stock is no longer on NSE's list, so there is nothing to check.")
    with _checking:
        newest = _scan()
        if newest is None:
            raise Problem("StockBot compares every company with all the others, so it has to check the market first. "
                          "Press “Check the market now” on Discover.", 409)
        record = scan.one(symbol)
        _asked_for[symbol] = (newest.get("finished_at"), record)
    problems = []
    if (record.get("facts_date") or "") < paths.today_ist().isoformat():
        problems.append("Yahoo sent no new facts about this company just now, so this answer uses older ones.")
    return {"stock": record, "problems": problems}


def update(sent: dict) -> dict:
    from core import scan
    with _starting:
        return {"started": bool(scan.start_in_background())}


def buy(sent: dict) -> dict:
    """Write down a purchase the owner made in their broker app."""
    from core import holdings
    symbol = _symbol(sent)
    _company(symbol)
    trade, note, snapshot = _trade(sent, "bought"), _text(sent, "note"), _snapshot(symbol)
    with _changing:
        twice = any(all(lot.get(k) == trade[k] for k in ("qty", "price", "on")) for lot in holdings.lots(symbol))
        lot = _told(lambda: holdings.buy(symbol, **trade, note=note, snapshot=snapshot))
    odd = list(lot.get("warnings") or [])
    if twice:
        odd.append("You had already written down exactly the same purchase. If you pressed the button twice, "
                   "remove one of them in My stocks.")
    return {"ok": True, "lot": lot, "warnings": odd}


def sell(sent: dict) -> dict:
    """Write down a sale the owner made in their broker app."""
    from core import holdings, tax
    symbol = _symbol(sent)
    trade, reason = _trade(sent, "sold"), _text(sent, "reason")
    with _changing:
        lots = holdings.lots(symbol)
        sales = _told(lambda: holdings.sell(symbol, **trade, reason=reason))
    # From here on the sale is saved. A failure below must not make it look as if it wasn't.
    owed = _piece([], "the tax on a sale", lambda: tax.estimate(lots, trade["price"], trade["qty"], trade["on"]))
    return {"ok": True, "sales": sales, "tax": owed, "warnings": sales[0].get("warnings") or []}


def edit_lot(sent: dict) -> dict:
    """Correct a purchase that was typed wrongly."""
    from core import holdings
    lot_id, changes = _lot_id(sent), {}
    if "qty" in sent:
        changes["qty"] = _shares(sent)
    if "price" in sent:
        changes["price"] = _price(sent)
    if "on" in sent:
        changes["on"] = _day(sent, "bought")
    if "charges" in sent:
        changes["charges"] = _charges(sent)
    if "note" in sent:
        changes["note"] = _text(sent, "note")
    if not changes:
        raise Problem("Nothing was changed.")
    with _changing:
        lot = _told(lambda: holdings.edit(lot_id, **changes))
    return {"ok": True, "lot": lot, "warnings": lot.get("warnings") or []}


def delete_lot(sent: dict) -> dict:
    """Remove a purchase that never happened, or a sale: then its shares are back."""
    from core import holdings
    lot_id = _lot_id(sent)
    with _changing:
        _told(lambda: holdings.delete(lot_id))
    return {"ok": True}


def save(sent: dict) -> dict:
    """Keep a stock under "Saved for later"."""
    from core import holdings
    symbol = _symbol(sent)
    _company(symbol)
    with _changing:
        holdings.save(symbol)
    return {"ok": True, "saved": True}


def unsave(sent: dict) -> dict:
    from core import holdings, universe
    symbol = _symbol(sent)
    with _changing:
        # It may have been saved under the symbol the stock had then.
        for name in {symbol, *(s for s in holdings.saved() if universe.resolve(s) == symbol)}:
            holdings.unsave(name)
    return {"ok": True, "saved": False}


# ── what the owner typed ─────────────────────────────────────────────────────
def _trade(sent: dict, did: str) -> dict:
    return {"qty": _shares(sent), "price": _price(sent), "on": _day(sent, did), "charges": _charges(sent)}


def _shares(sent: dict) -> int:
    qty = _typed_number(sent.get("qty"))
    if qty is None or qty <= 0 or qty != int(qty):
        raise Problem("How many shares? Write a whole number above 0, for example 5.")
    return int(qty)


def _price(sent: dict) -> float:
    price = _typed_number(sent.get("price"))
    if price is None or price <= 0:
        raise Problem("What was the price of one share, in rupees? Write a number above 0.")
    return price


def _charges(sent: dict) -> float:
    charges = _typed_number(sent.get("charges") or 0)
    if charges is None or charges < 0:
        raise Problem("Write the broker's charges in rupees, or leave them empty.")
    return charges


def _day(sent: dict, did: str) -> str:
    try:
        day = date.fromisoformat(sent.get("on"))
    except (TypeError, ValueError):
        raise Problem(f"Which day did you {'buy' if did == 'bought' else 'sell'} it?") from None
    if day > paths.today_ist():
        raise Problem("That day hasn't happened yet.")
    return day.isoformat()


def _text(sent: dict, key: str) -> str:
    text = str(sent.get(key) or "").strip()
    if len(text) > 500:
        raise Problem("That note is too long. Keep it under 500 letters.")
    return text


def _lot_id(sent: dict) -> str:
    lot_id = sent.get("id")
    if not isinstance(lot_id, str) or not lot_id:
        raise Problem("Which purchase do you mean? Load the page again and retry.")
    return lot_id


def _typed_number(value) -> float | None:
    """'₹2,900.50' -> 2900.5"""
    if isinstance(value, str):
        value = value.replace("₹", "").replace(",", "").strip()
    if isinstance(value, bool):
        return None
    try:
        value = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return value if math.isfinite(value) else None


def _told(change):
    """Make a change. What ``holdings`` refuses is a mistake the owner can correct, and
    its sentence says how."""
    try:
        return change()
    except (ValueError, LookupError) as e:
        raise Problem(str(e)) from e


def _snapshot(symbol: str) -> dict | None:
    """What StockBot said when the purchase was written down, to look back at later."""
    record = _record(symbol)
    return record and {key: record.get(key) for key in ("verdict", "code", "rank", "pillars", "price_date")}


# ── small helpers ────────────────────────────────────────────────────────────
def _number(value, digits: int | None = None) -> float | None:
    """An ordinary number, or None for anything that is not one (also NaN)."""
    if value is None or isinstance(value, (bool, str)):
        return None
    value = float(value)
    if not math.isfinite(value):
        return None
    return value if digits is None else round(value, digits)


_GET = {
    "home": home, "discover": discover, "stock": stock, "news": news, "search": search, "mine": mine,
    "new": new, "scoreboard": scoreboard, "plan": plan, "all": all_stocks, "progress": progress,
}
_POST = {
    "check": check, "buy": buy, "sell": sell, "lot/edit": edit_lot, "lot/delete": delete_lot,
    "save": save, "unsave": unsave, "plan": save_plan, "update": update,
}
