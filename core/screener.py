"""
Reads a company's page on Screener.in, to fill gaps that Yahoo leaves.

Used for a few companies at a time, never for all of them: it is somebody's website.

A page shows either the whole group ("consolidated") or the company alone
("standalone"). Companies that stopped publishing group figures keep an old group page
for years: Colgate's ends in 2010. So the dates in the table headings decide which page
is used, not the order in which they are asked for.
"""

from __future__ import annotations

import re
from datetime import date
from urllib.parse import quote

from bs4 import BeautifulSoup

from core import net, paths

_CRORE = 1e7
_FRESH = 200                               # days: the next results are out by then
_MONTHS = {m: i for i, m in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(), 1)}


def page(symbol: str) -> dict:
    """What Screener knows about a company, with amounts in rupees. {} = no such company.

    ``figures_to`` is the end of the newest quarter it shows. The other keys, None when
    absent: profit, eps, sales, ebitda (twelve months), op_cash, fcf (last full year),
    debt, equity, revenue_growth, earnings_growth (newest quarter against the same one a
    year before), gross_bad_loans_pct, net_bad_loans_pct (lenders) and ``years``.

    Raises ``net.Blocked`` or ``net.Unavailable`` when the site did not answer. That is
    never the same as "no such company", so it must not be saved.
    """
    return _best(symbol, ("consolidated/", ""), is_fresh)


def bad_loans(symbol: str) -> dict:
    """The same, but preferring the page that shows how many loans are going bad. Lenders
    report that for the company alone."""
    return _best(symbol, ("", "consolidated/"), lambda p: is_fresh(p) and p["gross_bad_loans_pct"] is not None)


def _best(symbol: str, views, good_enough) -> dict:
    best: dict = {}
    for view in views:
        r = net.get(f"https://www.screener.in/company/{quote(paths.bare(symbol), safe='')}/{view}")
        if r.status_code == 404:
            continue
        if r.status_code != 200:
            raise net.Unavailable(f"Screener answered {r.status_code}", r.status_code)
        found = read(r.text)
        if good_enough(found):
            return found
        if (found["figures_to"] or "") > (best.get("figures_to") or ""):
            best = found
    return best


def is_fresh(found: dict) -> bool:
    to = found["figures_to"]
    return bool(to) and (paths.today_ist() - date.fromisoformat(to)).days <= _FRESH


# ── reading a page ───────────────────────────────────────────────────────────
def read(html: str) -> dict:
    """The figures on one page."""
    soup = BeautifulSoup(html, "html.parser")
    if soup.find(id="profit-loss") is None:
        raise net.Blocked("Screener sent something else than a company page")
    quarters, yearly = _table(soup, "quarters"), _table(soup, "profit-loss")
    balance, cash = _table(soup, "balance-sheet"), _table(soup, "cash-flow")
    newest = max([*quarters.dates, *yearly.dates], default=None)

    def crore(value):
        return value * _CRORE if value is not None else None

    owned = balance.newest("Equity Capital"), balance.newest("Reserves")
    return {
        "figures_to": newest,
        "profit": crore(_twelve_months(quarters, yearly, "Net Profit")),
        "eps": _twelve_months(quarters, yearly, "EPS in Rs"),
        "sales": crore(_twelve_months(quarters, yearly, "Sales", "Revenue")),
        # Sales minus running costs, before interest and wear: what others call EBITDA.
        "ebitda": crore(_twelve_months(quarters, yearly, "Operating Profit")),
        "op_cash": crore(cash.newest("Cash from Operating Activity")),
        "fcf": crore(cash.newest("Free Cash Flow")),
        "debt": crore(balance.newest("Borrowings", "Borrowing")),
        "equity": crore(sum(owned)) if None not in owned else None,
        "revenue_growth": _growth(quarters, "Sales", "Revenue"),
        "earnings_growth": _growth(quarters, "Net Profit"),
        "gross_bad_loans_pct": quarters.newest("Gross NPA %"),
        "net_bad_loans_pct": quarters.newest("Net NPA %"),
        "years": _years(yearly, balance, cash),
    }


class _Table:
    """One table: rows by name, columns by the day they end. ``ttm`` is the column for the
    last twelve months, which only the yearly profit table has."""

    def __init__(self, dates: list[str], rows: dict[str, dict[str, float]], ttm: dict[str, float]):
        self.dates, self.rows, self.ttm = dates, rows, ttm

    def row(self, *names: str) -> dict[str, float]:
        return next((self.rows[n] for n in names if self.rows.get(n)), {})

    def newest(self, *names: str) -> float | None:
        """The value in the newest column. An empty cell there is not filled from an older one."""
        return self.row(*names).get(max(self.dates)) if self.dates else None


def _table(soup, section: str) -> _Table:
    found = soup.select_one(f"#{section} table.data-table")
    if found is None:
        return _Table([], {}, {})
    heads = [" ".join(th.get_text(" ", strip=True).split()) for th in found.select("thead th")]
    days = [_month_end(h) for h in heads]
    rows: dict[str, dict[str, float]] = {}
    ttm: dict[str, float] = {}
    for tr in found.select("tbody tr"):
        cells = [td.get_text(" ", strip=True) for td in tr.find_all("td")]
        if not cells:
            continue
        name = " ".join(cells[0].replace("+", " ").split())
        for head, day, text in zip(heads[1:], days[1:], cells[1:]):
            value = _number(text)
            if value is None:
                continue
            if head.startswith("TTM"):
                ttm[name] = value
            elif day:
                rows.setdefault(name, {})[day] = value
    return _Table([d for d in days if d], rows, ttm)


def _month_end(head: str) -> str | None:
    """'Sep 2026' or 'Mar 2026 (S)' -> '2026-09-30'. A year of 11 or 15 months is left out."""
    found = re.match(r"([A-Z][a-z]{2}) (\d{4})\b(.*)", head)
    if not found or found[1] not in _MONTHS or re.search(r"\d+m", found[3]):
        return None
    month, year = _MONTHS[found[1]], int(found[2])
    after = date(year + month // 12, month % 12 + 1, 1)
    return date.fromordinal(after.toordinal() - 1).isoformat()


def _number(text: str) -> float | None:
    """'1,234', '-12.5', '14%' -> a number. Anything else, also an empty cell, is None."""
    text = text.replace(",", "").replace("₹", "").replace("%", "").strip()
    try:
        return float(text)
    except ValueError:
        return None


def _twelve_months(quarters: _Table, yearly: _Table, *names: str) -> float | None:
    """The last twelve months: the page's own column, else four quarters in a row, else the
    last full year when no newer quarter has come out since."""
    for name in names:
        if name in yearly.ttm:
            return yearly.ttm[name]
    row = quarters.row(*names)
    if quarters.dates:
        last = max(quarters.dates)
        four = [_months_before(last, back) for back in (0, 3, 6, 9)]
        if all(day in row for day in four):
            return sum(row[day] for day in four)
    if yearly.dates and max(yearly.dates) >= max(quarters.dates, default=""):
        return yearly.newest(*names)
    return None


def _growth(quarters: _Table, *names: str) -> float | None:
    """The newest quarter against the same quarter a year before, like Yahoo's. The last
    twelve months are not compared with the last year: half of those months are the same."""
    row = quarters.row(*names)
    if not quarters.dates:
        return None
    last = max(quarters.dates)
    now, before = row.get(last), row.get(_months_before(last, 12))
    return now / before - 1 if now is not None and before and before > 0 else None


def _months_before(day: str, months: int) -> str:
    d = date.fromisoformat(day)
    at = d.year * 12 + d.month - months        # months since year 0, pointing at the month after
    return date.fromordinal(date(at // 12, at % 12 + 1, 1).toordinal() - 1).isoformat()


def _years(yearly: _Table, balance: _Table, cash: _Table) -> list[dict]:
    """The last five full years, oldest first, in rupees."""
    out = []
    for day in sorted(set(yearly.dates))[-5:]:
        def of(table: _Table, *names: str) -> float | None:
            value = table.row(*names).get(day)
            return value * _CRORE if value is not None else None

        capital, reserves = of(balance, "Equity Capital"), of(balance, "Reserves")
        out.append({"year": int(day[:4]), "on": day, "revenue": of(yearly, "Sales", "Revenue"),
                    "profit": of(yearly, "Net Profit"), "op_cash": of(cash, "Cash from Operating Activity"),
                    "fcf": of(cash, "Free Cash Flow"), "debt": of(balance, "Borrowings", "Borrowing"),
                    "equity": capital + reserves if None not in (capital, reserves) else None})
    return out
