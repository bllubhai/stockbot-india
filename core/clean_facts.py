"""
Turns raw answers about a company into figures that can be trusted and compared.

What Yahoo sends is full of traps that make a stock look cheap when it is not. Each
rule here is needed by real companies:

- Ratios are worked out here, from amounts in rupees, NSE's newest price and a checked
  share count. Yahoo's own ratios break after a split, a bonus issue or a change of
  currency: months after its bonus, LIC still showed at half its size.
- When two sources disagree and nothing settles it, the figure that makes the stock look
  *less* cheap is used.
- The same formula is used all year. Indian companies publish a balance sheet only with
  their March and September results. After the June and December results Yahoo therefore
  drops return on equity, current ratio and cash flow for nearly every company.
- What is not known is None. So is what cannot exist, such as a P/E without a profit,
  but that is not called missing: ``eps``, ``ebitda`` and ``book_value`` keep their minus
  sign, so a loss can be told apart from a gap.
- A gain that comes once, like the sale of a factory, is taken out of the profit. More than
  half of JSW Steel's profit was one in 2026: its P/E said 11, and without the gain it was 24.

Nothing in here uses the internet or the disk.
"""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta, timezone

KEYS = ("name", "sector", "industry", "market_cap", "price", "pe", "forward_pe", "pb", "peg", "ev_ebitda",
        "roe", "profit_margin", "gross_margin", "revenue_growth", "earnings_growth", "debt_equity",
        "current_ratio", "free_cash_flow", "operating_cash_flow", "total_revenue", "ebitda", "total_debt",
        "total_cash", "eps", "book_value", "shares", "dividend_yield", "beta", "target_price", "analysts",
        "high_52w", "low_52w", "currency_converted", "one_time_gain")

# What a judgement needs. The second line means nothing for banks, insurers and brokers.
_EVERYONE = ("market_cap", "pe", "pb", "roe", "profit_margin", "revenue_growth", "earnings_growth")
_COMPANIES = ("ev_ebitda", "debt_equity", "current_ratio", "free_cash_flow")

# The parts of Yahoo's answer that are read here. The rest is not worth keeping.
YAHOO_KEYS = ("longName", "shortName", "sector", "industry", "financialCurrency", "regularMarketPrice",
              "currentPrice", "marketCap", "sharesOutstanding", "impliedSharesOutstanding", "enterpriseValue",
              "trailingPE", "forwardPE", "pegRatio", "trailingEps", "bookValue", "netIncomeToCommon",
              "totalRevenue", "ebitda", "totalDebt", "totalCash", "debtToEquity", "currentRatio",
              "grossMargins", "revenueGrowth", "earningsGrowth", "earningsQuarterlyGrowth", "dividendYield",
              "targetMeanPrice", "numberOfAnalystOpinions", "fiftyTwoWeekHigh", "fiftyTwoWeekLow",
              "mostRecentQuarter", "lastSplitFactor", "lastSplitDate")

YEARLY_KINDS = ("TotalRevenue", "NetIncome", "NetIncomeCommonStockholders", "OperatingCashFlow",
                "FreeCashFlow", "CapitalExpenditure", "TotalDebt", "StockholdersEquity", "CurrentAssets",
                "CurrentLiabilities", "GrossProfit")

LATE, TOO_OLD = 200, 400                   # days since the newest quarter ended
_YEAR_OLD = 550                            # yearly accounts are used until the next ones are surely out
_SMALL_PART = 1.1                          # a demerger that took less than about a tenth of the value

# Figures that cover twelve months, and figures that are a snapshot of one day.
_OVER_A_YEAR = ("pe", "forward_pe", "peg", "ev_ebitda", "roe", "profit_margin", "gross_margin",
                "revenue_growth", "earnings_growth", "eps", "ebitda", "total_revenue",
                "free_cash_flow", "operating_cash_flow", "one_time_gain")
_ON_A_DAY = ("pb", "book_value", "debt_equity", "current_ratio", "total_debt", "total_cash")

_MONEY = {"USD": "US dollars", "EUR": "euros", "GBP": "British pounds", "JPY": "Japanese yen"}


def number(value) -> float | None:
    """A usable number, or None. Text, True/False, NaN and infinity are not numbers."""
    if value is None or isinstance(value, (bool, str)):
        return None
    value = float(value) + 0.0             # turns Yahoo's -0.0 into 0
    return value if math.isfinite(value) else None


def quarter(raw: dict) -> date | None:
    """The last day of the newest quarter in Yahoo's answer."""
    return _day(raw.get("mostRecentQuarter"))


def _day(seconds) -> date | None:
    seconds = number(seconds)
    return datetime.fromtimestamp(seconds, timezone.utc).date() if seconds else None


# ── one company ──────────────────────────────────────────────────────────────
def figures(raw: dict, asked_on: str, today: date, *, years=(), listed: dict | None = None,
            filing: dict | None = None, actions=(), rates: dict | None = None,
            page: dict | None = None, filed: dict | None = None, gains: dict | None = None) -> dict:
    """Everything known about one company: ``fields``, ``missing``, ``completeness``,
    ``notes`` (plain sentences) and ``figures_to``, the day the newest accounts run to.

    raw      Yahoo's answer of ``asked_on``. {} when Yahoo does not know the company
    years    its yearly accounts from ``year_rows()``, oldest first
    listed   NSE's daily file: {"shares", "close", "on"}
    filing   the company's own count of its shares: {"shares", "as_of"}
    actions  its splits, bonuses and demergers, as ``prices.actions()`` gives them
    rates    rupees per unit of another currency: {"USD": {"2026-09": 94.7, "now": 92.9}}
    page     ``screener.page()``, used only where Yahoo has nothing
    filed    a bank's own results from ``bank_quality.get()``. For banks Yahoo's growth is
             often wrong (81% for HDFC Bank when it was 7%)
    gains    one-time gains after tax, in the twelve months to a day: {"2026-09-30": 1.5e11}.
             ``one_time_gain`` stays None when they are not known for the newest accounts
    """
    notes: list[str] = []
    f: dict = dict.fromkeys(KEYS)
    f["name"] = raw.get("longName") or raw.get("shortName") or None
    f["sector"], f["industry"] = raw.get("sector") or None, raw.get("industry") or None
    finance = f["sector"] == "Financial Services"
    grew = _shares_grew(actions, asked_on, today)      # splits since Yahoo was asked
    split = _recent_split(raw, today)
    upto = quarter(raw)
    yahoo = _from_yahoo(raw | {"oneTimeGain": (gains or {}).get(str(upto))}, rates or {}, split, grew, notes)
    known, figures_to = _known(yahoo, upto, page or {}, today, notes)
    if filed and figures_to and filed["quarter"] >= figures_to.isoformat():
        for ours, theirs in (("revenue_growth", "income_growth"), ("earnings_growth", "profit_growth")):
            if filed.get(theirs) is not None:
                known[ours] = filed[theirs]
    last = years[-1] if years and (today - date.fromisoformat(years[-1]["on"])).days <= _YEAR_OLD else {}

    # Size and price
    shares = f["shares"] = _share_count(raw, listed, filing, actions, grew, today, notes)
    then = number(raw.get("regularMarketPrice")) or number(raw.get("currentPrice"))
    then = then / grew if then else None
    price = f["price"] = _close(listed, actions, today) or then
    worth = f["market_cap"] = price * shares if price and shares else None

    # Profit
    profit, sales = _profit(known, shares, notes), known.get("sales")
    if profit is not None and known.get("one_time") is not None and not finance:
        f["one_time_gain"] = max(known["one_time"], 0.0)       # a one-time loss is not added back
        profit -= f["one_time_gain"]
    f["total_revenue"] = sales = sales if sales and sales > 0 else None
    f["eps"] = _divide(profit, shares)
    f["pe"] = _divide(worth, profit) if profit and profit > 0 else None
    f["profit_margin"] = _divide(profit, sales)
    if f["profit_margin"] is not None and abs(f["profit_margin"]) > 3:
        f["profit_margin"] = None
        notes.append("It has hardly any sales, so its profit cannot be compared with them.")
    f["revenue_growth"], f["earnings_growth"] = known.get("revenue_growth"), known.get("earnings_growth")
    if not finance:
        f["gross_margin"] = known.get("gross_margin") or _divide(last.get("gross_profit"), last.get("revenue"))

    # What it owns and owes
    equity = _owners_money(known, last, shares, split, notes)
    healthy = equity is not None and equity > 0
    f["book_value"] = _divide(equity, shares)
    f["pb"] = _divide(worth, equity) if healthy else None
    f["roe"] = _divide(profit, equity) if healthy else None
    f["total_debt"], f["total_cash"] = known.get("debt"), known.get("cash")
    if healthy:
        f["debt_equity"] = known.get("debt_equity")
        if f["debt_equity"] is None and f["total_debt"] is not None:
            f["debt_equity"] = 100 * f["total_debt"] / equity
    if not finance:
        f["current_ratio"] = _bills_covered(known, last)
        f["free_cash_flow"], f["operating_cash_flow"] = last.get("fcf"), last.get("op_cash")
        f["ebitda"] = known.get("ebitda")
        f["ev_ebitda"] = _whole_price(worth, known)

    # What others expect, moved along with the price since Yahoo was asked
    moved = _divide(price, then) or 1
    ahead, growth, was = (number(raw.get(k)) for k in ("forwardPE", "pegRatio", "trailingPE"))
    f["forward_pe"] = ahead * moved if ahead and ahead > 0 else None
    f["peg"] = growth * f["pe"] / was if f["pe"] and growth and was else None
    experts, target = number(raw.get("numberOfAnalystOpinions")), number(raw.get("targetMeanPrice"))
    f["analysts"] = int(experts) if experts is not None else None
    if experts and target and price and 0.25 < target / grew / price < 4:
        f["target_price"] = target / grew
    paid = number(raw.get("dividendYield"))
    f["dividend_yield"] = paid if paid is not None and 0 <= paid <= 0.25 else None
    split_on = _day(raw.get("lastSplitDate"))
    if split_on is None or (today - split_on).days > 370:      # else they mix old and new prices
        for ours, theirs in (("high_52w", "fiftyTwoWeekHigh"), ("low_52w", "fiftyTwoWeekLow")):
            f[ours] = _divide(number(raw.get(theirs)), grew)
    # Yahoo's beta is close to 0 for most Indian stocks when the real one is near 1.
    f["beta"] = None
    f["currency_converted"] = bool(known.get("converted"))

    _forget_what_left(f, actions, figures_to, today, notes)
    needed = _EVERYONE + (() if finance else _COMPANIES)
    missing = [k for k in needed if f[k] is None and not _cannot_exist(k, f)]
    if not raw and not page:
        notes.append("Yahoo has no figures for this company.")
    return {"fields": f, "missing": missing, "completeness": round(100 * (1 - len(missing) / len(needed))),
            "notes": notes, "figures_to": figures_to.isoformat() if figures_to else None}


def _cannot_exist(key: str, f: dict) -> bool:
    """True when a figure is absent because of what the company is, not because of a gap."""
    if key in ("pe", "earnings_growth"):
        return f["eps"] is not None and f["eps"] <= 0
    if key == "ev_ebitda":
        return f["ebitda"] is not None and f["ebitda"] <= 0
    if key in ("pb", "roe", "debt_equity"):
        return f["book_value"] is not None and f["book_value"] <= 0
    return False


# ── amounts, all in rupees ───────────────────────────────────────────────────
def _known(yahoo: dict, upto: date | None, page: dict, today: date, notes: list[str]) -> tuple[dict, date | None]:
    """The amounts of the last twelve months and the newest balance sheet, and the day they
    run to. Screener's fill what Yahoo lacks. Figures that are too old are left out."""
    page_to = date.fromisoformat(page["figures_to"]) if page.get("figures_to") else None
    if page_to is None or (today - page_to).days > TOO_OLD:
        page, page_to = {}, None
    if upto and (today - upto).days > TOO_OLD and not page:
        notes.append(f"The newest figures are from {upto:%B %Y}. That is too long ago to judge the company by.")
        return {}, upto
    if upto and page and page_to > upto + timedelta(days=45):     # Yahoo is a quarter or more behind
        yahoo, upto = {}, None

    gaps = {k: page.get(k) for k in ("sales", "ebitda", "debt", "equity", "revenue_growth", "earnings_growth")
            if yahoo.get(k) is None}
    if yahoo.get("profit") is None and yahoo.get("eps") is None:
        gaps |= {"profit": page.get("profit"), "eps": page.get("eps")}
    if yahoo.get("each") is not None:
        gaps.pop("equity", None)
    if any(v is not None for v in gaps.values()):
        notes.append("Some figures come from Screener.in, because Yahoo did not have them.")
        upto = max(d for d in (upto, page_to) if d)
    if upto and (today - upto).days > LATE:
        notes.append(f"The newest figures are from {upto:%B %Y}. Newer ones should be out by now.")
    return yahoo | gaps, upto


def _from_yahoo(raw: dict, rates: dict, split: float, grew: float, notes: list[str]) -> dict:
    code = raw.get("financialCurrency") or "INR"
    table = rates.get(code) or {}
    rate = 1.0 if code == "INR" else table.get("now")
    if code != "INR":
        said = f"This company reports in {_MONEY.get(code, code)}"
        notes.append(f"{said}. Its amounts are shown in rupees." if rate else
                     f"{said} and the exchange rate could not be checked, so its amounts are left out.")

    def money(key: str) -> float | None:
        value = number(raw.get(key))
        return value * rate if value is not None and rate else None

    debt, ratio = money("totalDebt"), number(raw.get("debtToEquity"))
    whole, size = number(raw.get("enterpriseValue")), number(raw.get("marketCap"))

    # Growth per share is the fairer measure, because new shares thin out every owner's part.
    # But after a split Yahoo compares it with a year ago without correcting it.
    per_share, total = number(raw.get("earningsGrowth")), number(raw.get("earningsQuarterlyGrowth"))
    growth = [g for g in ((total,) if split != 1 and total is not None else (per_share, total)) if g is not None]
    upto, profit = quarter(raw), money("netIncomeToCommon")
    # The same goes for the profit per share itself. Figures per share are always in rupees.
    eps = None if split != 1 and profit is not None else number(raw.get("trailingEps"))
    return {
        "converted": code != "INR" and bool(rate),
        "profit": profit, "eps": _divide(eps, grew), "one_time": money("oneTimeGain"),
        "sales": money("totalRevenue"), "ebitda": money("ebitda"),
        "debt": debt, "cash": money("totalCash"), "debt_equity": ratio, "each": _divide(number(raw.get("bookValue")), grew),
        # What all owners have in it together, outside owners of its subsidiaries included.
        # Yahoo rounds the ratio to 0.001, so a very small one says nothing.
        "whole": debt / ratio * 100 if debt and ratio and ratio >= 0.05 else None,
        "net_debt": (whole - size) * rate if whole is not None and size and rate else None,
        "current_ratio": number(raw.get("currentRatio")) or None,
        "current_ratio_on": raw.get("currentRatioOn") or (upto.isoformat() if upto else ""),
        "gross_margin": number(raw.get("grossMargins")) or None,   # 0 is how Yahoo writes "no figure"
        "revenue_growth": _in_rupees(number(raw.get("revenueGrowth")), code, table, upto),
        "earnings_growth": _in_rupees(min(growth, default=None), code, table, upto),
    }


def _in_rupees(growth: float | None, code: str, table: dict, upto: date | None) -> float | None:
    """1% more dollars can be 10% more rupees. Compare in rupees, like everyone else."""
    if growth is None or code == "INR":
        return growth
    now, before = _average(table, upto, 3), _average(table, upto, 3, skip=12)
    return (1 + growth) * now / before - 1 if now and before else None


def _average(table: dict, upto: date | None, months: int, skip: int = 0) -> float | None:
    """Average exchange rate of the months that end with ``upto``."""
    if not upto:
        return None
    last = upto.year * 12 + upto.month - 1 - skip
    found = [table.get(f"{m // 12}-{m % 12 + 1:02d}") for m in range(last - months + 1, last + 1)]
    return sum(found) / months if all(found) else None


# ── the share count ──────────────────────────────────────────────────────────
def _shares_grew(actions, since: str, today: date) -> float:
    """Shares now for each share on ``since``. Splits and bonuses that lie ahead do not count."""
    grew = 1.0
    for a in actions:
        if a["kind"] in ("split", "bonus") and a.get("factor") and str(since)[:10] < a["ex_date"] <= today.isoformat():
            grew *= a["factor"]
    return grew


def _share_count(raw, listed, filing, actions, grew: float, today: date, notes: list[str]) -> float | None:
    """How many shares there are. Every source is wrong now and then. Yahoo forgets a bonus
    issue. NSE counts new shares late, and counts only one class when a company has two,
    which would set the whole profit against a small part of the shares."""
    counts = [number((listed or {}).get("shares")), number(raw.get("sharesOutstanding")),
              number(raw.get("impliedSharesOutstanding"))]       # NSE's, Yahoo's, Yahoo's of all classes
    if counts[0]:
        counts[0] *= _shares_grew(actions, listed["on"], today)
    counts = [counts[0], *(c * grew if c else None for c in counts[1:])]
    counts = [c for c in counts if c]
    if not counts or max(counts) / min(counts) < 1.05:
        return counts[0] if counts else None
    told = number((filing or {}).get("shares"))
    if told and (today - date.fromisoformat(filing["as_of"])).days <= LATE:
        told *= _shares_grew(actions, filing["as_of"], today)
        for count in counts:
            if abs(count / told - 1) < 0.05:
                return count
        counts.append(told)                 # new shares after a merger, say, that nobody has seen yet
    if max(counts) / min(counts) > 1.2:
        notes.append("NSE, Yahoo and the company do not agree on how many shares there are. "
                     "The highest number is used, which makes the stock look less cheap.")
    return max(counts)


def _close(listed, actions, today: date) -> float | None:
    close = number((listed or {}).get("close"))
    return close / _shares_grew(actions, listed["on"], today) if close else None


def _recent_split(raw: dict, today: date) -> float:
    """Yahoo's newest split as a number, 5.0 for "5:1", if it is recent enough to cause trouble."""
    after, _, before = str(raw.get("lastSplitFactor") or "").partition(":")
    day = _day(raw.get("lastSplitDate"))
    if not (after.isdigit() and before.isdigit() and int(before) and day and (today - day).days <= _YEAR_OLD):
        return 1.0
    return int(after) / int(before)


# ── what the company owns and owes ───────────────────────────────────────────
def _profit(known: dict, shares, notes: list[str]) -> float | None:
    """What the company earned for its shareholders in twelve months. The total and the profit
    per share do not always agree, and either can be the wrong one, so the lower one counts."""
    total = known.get("profit")
    by_share = known["eps"] * shares if known.get("eps") is not None and shares else None
    if total is None or by_share is None:
        return by_share if total is None else total
    if abs(total - by_share) > 0.25 * abs(total):
        notes.append("Two figures for its yearly profit do not agree. The lower one is used.")
    return min(total, by_share)


def _owners_money(known: dict, last: dict, shares, split: float, notes: list[str]) -> float | None:
    """The shareholders' money in the company (equity).

    Yahoo gives it per share, and after a split that figure can stay five or ten times
    too high for months. The shareholders' part can't be bigger than the whole, which is
    how that is noticed. Without debt there is no whole to compare with, so then last
    year's accounts have to do.
    """
    each, whole, before = known.get("each"), known.get("whole"), last.get("equity")
    if each is None or not shares:
        return next((x for x in (known.get("equity"), whole, before if known else None) if x is not None), None)
    own = each * shares
    if whole and own > 1.25 * whole:
        notes.append("Yahoo's figure for what the company owns does not fit its other figures, so a safer one is used.")
        return min(x for x in (whole, before) if x and x > 0)
    if not whole and split > 1 and before and before > 0 and own > 1.6 * before >= own / split:
        return own / split
    return own


def _bills_covered(known: dict, last: dict) -> float | None:
    """Money coming in within a year for each ₹1 due within a year, from the newest balance sheet."""
    in_accounts = _divide(last.get("current_assets"), last.get("current_liabilities"))
    if known.get("current_ratio") is None or (in_accounts and last["on"] > known["current_ratio_on"]):
        return in_accounts
    return known["current_ratio"]


def _whole_price(worth: float | None, known: dict) -> float | None:
    """EV/EBITDA, with the larger of two counts of the net debt. Yahoo's own includes what
    outsiders own of subsidiaries, whose profit is in EBITDA too, but it can be out of date."""
    ebitda, debt = known.get("ebitda"), known.get("debt")
    counts = [known.get("net_debt"), None if debt is None else debt - (known.get("cash") or 0)]
    counts = [c for c in counts if c is not None]
    if not worth or not ebitda or ebitda < 0 or not counts:
        return None
    return (worth + max(counts)) / ebitda


def _forget_what_left(f: dict, actions, upto: date | None, today: date, notes: list[str]) -> None:
    """After a demerger last year's profit still includes the business that left, while the
    price does not, so the stock looks wonderfully cheap. Such figures are dropped until
    they cover a full year without it."""
    for a in actions:
        if a["kind"] != "demerger" or a["ex_date"] > today.isoformat():
            continue
        if a.get("factor") is not None and a["factor"] < _SMALL_PART:
            continue
        left = date.fromisoformat(a["ex_date"])
        if upto and upto >= left + timedelta(days=360):
            continue
        for key in _OVER_A_YEAR + (_ON_A_DAY if not upto or upto < left else ()):
            f[key] = None
        notes.append(f"Part of the business became a separate company on {left.day} {left:%B %Y}. Older figures "
                     "still include it, so they are not used until a full year of new ones is out.")


# ── yearly accounts ──────────────────────────────────────────────────────────
def year_rows(body: dict, rates: dict | None = None) -> list[dict]:
    """Yahoo's yearly accounts as one row per year in rupees, oldest first."""
    currency = body.get("currency") or {}
    rows: dict[int, dict] = {}
    for day in sorted(currency):
        code, end = currency[day], date.fromisoformat(day)
        table = (rates or {}).get(code) or {}
        rate = 1.0 if code == "INR" else _average(table, end, 12) or table.get("now")
        if not rate:
            continue

        def of(kind: str) -> float | None:
            value = number((body.get(kind) or {}).get(day))
            return value * rate if value is not None else None

        profit, cash, spent = of("NetIncomeCommonStockholders"), of("OperatingCashFlow"), of("CapitalExpenditure")
        row = {"year": end.year, "on": day, "revenue": of("TotalRevenue"),
               "profit": of("NetIncome") if profit is None else profit, "op_cash": cash,
               "fcf": of("FreeCashFlow"), "debt": of("TotalDebt"), "equity": of("StockholdersEquity"),
               "current_assets": of("CurrentAssets"), "current_liabilities": of("CurrentLiabilities"),
               "gross_profit": of("GrossProfit")}
        if row["fcf"] is None and cash is not None and spent is not None:
            row["fcf"] = cash + spent       # Yahoo writes spending as a negative number
        if row["revenue"] is not None or row["profit"] is not None:
            rows[end.year] = row
    return [rows[y] for y in sorted(rows)]


def _divide(a: float | None, b: float | None) -> float | None:
    return a / b if a is not None and b else None
