"""
Roughly how much tax a sale of shares would cost, so that it comes as no surprise later.

The rules are for a private person in India who sells shares on the stock exchange. What
counts is how long each share was owned: more than 12 months is "long-term", and taxed less.

- The shares that were bought first are sold first. That is how the tax office counts.
- Bonus shares cost nothing and are only owned from the day they arrived, so soon after a
  bonus the tax can be higher than the gain on the page suggests.
- A short-term loss lowers any gain, a long-term loss only a long-term gain.

Left out, because StockBot cannot know it: other gains and losses of that year, a very high
income, and the special rule for shares bought before February 2018. So every amount is
"about", and only for tax years whose rates are in the table.
"""

from __future__ import annotations

import calendar
from datetime import date, timedelta

from core import paths

# Tax year (April to March) -> rates in percent. Look them up again after every Budget.
_RATES = {
    "2026-27": {"short": 20.0, "long": 12.5, "long_free": 125_000, "cess": 4.0, "checked_on": "2026-12-27"},
}


def estimate(lots: list[dict], price: float, qty: float | None = None, on: str | None = None) -> dict:
    """The tax if ``qty`` of these shares (all, when it is left out) are sold at ``price`` on a day
    (today, when it is left out). ``lots`` are purchases as ``holdings.lots()`` gives them.

    ``days_to_long_term`` counts to the day on which the next shares with a gain become long-term,
    None when there are none. ``tax_if_waited`` is the tax on that day, if the price stays the same.
    A tax is None when the rates of its year are not known. That is an answer, not an error, so
    that My stocks still opens on the first of April. ``note`` says it in one sentence.
    """
    day = date.fromisoformat(str(on)[:10]) if on else paths.today_ist()
    if _split_since(lots, day):
        return _unknown("The shares were split after that day, so StockBot can't work out the tax of this sale.")
    sold = _first_bought(lots, qty, day)
    short, long = _gains(sold, price, day)
    result = {"short_gain": short, "long_gain": long, "tax_now": _tax(short, long, day), "days_to_long_term": None,
              "tax_if_waited": None, "note": None, "as_of": (_RATES.get(_year(day)) or {}).get("checked_on")}
    waiting = [_long_from(since) for _, cost, since in sold if price > cost and _long_from(since) > day]
    if waiting:
        then = min(waiting)
        result |= {"days_to_long_term": (then - day).days, "tax_if_waited": _tax(*_gains(sold, price, then), then)}
    return result | {"note": _note(result, day, sold=qty is not None)}


def _unknown(note: str) -> dict:
    return {"short_gain": None, "long_gain": None, "tax_now": None, "days_to_long_term": None, "tax_if_waited": None,
            "note": note, "as_of": None}


def _first_bought(lots: list[dict], qty: float | None, day: date) -> list[tuple[float, float, date]]:
    """(shares, what one cost, owned since) for the shares that would be sold, the oldest first."""
    parts = []
    for lot in lots:
        shares = lot.get("shares") or [{"qty": lot["qty"], "cost": lot["qty"] * lot["price"], "since": lot["on"]}]
        parts += [(s["qty"], s["cost"] / s["qty"], date.fromisoformat(s["since"])) for s in shares if s["qty"]]
    parts = sorted((p for p in parts if p[2] <= day), key=lambda p: p[2])
    left, sold = float("inf") if qty is None else qty, []
    for have, cost, since in parts:
        if left > 0:
            sold.append((min(have, left), cost, since))
            left -= have
    return sold


def _split_since(lots: list[dict], day: date) -> bool:
    """A sale typed in late, from before a split, is counted in other shares than the purchases."""
    from core import prices
    symbols = {lot["symbol"] for lot in lots if lot.get("symbol")} if day < paths.today_ist() else ()
    return any(prices.split_factor(symbol, day.isoformat()) != 1 for symbol in symbols)


def _gains(sold: list[tuple[float, float, date]], price: float, day: date) -> tuple[float, float]:
    """Short-term and long-term gain. A loss is below 0."""
    gains = {False: 0.0, True: 0.0}
    for qty, cost, since in sold:
        gains[_long_from(since) <= day] += qty * (price - cost)
    return gains[False], gains[True]


def _long_from(since: date) -> date:
    """The first day on which a share was owned for *more* than 12 months."""
    last = calendar.monthrange(since.year + 1, since.month)[1]          # 29 February has no birthday next year
    return since.replace(year=since.year + 1, day=min(since.day, last)) + timedelta(days=1)


def _year(day: date) -> str:
    """The tax year of a day: '2026-27' runs from 1 April 2026 to 31 March 2027."""
    start = day.year - (day.month < 4)
    return f"{start}-{(start + 1) % 100:02d}"


def _tax(short: float, long: float, day: date) -> float | None:
    rates = _RATES.get(_year(day))
    if rates is None:
        return None
    if short < 0:
        short, long = 0.0, long + short
    owed = max(short, 0) * rates["short"] + max(long - rates["long_free"], 0) * rates["long"]
    return round(owed / 100 * (1 + rates["cess"] / 100), 2)


def _note(result: dict, day: date, sold: bool) -> str:
    from core.factors import grouped
    gain, tax = result["short_gain"] + result["long_gain"], result["tax_now"]
    if tax is None:
        return f"StockBot does not know the tax rates of {_year(day)}, so it can't say how much tax you would pay."
    if tax >= 1:
        return f"{'Keep' if sold else 'If you sell all of it now, keep'} about ₹{grouped(tax)} aside for tax."
    if gain < 0:
        return (f"You {'sold' if sold else 'would sell'} at a loss, so there is no tax. The loss can lower the tax on other gains, if you "
                "file your tax return in time.")
    return f"No tax to pay, if your long-term gains of this tax year stay under ₹{grouped(_RATES[_year(day)]['long_free'])}."
