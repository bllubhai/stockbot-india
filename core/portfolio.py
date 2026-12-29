"""
How much of one stock would be careful to buy, and how to split an amount over several.

Three things limit it: the money plan (``planner``), what the owner already has, and how
much of the stock is traded on a normal day, because a big part of a tiny company can't be
sold again. The answer is advice: nothing stops the owner from buying more.
"""

from __future__ import annotations

import math
import re

from core import money_profile, planner, rules, universe
from core.factors import crore, grouped, number, rupees
from core.planner import LIMITS, ON_TOP, pct_text

_DONT_BUY = "DON'T BUY"
_NOT_MORE = ("NSE_WATCHES", "CHECK_PRICE")  # answers of ``sell_rules`` that say: don't buy more of it now
_HARDLY_TRADED = 100                       # if fewer rupees than this are easy to sell, nobody trades it
_MOST_WARNINGS = 3                         # more would not be read


def suggest_amount(stock: dict, profile: dict | None, positions: list, stock_money: float | None = None) -> dict:
    """How many shares of one stock would be careful to buy now.

    ``stock``        its record from the newest update
    ``profile``      ``money_profile.load()``. Without one, a small start is suggested.
    ``positions``    what the owner has, as in ``my_stocks.overview()["positions"]``
    ``stock_money``  rupees for all shares together, when that should not come from the plan

    Returns ``shares`` and ``amount``, what buying and selling them again costs (``cost`` in
    rupees, ``cost_pct``), and in plain words ``why`` and ``warnings``. 0 shares means that
    StockBot would not buy (more of) it now. None means nobody can say, for want of a price.
    """
    price = number(stock.get("price"))
    if price is None or price <= 0:
        return {"shares": None, "amount": None, "cost": None, "cost_pct": None,
                "why": "There is no price for this stock, so StockBot can't say how many shares would fit.", "warnings": []}
    return _Case(stock, price, profile, _owned(positions), number(stock_money)).answer()


def split(picks: list, money: float, positions: list, profile: dict | None = None) -> list[dict]:
    """Cut an amount into equal parts for the best of ``picks`` (best one first): whole shares
    only, one company from each kind of business, and none from a kind the owner already has.
    With a money plan (``profile``), its limits hold here too.

    How big a part is depends on the money, not on the number of picks. When too few of them
    fit, some money stays unused instead of making the other purchases bigger.
    """
    money, order_charge = number(money) or 0, number((profile or {}).get("order_charge"))
    plan, owned = planner.plan(profile) if profile else {}, _owned(positions)
    count, part = planner.parts(money, order_charge, plan.get("max_per_stock"))
    count = min(count, (plan.get("max_stocks") or LIMITS["max_stocks"]) - len(owned))
    kinds = {mine["sector"] for mine in owned.values() if mine["sector"]}
    out: list[dict] = []
    for stock in picks:
        if len(out) >= count:
            break
        kind, price = stock.get("sector"), number(stock.get("price"))
        if stock.get("verdict") == _DONT_BUY or kind in kinds or universe.resolve(stock["symbol"]) in owned:
            continue
        shares = _whole_shares(min(part, _easy_to_sell(stock)), price)
        if shares:
            kinds.add(kind)                # an unknown kind counts as one kind too
            out.append({"symbol": stock["symbol"], "name": stock.get("name"), "sector": kind, "price": price,
                        "shares": shares, **_costs(shares * price, order_charge)})
    return out


# ── one stock ────────────────────────────────────────────────────────────────
class _Case:
    """One stock next to the money plan and what the owner already has."""

    def __init__(self, stock: dict, price: float, profile: dict | None, owned: dict, stock_money: float | None):
        self.stock, self.price, self.profile, self.owned = stock, price, profile, owned
        self.plan = planner.plan(profile) if profile else None
        self.order_charge = number((profile or {}).get("order_charge"))
        self.symbol, self.traded = universe.resolve(stock.get("symbol")), number(stock.get("turnover_cr"))
        self.mine = owned.get(self.symbol, {})
        self.here, self.everywhere = _paid_and_worth([self.mine] if self.mine else []), _paid_and_worth(owned.values())
        # What was paid or what it is worth, whichever is more: a fall does not make room for buying more.
        self.in_it, self.in_all = max(self.here), max(self.everywhere)

        # ``whole`` is for all shares together, ``part`` an equal part of that for each company,
        # and ``most`` the limit for one company.
        if stock_money is None and not self.plan:
            self.source, self.whole, self.part = "start", math.inf, LIMITS["start_without_plan"]
        else:
            self.source = "plan" if stock_money is None else "sum"
            self.whole = self.plan["stock_money"] if stock_money is None else max(0, math.floor(stock_money))
            _, self.part = planner.parts(self.whole, self.order_charge, self.plan and self.plan["max_per_stock"])
        self.most = (self.plan and self.plan["max_per_stock"]) or self.part
        # The first share may cost more than a part, as long as it stays within that limit.
        self.dear = not self.in_it and price > self.part

    def answer(self) -> dict:
        reason = self._not_more() or self._no_money()
        if reason:
            return self._none(reason)
        limits = {"part": min(self.price, self.most) if self.dear else self.part - self.in_it,
                  "whole": self.whole - self.in_all, "trading": _easy_to_sell(self.stock) - self.in_it}
        tightest = min(limits, key=limits.get)
        room = limits[tightest]
        shares = _whole_shares(room, self.price)
        reason = self._no_new_one() if shares else self._no_room(tightest, room)
        if reason:
            return self._none(reason)

        found = _costs(shares * self.price, self.order_charge)
        what = f"{grouped(shares)} {'more ' if self.in_it else ''}share{'' if shares == 1 else 's'}, about {rupees(found['amount'])}"
        if self.refused:
            return self._none(f"If you still want it, buy at most {what}.", self._about_it())
        why = self._fits(tightest, room, what)
        if not found["warnings"]:
            why += f" Buying and later selling costs about {rupees(found['cost'])} in charges{ON_TOP if self.order_charge is None else ''}."
        warnings = [*found["warnings"], *self._about_it(), *self._about_the_plan()]
        return {"shares": shares, **found, "why": self._framed(why), "warnings": warnings[:_MOST_WARNINGS]}

    @property
    def refused(self) -> bool:
        return self.stock.get("verdict") == _DONT_BUY

    def _none(self, why: str, warnings: list[str] | None = None) -> dict:
        warnings = [*(warnings or []), *self._about_the_plan()]
        return {"shares": 0, "amount": 0, "cost": None, "cost_pct": None,
                "why": self._framed(why), "warnings": warnings[:_MOST_WARNINGS]}

    def _framed(self, why: str) -> str:
        """StockBot's answer about the company goes in front, an invitation to plan at the end."""
        if self.refused:
            unknown = self.stock.get("code") == "NOT_CHECKED"
            why = f"StockBot {'has not checked this stock yet' if unknown else 'would not buy this stock now'}. {why}"
        return why if self.plan else f"{why} Fill in the Money plan to get an amount that fits you."

    # ── why this many ────────────────────────────────────────────────────────
    def _fits(self, tightest: str, room: float, what: str) -> str:
        if tightest == "whole":
            return f"{self._limit('whole')}, and {rupees(math.floor(room))} of it is left. {what}, would fit."
        have, still = self._have(self.here, "it"), " still" if self.in_it else ""
        if tightest == "trading":
            return (f"{have}{what}, would be enough. Only about {_a_day(self.traded)} of its shares are traded on a normal day, "
                    "so more could be hard to sell again.")
        if self.source == "start":
            return f"{have}{what}, would{still} be a careful amount."
        where = " your money plan" if self.source == "plan" else ""
        limit = f"at most {rupees(self.most)} in one company" if self.dear else f"about {rupees(self.part)} for each company"
        return f"{have}{what}, would{still} fit{where}: {limit}."

    def _no_room(self, tightest: str, room: float) -> str:
        """Why not even one (more) share would be careful."""
        have = self._have(self.everywhere, "shares") if tightest == "whole" else self._have(self.here, "it")
        limit, suggests = self._limit(tightest), f"StockBot suggests {'no more now' if have else 'none'}"
        if room < 1:
            return f"{have}{limit}." if self.refused else f"{have}{limit}. So {suggests}."
        obstacle = f"one share costs {_price(self.price)}" if self.price > room else "that is too little to be worth the charges"
        if self.refused and not have:      # it was said already that StockBot would not buy it
            return f"{limit}, and {obstacle}."
        obstacle = f"Only {rupees(math.floor(room))} of that is left, and {obstacle}" if have else obstacle[0].upper() + obstacle[1:]
        return f"{have}{limit}. {obstacle}{'' if self.refused else f', so {suggests}'}."

    def _limit(self, which: str) -> str:
        if which == "trading":
            easy = _easy_to_sell(self.stock)
            if not easy:
                return "Hardly anybody trades it. It could be very hard to sell again"
            return (f"Only about {_a_day(self.traded)} of its shares are traded on a normal day. More than about {rupees(math.floor(easy))} "
                    "could be hard to sell again")
        if self.source == "start":
            return f"Without a money plan, about {rupees(self.part)} in one company is a careful amount"
        there_is = "Your money plan has" if self.source == "plan" else "There is"
        if which == "whole":
            return f"{there_is} {rupees(self.whole)} for shares"
        return f"{there_is} at most {rupees(self.most)} for one company" if self.dear else f"{there_is} about {rupees(self.part)} for each company"

    @staticmethod
    def _have(money: tuple[float, float], where: str) -> str:
        """'You already have ₹2,600 in it. ', or after a fall 'You already put ₹2,250 into it. '"""
        paid, worth = money
        if paid > worth:
            return f"You already put {rupees(paid)} into {where}. "
        return f"You already have {rupees(worth)} in {where}. " if worth else ""

    def _not_more(self) -> str | None:
        """What My stocks says against buying more of a stock the owner has. The two must not disagree."""
        says, limit = self.mine.get("answer") or {}, rules.section("sell")["watch_weight_pct"]
        if says.get("answer") == "SELL" or says.get("code") in _NOT_MORE:
            return f"You own it, and StockBot says {says['answer']}: {says['headline']}"
        # My stocks has a code for its first reason only, and this one comes last there.
        if self.mine and len(self.owned) > 100 / limit and self.here[1] > self.everywhere[1] * limit / 100:
            return (f"You own it, and it is more than {limit}% of all your money in shares. One bad surprise there would hurt a lot, "
                    "so StockBot suggests no more now.")
        return None

    def _no_money(self) -> str | None:
        if self.whole:
            return None
        if self.source == "sum":
            return "There is no money for shares, so StockBot suggests none."
        return f"{self._left_out()} If something has changed, update your answers there."

    def _no_new_one(self) -> str | None:
        """The plan has a limit for companies too. Without a plan, many of them are only a warning."""
        if self.source != "plan" or self.in_it or len(self.owned) < self.plan["max_stocks"]:
            return None
        return (f"You already own {len(self.owned)} companies, and your money plan has {self.plan['max_stocks']} at most"
                f"{'' if self.refused else ', so StockBot suggests no new one now'}.")

    def _left_out(self) -> str:
        return f"Your money plan leaves out shares for now: {self.plan['why_no_shares']}."

    # ── what to watch out for ────────────────────────────────────────────────
    def _about_it(self) -> list[str]:
        """What the owner should know before buying this stock, the most useful first: the last may be cut off."""
        out, kind = [], self.stock.get("sector")
        same = [mine["name"] for mine in self.owned.values() if kind and mine["sector"] == kind]
        if self.source == "sum" and self.plan and self.plan["why_no_shares"]:
            out.append(self._left_out())
        if self.stock.get("selling") == "Hard":
            out.append("Few people trade it. In your broker app, set your own price (a limit order) when you buy or sell.")
        elif self.traded is None:
            out.append("StockBot doesn't know how much of it is traded on a normal day. Check in your broker app that there are buyers.")
        if same and not self.in_it:
            whom = universe.in_words(same) if len(same) < 3 else f"{len(same)} companies"
            out.append(f"You already own {whom} in the same kind of business ({kind}). "
                       f"A bad year there would hit {'both' if len(same) == 1 else 'them all'}.")
        if len(self.owned) >= LIMITS["max_stocks"] and not self.in_it:
            out.append(f"You already own {len(self.owned)} companies, and more are hard to keep an eye on.")
        return out

    def _about_the_plan(self) -> list[str]:
        """Signs that the amount comes from answers that are no longer true."""
        out = []
        if self.source == "plan" and self.everywhere[1] > (number(self.profile.get("now")) or 0):
            out.append("Your shares alone are worth more than all the money in your money plan. Check the amount you wrote there.")
        if money_profile.needs_review(self.profile):
            out.append("Your money plan is more than a year old. Check that your answers are still true.")
        return out


# ── small helpers ────────────────────────────────────────────────────────────
def _costs(amount: float, order_charge: float | None) -> dict:
    """The amount with what it costs to buy it and sell it again, and a warning when that is
    more than the limit."""
    cost, pct = planner.round_trip(amount, order_charge), planner.round_trip_pct(amount, order_charge)
    warnings = []
    if pct > LIMITS["max_cost_pct"]:
        warnings = [f"Charges are high for such a small purchase: about {rupees(cost)} to buy it and sell it again, "
                    f"{pct_text(pct)} of the money{ON_TOP if order_charge is None else ''}."]
    return {"amount": round(amount, 2), "cost": round(cost, 2), "cost_pct": round(pct, 2), "warnings": warnings}


def _whole_shares(room: float, price: float | None) -> int:
    """How many shares fit. None do when the charges would eat too much of so little money."""
    if not price or price <= 0 or room < LIMITS["least_per_stock"]:
        return 0
    return math.floor(room / price + 1e-9)


def _easy_to_sell(stock: dict) -> float:
    """Rupees that are only a small part of what is traded in the stock on a normal day. 0 when
    hardly anybody trades it, and without a limit when that is not known."""
    traded = number(stock.get("turnover_cr"))
    if traded is None:
        return math.inf
    easy = traded * 1e7 * LIMITS["max_of_a_days_trade_pct"] / 100
    return easy if easy >= _HARDLY_TRADED else 0


def _a_day(traded_cr: float) -> str:
    """0.0048 crore -> '₹48,000', 0.12 -> '₹12 lakh'"""
    return rupees(round(traded_cr * 1e7, -3)) if traded_cr < 0.01 else crore(traded_cr)


def _price(price: float) -> str:
    """Exact, because it is compared with a limit: '₹4,120', '₹2,250.40'"""
    whole, _, paise = f"{price:.2f}".partition(".")
    return f"₹{grouped(int(whole))}" + ("" if paise == "00" else f".{paise}")


def _owned(positions: list | None) -> dict[str, dict]:
    """What the owner has, by the symbol each stock has today."""
    from core import scan
    records, out = scan.stocks() if positions else {}, {}
    for p in positions or []:
        symbol, paid, worth = universe.resolve(p["symbol"]), number(p.get("invested")), number(p.get("value"))
        mine = out.setdefault(symbol, {"paid": 0.0, "worth": 0.0})
        mine["paid"] += paid if paid is not None else worth or 0
        mine["worth"] += worth if worth is not None else paid or 0
        mine["name"] = re.sub(r"[ ,]+(limited|ltd\.?)$", "", p.get("name") or symbol, flags=re.I)
        mine["sector"] = p.get("sector") or (records.get(symbol) or {}).get("sector")
        mine["answer"] = p.get("answer")
    return out


def _paid_and_worth(owned) -> tuple[float, float]:
    """What was paid for these stocks, and what they are worth now."""
    owned = list(owned)
    return sum(mine["paid"] for mine in owned), sum(mine["worth"] for mine in owned)
