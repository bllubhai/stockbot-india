"""
How safe a bank's loans are, from the results every bank files with NSE each quarter.

For a bank "not paid back" is what decides, and Yahoo does not have it. The filings are
XBRL: files in which every number carries a name, a period and a currency.

Banks do not all fill them in the same way, so nothing is taken on trust:

- Bad loans are worked out from the amounts as well. The bank's own percentage is only
  used when it agrees with them.
- Half of the banks give the return on assets for the three months, the other half have
  already turned it into a yearly figure. Profit and size show which one it is.

Lenders that are not banks do not file these numbers with NSE. For them Screener.in is
asked, which has them for some.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta
from urllib.parse import quote

from core import company_db, net, paths, screener

_LIST = "https://www.nseindia.com/api/integrated-filing-results"
_PAGE = "https://www.nseindia.com/companies-listing/corporate-integrated-filing"
_FIRST_RESULTS = 10                        # days after a quarter ends before anyone reports it
_LAST_RESULTS = 60                         # and after which everyone has
_CHECK_AGAIN = 30                          # days, because filings get corrected


# ── what other modules use ───────────────────────────────────────────────────
def get(symbol: str) -> dict | None:
    """The newest quarter: ``gross_bad_loans_pct``, ``net_bad_loans_pct``, ``capital_pct``
    (own money for each ₹100 of risky loans), ``return_on_assets_pct`` (a year),
    ``quarter`` and ``source``. For banks also ``income_growth`` and ``profit_growth``
    against the same quarter a year before (0.07 = 7%) and ``url``, the filing as a page.

    None when nothing was found or nothing was asked yet.
    """
    saved = company_db.one("bank", symbol)
    return newest(saved["body"]) if saved else None


def newest(body: dict) -> dict | None:
    """The answer to give for one saved ``bank`` record."""
    quarters = body.get("quarters") or {}
    if not quarters:
        return None
    day = max(quarters)
    now, before = quarters[day], quarters.get(_year_before(day)) or {}
    return {"gross_bad_loans_pct": now.get("gross"), "net_bad_loans_pct": now.get("net"),
            "capital_pct": now.get("capital"), "return_on_assets_pct": now.get("on_assets"),
            "quarter": day, "source": body["source"], "url": now.get("url"),
            "income_growth": _growth(now, before, "income"), "profit_growth": _growth(now, before, "profit")}


def refresh(symbols, progress=None, stop=None) -> dict:
    """Look for new filings of these banks and lenders. Costs nothing between two results
    seasons. Returns ``{"fetched", "fresh", "unknown", "failed", "blocked"}``: *unknown* have
    no figures anywhere, *failed* could not be asked and keep what was saved."""
    names = list(dict.fromkeys(paths.bare(s) for s in symbols))
    saved = company_db.load("bank", names)
    due = [s for s in names if _is_due(saved.get(s))]
    out = {"fetched": 0, "fresh": len(names) - len(due), "unknown": [], "failed": [], "blocked": False}
    filings: dict | None = None
    for done, symbol in enumerate(due):
        if progress:
            progress(len(names) - len(due) + done, len(names), f"Checking loans that are not paid back: {symbol}")
        try:
            if stop is not None and stop.is_set():
                raise net.Unavailable("stopped")
            if filings is None:
                filings = _filings(due)
            if symbol in filings:
                body = _from_filings(filings[symbol], (saved.get(symbol) or {}).get("body") or {})
            else:
                body = _from_screener(symbol)
        except net.Unavailable as e:
            out["failed"].append(symbol)
            out["blocked"] = out["blocked"] or isinstance(e, net.Blocked)
            if filings is None:             # NSE's list itself: the others would fail as well
                out["failed"] = due
                break
            continue
        company_db.save("bank", {symbol: body})
        out["fetched"] += 1
    if progress:
        progress(len(names), len(names), "Checking loans that are not paid back")
    out["unknown"] = [s for s, r in company_db.load("bank", names).items() if not r["body"].get("quarters")]
    return out


def _is_due(saved: dict | None) -> bool:
    if saved is None:
        return True
    hours, today = paths.age_hours(saved["at"]), paths.today_ist()
    if hours is None or hours > _CHECK_AGAIN * 24:
        return True
    due_quarter = _quarter_end(today - timedelta(days=_FIRST_RESULTS))
    have = max(saved["body"].get("quarters") or {}, default="")
    return bool(have) and have < due_quarter.isoformat() and hours > 20


# ── finding the filings ──────────────────────────────────────────────────────
def _filings(symbols: list[str]) -> dict[str, dict[str, dict]]:
    """``{symbol: {quarter: filing}}`` for the banks among these: the newest quarter and the
    same one a year before. One request per quarter covers every company in India."""
    if len(symbols) <= 3:
        rows = [r for s in symbols for r in _ask(f"&symbol={quote(s, safe='')}&period_ended=all", 40)]
    else:
        today = paths.today_ist()
        last = _quarter_end(today)
        ends = [last] if (today - last).days > _LAST_RESULTS else [last, _quarter_end(last - timedelta(days=1))]
        rows = [r for end in ends for day in (end, date.fromisoformat(_year_before(end.isoformat())))
                for r in _ask(f"&period_ended={day:%d-%b-%Y}", 5000)]
    found: dict[str, dict[str, dict]] = {}
    for row in rows:
        # Stand-alone results: the group's own filing leaves the bad loans out.
        if "BANKING" not in (row.get("xbrl") or "") or row.get("consolidated") != "Standalone":
            continue
        day = datetime.strptime(row["qe_Date"], "%d-%b-%Y").date().isoformat()
        of = found.setdefault(paths.bare(row["symbol"]), {})
        if day not in of or int(row["seq_Id"]) > int(of[day]["seq_Id"]):     # a correction replaces
            of[day] = row
    wanted = {}
    for symbol in set(symbols) & set(found):
        day = max(found[symbol])
        wanted[symbol] = {d: found[symbol][d] for d in (day, _year_before(day)) if d in found[symbol]}
    return wanted


def _ask(what: str, size: int) -> list[dict]:
    answer = net.nse_json(f"{_LIST}?index=equities&type=Integrated%20Filing-%20Financials&page=1&size={size}{what}",
                          referer=_PAGE, timeout=60)
    rows = answer.get("data") if isinstance(answer, dict) else None
    if not isinstance(rows, list):
        raise net.Unavailable("NSE sent an unreadable list of results")
    return rows


def _from_filings(filings: dict[str, dict], saved: dict) -> dict:
    had = saved.get("quarters") or {}
    quarters = {}
    for day, row in filings.items():
        if (had.get(day) or {}).get("version") == row["seq_Id"]:
            quarters[day] = had[day]
            continue
        # Both of NSE's names lead to the same files. This one shares the speed limit.
        r = net.get(row["xbrl"].replace("nsearchives.nseindia.in", "nsearchives.nseindia.com"), timeout=60)
        if r.status_code != 200:
            raise net.Unavailable(f"NSE answered {r.status_code}", r.status_code)
        quarters[day] = read_results(r.content, day) | {"version": row["seq_Id"], "url": row.get("ixbrl")}
    return {"quarters": quarters, "source": "The bank's results filed with NSE"}


def _from_screener(symbol: str) -> dict:
    page = screener.bad_loans(symbol)
    if page.get("gross_bad_loans_pct") is None or not screener.is_fresh(page):
        return {}
    return {"quarters": {page["figures_to"]: {"gross": page["gross_bad_loans_pct"], "net": page["net_bad_loans_pct"]}},
            "source": "Screener.in"}


# ── reading a filing ─────────────────────────────────────────────────────────
_XBRL, _DIMENSION = "{http://www.xbrl.org/2003/instance}", "{http://xbrl.org/2006/xbrldi}"


def read_xbrl(content: bytes) -> list[dict]:
    """Every value in a filing: ``name``, ``value`` (text), ``start`` (None for a snapshot),
    ``end`` and ``about``, the parts of the company it is limited to."""
    if b"<!DOCTYPE" in content:             # filings never have one, and it can be abused
        raise net.Unavailable("NSE sent something else than a filing")
    try:
        root = ET.fromstring(content)
    except ET.ParseError as e:
        raise net.Unavailable("NSE sent an unreadable filing") from e
    periods = {}
    for c in root.iter(f"{_XBRL}context"):
        about = tuple((m.text or "").split(":")[-1] if m.tag.endswith("explicitMember") else "row"
                      for m in c.iter() if m.tag.startswith(_DIMENSION))
        end = c.findtext(f".//{_XBRL}endDate") or c.findtext(f".//{_XBRL}instant") or ""
        periods[c.get("id")] = {"start": c.findtext(f".//{_XBRL}startDate"), "end": end.strip(), "about": about}
    return [{"name": e.tag.split("}")[-1], "value": e.text.strip()} | periods[e.get("contextRef")]
            for e in root if e.get("contextRef") in periods and e.text]


def read_results(content: bytes, day: str) -> dict:
    """What matters from a bank's results for the quarter that ended on ``day``."""
    spans: dict[int, dict[str, float]] = {}
    held: dict[str, float] = {}
    for fact in read_xbrl(content):
        if fact["about"] or fact["end"] != day:
            continue
        try:
            value = float(fact["value"])
        except ValueError:
            continue
        if fact["start"] is None:
            held.setdefault(fact["name"], value)
        else:
            days = (date.fromisoformat(day) - date.fromisoformat(fact["start"])).days
            spans.setdefault(round(days / 30.4), {}).setdefault(fact["name"], value)
    if not spans:
        raise net.Unavailable(f"NSE sent a filing without results for {day}")
    months = min(spans)                     # the quarter itself, else the year so far
    told = spans[months]
    loans, assets = held.get("Advances"), held.get("Assets")
    gross, net_bad = told.get("GrossNonPerformingAssets"), told.get("NonPerformingAssets")
    lends = bool(loans and assets and loans > 0.01 * assets)
    if not gross and lends:                 # no bank gets every loan back: it was left empty
        gross = net_bad = None
    capital = told.get("CET1Ratio")
    return {
        "gross": _checked(told.get("PercentageOfGrossNpa"), gross,
                          loans + gross - net_bad if loans and None not in (gross, net_bad) else None),
        "net": _checked(told.get("PercentageOfNpa"), net_bad, loans),
        "capital": None if not capital else round(capital * 100 if capital <= 1 else capital, 2),
        "on_assets": _yearly_return(told.get("ReturnOnAssets"), told.get("ProfitLossForThePeriod"), assets, months),
        "income": {str(m): s["Income"] for m, s in spans.items() if "Income" in s},
        "profit": {str(m): s["ProfitLossForThePeriod"] for m, s in spans.items() if "ProfitLossForThePeriod" in s},
    }


def _checked(said: float | None, part: float | None, whole: float | None) -> float | None:
    """A percentage worked out from the amounts. The bank's own, more exact one is used
    when it is about the same. Without amounts there is no telling 0.37% from 37%."""
    if part is None or not whole:
        return None
    worked_out = 100 * part / whole
    if said is not None and abs(said * 100 - worked_out) <= max(0.1, 0.1 * worked_out):
        return round(said * 100, 2)
    return round(worked_out, 2)


def _yearly_return(said: float | None, profit: float | None, assets: float | None, months: int) -> float | None:
    """Profit in a year for each ₹100 the bank holds."""
    if profit is None or not assets:
        return None
    period, a_year = 100 * profit / assets, 12 / months
    if said:
        for told in (said * 100 * a_year, said * 100):     # for the period, or yearly already
            if abs(told - period * a_year) <= max(0.1, 0.25 * abs(period * a_year)):
                return round(told, 2)
    return round(period * a_year, 2)


# ── dates and growth ─────────────────────────────────────────────────────────
def _growth(now: dict, before: dict, key: str) -> float | None:
    """Against the same months a year before."""
    new, old = now.get(key) or {}, before.get(key) or {}
    months = min(set(new) & set(old), key=int, default=None)
    if months is None or old[months] <= 0:
        return None
    return round(new[months] / old[months] - 1, 4)


def _quarter_end(day: date) -> date:
    """The last day of the quarter before the one ``day`` is in."""
    return date(day.year, (day.month - 1) // 3 * 3 + 1, 1) - timedelta(days=1)


def _year_before(day: str) -> str:
    d = date.fromisoformat(day)
    return d.replace(year=d.year - 1).isoformat()
