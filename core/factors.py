"""
The owner's seven checks on a company, each worth 0 to 100.

Three of them decide BUY or DON'T BUY (``core/decide.py`` ranks them): Fundamentals,
Financial Health and Valuation. The other four are only there to be read.

The rule that keeps the scores honest: a fact that is missing earns nothing *and*
costs nothing. Each score is the points earned out of the best possible points for
the facts that exist, so a company with a gap in its data is not marked down for it.
With fewer than half of the facts there is no score at all.

Every reason carries its points, so a page can tell good from bad without guessing
from the words. Reason texts have no final full stop, so several can be joined.
"""

from __future__ import annotations

import math
import re

import numpy as np

USED = ("Fundamentals", "Financial Health", "Valuation")

FLAT = 0.005                               # growth within half a percent is "about the same"
SMALLEST_CUSHION = 8                       # what the Reserve Bank asks of the kind of capital banks file (CET1)
OVERSOLD, OVERBOUGHT = 35, 70
_YEAR = 252                                # trading days

_BROAD = {"financial conglomerates", "asset management", "capital markets", "shell companies"}
_BORROWS_LIKE_A_LENDER = 200               # debt, as a percentage of the owners' money
_TRADES_GOODS = 0.02                       # a broker or fund house keeps far more of its income

# The original checklist's opinions about sectors. Nothing here is measured.
_LIKED_SECTORS = ("technology", "financial services", "energy", "industrials", "healthcare")
_DISLIKED_SECTORS = ("real estate", "utilities")
_INVENTIVE = ("tech", "pharma", "biotech", "software", "semiconductor")
_EASY_TO_GROW = ("software", "internet", "platform", "cloud", "digital")
_THEMES = ("renewable", "infrastructure", "defense", "financial", "consumer")


# ── small helpers, also used by decide.py ────────────────────────────────────
def number(value) -> float | None:
    """A usable number, or None. NaN, infinity, text and True/False are not numbers."""
    if value is None or isinstance(value, (bool, np.bool_)):
        return None
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def grouped(value: float) -> str:
    """1234567 -> '12,34,567', the way amounts are written in India."""
    digits = f"{abs(value):.0f}"
    head, tail = digits[:-3], digits[-3:]
    head = re.sub(r"(?<=\d)(?=(\d\d)+$)", ",", head)
    return ("-" if value < 0 else "") + (f"{head},{tail}" if head else tail)


def rupees(value: float) -> str:
    """'₹1.60', '₹8.5', '₹24', '₹1,29,041': only as exact as a person needs."""
    size = abs(value)
    if size < 2:
        return f"₹{value:.2f}"
    return f"₹{value:.1f}".removesuffix(".0") if size < 10 else f"₹{grouped(value)}"


def crore(value: float) -> str:
    """An amount given in crore: '₹12 lakh', '₹2.4 crore', '₹5,200 crore', '₹17.2 lakh crore'."""
    if value < 0.0095:
        return "less than ₹1 lakh"
    if value < 1:
        return f"₹{value * 100:.0f} lakh"
    if value < 10:
        return f"₹{value:.1f}".removesuffix(".0") + " crore"
    if value < 1e5:
        return f"₹{grouped(value)} crore"
    return f"₹{value / 1e5:.1f} lakh crore"


def percent(value: float) -> str:
    """A size without its sign: 0.4 -> '0.4%', 23.6 -> '24%'."""
    size = abs(value)
    return f"{size:.1f}%" if size < 0.95 else f"{size:.0f}%"


def _of_100(fraction: float) -> str:
    """How many rupees of every 100: 0.043 -> '₹4.3', 0.21 -> '₹21'."""
    size = abs(fraction) * 100
    return f"₹{size:.1f}".removesuffix(".0") if size < 10 else f"₹{grouped(size)}"


# ── what kind of business is it? ─────────────────────────────────────────────
def kind(fields: dict | None) -> str:
    """"company", "bank", "lender", "insurer" or "finance" (brokers, exchanges, fund houses).

    A lender's debt is its raw material, so it can't be judged like a factory's debt.
    A financial group that has borrowed twice its owners' money is treated as a lender
    too, whatever it calls itself. And one that keeps less than ₹2 of every ₹100 it takes in
    buys and sells goods: Yahoo calls Ausom, a gold trader, a broker.
    """
    fields = fields or {}
    sector, industry, name = (str(fields.get(k) or "").lower() for k in ("sector", "industry", "name"))
    if industry.startswith("banks"):
        return "bank"
    if "insurance" in industry and "broker" not in industry:
        return "insurer"
    if industry in ("credit services", "mortgage finance"):
        return "lender"
    if sector and "financial" not in sector:
        return "company"
    words = set(re.findall(r"[a-z]+", name))
    if not industry or industry in _BROAD:
        if "bank" in words:
            return "bank"
        if words & {"insurance", "assurance"}:
            return "insurer"
        if words & {"finance", "fincorp", "microfinance", "microfin"}:
            return "lender"
    if not sector:
        return "company"
    if (number(fields.get("debt_equity")) or 0) >= _BORROWS_LIKE_A_LENDER:
        return "lender"
    margin = number(fields.get("profit_margin"))
    return "company" if margin is not None and 0 < margin < _TRADES_GOODS else "finance"


# ── keeping score ────────────────────────────────────────────────────────────
class _Card:
    """Collects one check's points. A missing fact is listed, never scored."""

    def __init__(self):
        self.points = self.best = 0.0
        self.have = self.total = 0
        self.reasons: list[dict] = []
        self.missing: list[str] = []

    def fact(self, points: float, best: float, text: str) -> None:
        self.have += 1
        self.total += 1
        self.points += points
        self.best += best
        self.reasons.append({"text": text, "points": points, "best": best})

    def lacks(self, name: str) -> None:
        self.total += 1
        self.missing.append(name)

    def of_profit(self, name: str, points: float, best: float, text: str, doubtful: bool) -> None:
        """A fact that rests on the profit. When part of that profit did not come from the
        business, full marks can't be believed, so the fact counts as missing. Anything less
        does count: without that part it would be worse still."""
        if doubtful and points == best:
            self.lacks(name)
        else:
            self.fact(points, best, text)

    def note(self, text: str) -> None:
        """Worth knowing, but worth no points and not one of the counted facts."""
        self.reasons.append({"text": text, "points": 0, "best": 0})

    def result(self, used: bool) -> dict:
        enough = self.best > 0 and self.have * 2 >= self.total
        return {"score": round(max(0.0, self.points) / self.best * 100, 1) if enough else None,
                "used": used, "reasons": self.reasons, "missing": self.missing,
                "have": self.have, "total": self.total}


def score_all(fields: dict | None, hist=None, bank: dict | None = None) -> dict[str, dict]:
    """All seven checks. ``fields`` come from ``fundamentals``, ``hist`` from
    ``prices.history`` and ``bank`` from ``bank_quality`` (only banks have it)."""
    fields = fields or {}
    business = kind(fields)
    prices = _prices(hist)
    cards = {
        "Fundamentals": _fundamentals(fields, business),
        "Competitive": _competitive(fields, business, prices),
        "Macro": _macro(fields),
        "Sentiment/Tech": _mood(prices),
        "Financial Health": _health(fields, business, bank),
        "Valuation": _valuation(fields, business),
        "Future Potential": _future(fields),
    }
    return {name: card.result(name in USED) for name, card in cards.items()}


def loses_money(fields: dict) -> bool | None:
    """True for a company that makes a loss, None when nobody knows."""
    eps, margin = number(fields.get("eps")), number(fields.get("profit_margin"))
    if eps is not None:
        return eps < 0
    return margin < 0 if margin else None  # a margin of exactly 0 is Yahoo's way of saying "no figure"


def one_time_gain(fields: dict) -> float:
    """The gain that was taken out of the profit, in ₹ crore: from a sale, a forgiven debt or
    investments that rose. 0 when there was none, when it is not known, or when it was less
    than a tenth of the profit."""
    gain, eps, shares = (number(fields.get(k)) or 0 for k in ("one_time_gain", "eps", "shares"))
    return gain / 1e7 if gain > 0 and gain >= 0.1 * (gain + eps * shares) else 0


def side_profit(fields: dict) -> bool:
    """True when the profit is bigger than what the business itself earned.

    EBITDA is counted before interest, tax and wear, so an ordinary profit is always
    smaller. When it is not, most of the profit came from somewhere else: land that was
    sold, a debt that was forgiven, interest on a pile of cash. The P/E of such a year
    looks wonderfully cheap and says nothing about the next one.
    """
    margin, sales, eps, shares = (number(fields.get(k)) for k in ("profit_margin", "total_revenue", "eps", "shares"))
    earned = number(fields.get("ebitda"))
    profit = margin * sales if margin and sales else eps * shares if eps and shares else None
    return kind(fields) == "company" and None not in (profit, earned) and profit > max(earned, 0)


def owes_more_than_it_owns(fields: dict) -> bool:
    book, debt = number(fields.get("book_value")), number(fields.get("debt_equity"))
    return (book is not None and book < 0) or (debt is not None and debt < 0)


# ── the three checks that decide ─────────────────────────────────────────────
def _fundamentals(f: dict, business: str) -> _Card:
    """Is it growing, and does it keep some of what it sells?"""
    card = _Card()
    income = "sales" if business == "company" else "income"
    other, gain = side_profit(f), one_time_gain(f)
    _growth(card, "Sales growth", income, number(f.get("revenue_growth")),
            [(0.20, 20), (0.10, 12)], small=5, falling=-10)
    _growth(card, "Profit growth", "profit", number(f.get("earnings_growth")),
            [(0.25, 20), (0.10, 10)], small=3, falling=-15, doubtful=other or gain > 0)

    margin, loss = number(f.get("profit_margin")), loses_money(f)
    if margin == 0 or (margin is not None and margin >= 1):
        margin = None                      # 0 means "no figure", 100% or more did not come from sales
    if margin is None and loss:
        card.fact(-10, 15, "It is losing money")
    elif margin is None:
        card.lacks("Profit margin")
    elif margin < 0:
        card.fact(-10, 15, f"Loses {_of_100(margin)} on every ₹100 of {income}")
    else:
        points = 15 if margin > 0.20 else 8 if margin > 0.10 else 3
        card.of_profit("Profit margin", points, 15,
                       f"Keeps {'only ' if points == 3 else ''}{_of_100(margin)} of every ₹100 of {income} as profit"
                       f"{'. That is a lot' if points == 15 else ''}", doubtful=other)

    if business == "company":              # banks and brokers move their customers' cash
        _spare_cash(card, f, loss)
    if gain:
        card.note(f"{crore(gain)} of its profit did not come from its business, but from a sale, investments or the like. "
                  "It is left out here")
    if other:
        card.note("Its profit is bigger than what its business earned, so a large part of it is other income or a "
                  "one-time gain. That may not come again, so a good profit does not count here")
    return card


def _growth(card: _Card, name: str, what: str, growth: float | None, steps, small: float, falling: float,
            doubtful: bool = False) -> None:
    """The newest quarter against the same quarter a year before. It says so, because the
    profit of a whole year can fall while that of one quarter is four times as high."""
    best = steps[0][1]
    if growth is None:
        card.lacks(name)
        return
    was = "they were" if what == "sales" else "it was"
    it = f"Last quarter's {what} {was.split()[1]}"
    if abs(growth) <= FLAT:
        points, text = 0, f"{it} about the same as a year before"
    elif growth <= -1:
        points, text = falling, f"{it} zero or less, and a year before {was} not"
    elif growth < 0:
        points, text = falling, f"{it} {percent(max(growth, -0.99) * 100)} lower than a year before"
    else:
        points = next((p for above, p in steps if growth > above), small)
        if growth >= 1:
            times = grouped(1 + growth) if growth >= 9 else f"{1 + growth:.1f}".removesuffix(".0")
            text = f"{it} {times} times what {was} a year before"
        else:
            text = (f"{it} {'only ' if points == small else ''}{percent(growth * 100)} higher than a year before"
                    f"{'. That is fast' if points == best else ''}")
    card.of_profit(name, points, best, text, doubtful)


def _spare_cash(card: _Card, f: dict, loss: bool | None) -> None:
    cash, sales = number(f.get("free_cash_flow")), number(f.get("total_revenue"))
    if not cash or (sales and cash > sales):
        # Exactly 0 is "no figure" too, and more cash than sales did not come from sales.
        card.lacks("Spare cash after all spending")
    elif cash < 0 and loss is False and not side_profit(f):
        card.fact(-10, 15, "It reports a profit, but more cash went out than came in")
    elif cash < 0:
        card.fact(-5, 15, "More cash went out than came in")
    elif not sales or sales < 0:
        card.fact(2, 15, "Some cash is left after all spending")
    elif cash / sales > 0.15:
        card.fact(15, 15, f"{_of_100(cash / sales)} of every ₹100 of sales is left in cash after all spending. That is a lot")
    elif cash / sales > 0.05:
        card.fact(8, 15, f"{_of_100(cash / sales)} of every ₹100 of sales is left in cash after all spending")
    else:
        card.fact(3, 15, f"Only {_of_100(cash / sales)} of every ₹100 of sales is left in cash after all spending")


def _health(f: dict, business: str, bank: dict | None) -> _Card:
    """Could it survive a bad year, and does the owners' money work hard?"""
    card = _Card()
    buried = owes_more_than_it_owns(f)
    if business == "company":
        _debt(card, f, buried)
        _bills(card, number(f.get("current_ratio")))
    elif business in ("bank", "lender"):
        _loans(card, bank)

    earned = number(f.get("roe"))
    eps, book = number(f.get("eps")), number(f.get("book_value"))
    if earned is None and eps is not None and book and book > 0:
        earned = eps / book
    if buried:
        if business != "company":
            card.fact(-10, 15, "It owes more than everything it owns")
    elif earned is None:
        card.lacks("Yearly profit on the owners' money")
    elif earned < 0:
        card.fact(-10, 15, f"Lost {_of_100(earned)} in a year for every ₹100 of owners' money")
    else:
        points = 15 if earned > 0.20 else 8 if earned > 0.10 else 0
        card.of_profit("Yearly profit on the owners' money", points, 15,
                       f"Earns {'' if points else 'only '}{_of_100(earned)} a year for every ₹100 of owners' money"
                       f"{'. That is excellent' if points == 15 else ''}", doubtful=side_profit(f))
    return card


def _debt(card: _Card, f: dict, buried: bool) -> None:
    debt = number(f.get("debt_equity"))
    if debt is None and number(f.get("total_debt")) == 0:
        debt = 0.0
    if buried:
        card.fact(-10, 20, "It owes more than everything it owns")
    elif debt is None:
        card.lacks("Debt")
    elif debt < 1:
        card.fact(20, 20, "It has almost no debt" if debt else "It has no debt")
    elif debt < 30:
        card.fact(20, 20, f"Very little debt: {rupees(debt)} borrowed for every ₹100 of owners' money")
    elif debt < 100:
        card.fact(10, 20, f"Moderate debt: {rupees(debt)} borrowed for every ₹100 of owners' money")
    elif debt < 200:
        card.fact(3, 20, f"A lot of debt: {rupees(debt)} borrowed for every ₹100 of owners' money")
    else:
        card.fact(-10, 20, f"Heavy debt: {rupees(debt)} borrowed for every ₹100 of owners' money")


def _bills(card: _Card, ratio: float | None) -> None:
    if ratio is None or ratio <= 0:
        card.lacks("Money for bills due within a year")
    elif ratio > 10:
        card.fact(15, 15, "Has more than ten times the money it needs for bills due within a year")
    elif ratio > 2:
        card.fact(15, 15, f"Has {rupees(ratio)} in hand or coming in for every ₹1 it must pay within a year")
    elif ratio > 1:
        card.fact(8, 15, f"Has {rupees(ratio)} in hand or coming in for every ₹1 it must pay within a year")
    else:
        card.fact(-5, 15, f"Has only {rupees(ratio)} in hand or coming in for every ₹1 it must pay within a year")


def loans_checked(bank: dict | None) -> bool:
    """True when the filing says how many loans are going bad."""
    return any(number((bank or {}).get(k)) is not None for k in ("gross_bad_loans_pct", "net_bad_loans_pct"))


def _loans(card: _Card, bank: dict | None) -> None:
    """How well a bank's loans are paid back. Without its NSE filing these facts are not
    counted against the total: ``decide`` refuses to say BUY for such a bank anyway."""
    if not loans_checked(bank):
        card.missing.append("Loans that are not paid back")
        return
    bad, net = number(bank.get("gross_bad_loans_pct")), number(bank.get("net_bad_loans_pct"))
    own, made = number(bank.get("capital_pct")), number(bank.get("return_on_assets_pct"))
    if bad is None:
        card.lacks("Loans that are not paid back")
    else:
        points = 20 if bad < 2 else 12 if bad < 4 else 3 if bad < 6 else -10
        card.fact(points, 20, f"{'Only ' if points == 20 else ''}₹{bad:.1f} of every ₹100 it lent is not being paid back")
    if net is None:
        card.lacks("Bad loans it has no money set aside for")
    else:
        points = 10 if net < 0.5 else 6 if net < 1 else 2 if net < 2 else -10
        card.fact(points, 10, f"It has not yet set money aside for ₹{net:.1f} of every ₹100 it lent")
    if own is None:
        card.lacks("Its safety cushion")
    else:
        points = 15 if own >= 17 else 8 if own >= 14 else 3 if own >= SMALLEST_CUSHION else -10
        card.fact(points, 15, f"Its safety cushion is ₹{own:.1f} for every ₹100 of risky loans. Banks need at least ₹{SMALLEST_CUSHION}")
    if made is None:
        card.lacks("Yearly profit on everything it holds")
    else:
        points = 15 if made >= 1.5 else 10 if made >= 1 else 4 if made >= 0.5 else 0 if made >= 0 else -10
        card.fact(points, 15, f"{'Earns' if made >= 0 else 'Lost'} ₹{abs(made):.1f} a year on every ₹100 it holds")


def _valuation(f: dict, business: str) -> _Card:
    """What do you get for the price?"""
    card = _Card()
    loss, other = loses_money(f), side_profit(f)
    price, eps = number(f.get("price")), number(f.get("eps"))
    pe = number(f.get("pe"))
    if pe is None and price and eps and eps > 0:
        pe = price / eps
    if loss or eps == 0:
        card.fact(-5, 25, "It makes no profit, so there is nothing to justify the price yet")
    elif pe is None or pe <= 0:
        card.lacks("Price compared with profit")
    else:
        points, word = ((25, "cheap") if pe < 15 else (18, "a normal price") if pe < 25
                        else (8, "a high price, so it has to keep growing") if pe < 45 else (-5, "very expensive"))
        card.of_profit("Price compared with profit", points, 25,
                       f"You pay {rupees(pe)} for each ₹1 of yearly profit. That is {word}", doubtful=other)

    peg = number(f.get("peg"))             # nobody forecasts most small companies, and Yahoo has it for them too
    if loss or eps == 0:
        pass                               # no profit, so no price-to-growth figure can exist
    elif peg is None or peg == 0:
        card.lacks("Price compared with growth")
    elif peg < 0:
        card.fact(0, 20, "Its profit is shrinking, so growth does not justify the price")
    else:
        points, word = (20, "low") if peg < 1 else (10, "fair") if peg < 2 else (0, "high")
        card.of_profit("Price compared with growth", points, 20, f"The price is {word} for how fast its profit grows", doubtful=other)

    pb = number(f.get("pb"))
    if owes_more_than_it_owns(f):
        card.fact(-5, 15, "It owes more than it owns, so nothing would be left for shareholders if it closed")
    elif pb is None or pb <= 0:
        card.lacks("Price compared with what it owns")
    else:
        points = 15 if pb < 2 else 8 if pb < 5 else 0 if pb <= 10 else -5
        word = {15: "That is low", 8: "That is normal", 0: "That is high", -5: "That is very high"}[points]
        if pb < 1:
            word = "That is less than its value in the books"
        card.fact(points, 15, f"You pay {rupees(pb)} for each ₹1 it owns after debts. {word}")

    if business == "company":
        _takeover(card, number(f.get("ev_ebitda")), number(f.get("ebitda")))
    return card


def _takeover(card: _Card, years: float | None, operating_profit: float | None) -> None:
    """EV/EBITDA: the price of the whole company, debts included, in years of operating profit."""
    if operating_profit is not None and operating_profit < 0:
        return                             # already counted as a loss, and the ratio has no meaning
    if years is None or years == 0 or (years < 0 and operating_profit is None):
        card.lacks("Price of the whole company compared with its operating profit")
    elif years < 0:
        card.fact(20, 20, "It holds more cash than the whole company costs. That is cheap")
    else:
        points = 20 if years < 8 else 12 if years < 15 else 5 if years < 25 else -5
        word = {20: "That is cheap", 12: "That is reasonable", 5: "That is a lot", -5: "That is very expensive"}[points]
        time = "less than 1 year" if years < 0.95 else "1 year" if years < 1.5 else f"{years:.0f} years"
        card.fact(points, 20, f"Buying the whole company, debts included, costs {time} of its operating profit. {word}")


# ── the four checks that are only there to be read ───────────────────────────
def _competitive(f: dict, business: str, prices: dict | None) -> _Card:
    """How big and steady is it? Yahoo's beta is left out: for Indian stocks it is often
    close to 0 when the real figure is near 1. The stock's own daily moves replace it."""
    card = _Card()
    worth = number(f.get("market_cap"))
    if not worth or worth < 0:
        card.lacks("Size")
    else:
        points, word = ((15, "One of India's largest companies") if worth > 1e12
                        else (10, "A big, established company") if worth > 2e11 else (5, "Not one of the big companies"))
        card.fact(points, 15, f"{word}: worth {crore(worth / 1e7)}")

    if business == "company":
        gross = number(f.get("gross_margin"))
        if not gross:
            card.lacks("Money left after making the product")
        else:
            points = 15 if gross > 0.50 else 8 if gross > 0.30 else 3 if gross > 0.10 else 0
            tail = ". That shows it can set its prices" if points == 15 else ""
            card.fact(points, 15, f"{_of_100(gross)} of every ₹100 of sales is left after making the product{tail}"
                      if gross > 0 else "It sells for less than it costs to make")

    swing = (prices or {}).get("daily_swing")
    if swing is None:
        card.lacks("How much the price jumps around")
    else:
        points, word = (10, "calm") if swing < 1.8 else (5, "normal") if swing < 2.8 else (-5, "jumpy")
        card.fact(points, 10, f"Its price moves about {swing:.1f}% on a normal day. That is {word}")
    return card


def _macro(f: dict) -> _Card:
    card = _Card()
    sector = str(f.get("sector") or "")
    if not sector:
        card.lacks("Sector")
        return card
    if any(s in sector.lower() for s in _LIKED_SECTORS):
        points, view = 25, "The original checklist likes this sector"
    elif any(s in sector.lower() for s in _DISLIKED_SECTORS):
        points, view = 10, "The original checklist is careful with this sector"
    else:
        points, view = 15, "The original checklist has no view on this sector"
    card.fact(points, 25, f"{view} ({sector}). That is a fixed opinion, not something measured")
    return card


def _future(f: dict) -> _Card:
    card = _Card()
    sector, industry = str(f.get("sector") or "").lower(), str(f.get("industry") or "").lower()
    if sector or industry:
        both = f"{sector} {industry}"
        is_software = "software" in industry   # Yahoo's "Software - Infrastructure" builds no roads
        points = 10
        points += 20 * any(k in both for k in _INVENTIVE)
        points += 15 * any(k in industry for k in _EASY_TO_GROW)
        points += 10 * any(k in both for k in _THEMES if not (is_software and k == "infrastructure"))
        view = "likes" if points > 10 else "has no view on"
        card.fact(points, 55, f"The original checklist {view} its line of business "
                              f"({f.get('industry') or f.get('sector')}). That is a fixed opinion, not something measured")
    else:
        card.lacks("Line of business")

    price, target, experts = (number(f.get(k)) for k in ("price", "target_price", "analysts"))
    if not price or not target or price < 0 or target < 0 or experts == 0:
        card.lacks("What experts expect")
        return card
    ahead = target / price - 1
    points = 15 if ahead > 0.30 else 8 if ahead > 0.10 else 0 if ahead >= 0 else -10
    who = f"{experts:.0f} experts expect" if experts and experts > 1 else "1 expert expects" if experts else "Experts expect"
    way = "about today's price" if abs(ahead) < 0.005 else f"{percent(ahead * 100)} {'above' if ahead > 0 else 'below'} today's price"
    card.fact(points, 15, f"{who} {rupees(target)} in a year, {way}. Such forecasts are often wrong")
    return card


# ── price moves ──────────────────────────────────────────────────────────────
def _prices(hist) -> dict | None:
    """What the price did lately. A day without a price is left out, never read as a fall."""
    if hist is None or len(hist) == 0 or "Close" not in hist:
        return None
    from core.technical_analysis import rsi

    traded = hist[hist["Close"].notna() & (hist["Close"] > 0)]
    close = traded["Close"].to_numpy(dtype=float)
    if len(close) < 2:
        return None
    volume = traded["Volume"].to_numpy(dtype=float) if "Volume" in traded else np.full(len(close), np.nan)
    moves = np.diff(np.log(close[-_YEAR:]))
    usual = np.nanmean(volume[-21:-1]) if len(close) >= 21 and np.isfinite(volume[-21:-1]).any() else None
    year = close[-_YEAR:]
    return {
        "last": close[-1], "change": close[-1] / close[-2] - 1,
        "rsi": number(rsi(traded["Close"]).iloc[-1]) if len(close) >= 30 else None,
        "average_50": close[-50:].mean() if len(close) >= 50 else None,
        "average_200": close[-200:].mean() if len(close) >= 200 else None,
        "busy": number(volume[-1] / usual) if usual else None,
        "place": (close[-1] - year.min()) / (year.max() - year.min()) if len(close) >= 60 and year.max() > year.min() else None,
        # The average move is about 0.8 of the standard deviation.
        "daily_swing": 80 * moves.std(ddof=1) if len(moves) >= 60 else None,
    }


def _mood(p: dict | None) -> _Card:
    """How buyers feel right now. Fallen prices are paid for only once, and only while the
    longer trend is still up: a falling stock must not look better the more it falls."""
    card = _Card()
    p = p or {}
    trend_is_up = p.get("average_200") is not None and p["last"] > p["average_200"]

    strength = p.get("rsi")
    dip = strength is not None and strength < OVERSOLD
    if strength is None:
        card.lacks("Buying strength")
    elif dip and trend_is_up:
        card.fact(25, 25, f"Sold heavily lately, while the longer trend is still up (strength {strength:.0f} of 100)")
    elif dip:
        card.fact(0, 25, f"Sold heavily lately, and there is no upward trend behind it (strength {strength:.0f} of 100)")
    elif strength > OVERBOUGHT:
        card.fact(-5, 25, f"Bought very heavily lately, so a pause is common (strength {strength:.0f} of 100)")
    else:
        points = 20 if strength <= 60 else 10
        card.fact(points, 25, f"Buying and selling are {'in balance' if points == 20 else 'tilted towards buying'} (strength {strength:.0f} of 100)")

    if p.get("average_50") is None:
        card.lacks("Average price of the last 50 days")
    elif p["last"] > p["average_50"]:
        card.fact(10, 10, "The price is above its average of the last 50 trading days")
    else:
        card.fact(-5, 10, "The price is below its average of the last 50 trading days")

    if p.get("busy") is None:
        card.lacks("Trading volume")
    elif p["busy"] <= 1.5 or abs(p["change"]) <= 0.001:
        card.fact(0, 10, "Nothing unusual in how many shares changed hands on the last day")
    elif p["change"] > 0:
        card.fact(10, 10, f"The price rose on the last day with {p['busy']:.1f} times the usual trading")
    else:
        card.fact(-10, 10, f"The price fell on the last day with {p['busy']:.1f} times the usual trading")

    if p.get("place") is None:
        card.lacks("Place within the year's price range")
    elif p["place"] < 0.30 and trend_is_up and not dip:
        card.fact(10, 10, "Close to its lowest price of the last year, while the longer trend is up")
    elif p["place"] < 0.30:
        card.fact(0, 10, "Close to its lowest price of the last year")
    elif p["place"] > 0.85:
        card.fact(-5, 10, "Close to its highest price of the last year")
    else:
        card.fact(0, 10, "In the middle of its price range of the last year")
    return card
