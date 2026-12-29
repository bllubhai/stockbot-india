"""
What the owner's money should do first, and how much of it may go into shares.

The order is always the same: costly loans, an emergency fund, money that is needed soon,
an index fund, and only then shares the owner picks. ``plan()`` turns the answers of
``money_profile`` into that list, with an amount and a reason for every step.

It only advises. Nothing in StockBot is locked because of a plan.
"""

from __future__ import annotations

import math
from datetime import date

from core import paths
from core.factors import grouped, number, rupees

# Careful starting rules, written down on 2026-12-28. They follow common advice for
# beginners. Nobody has proved that they are the best ones, and the page says so.
LIMITS = {
    "costly_loan_pct": 12,                 # interest a year from which a loan is paid back first
    "emergency_months": {"steady": 3, "unsteady": 6},
    # How much risk fits is the lowest of three answers: when the money is needed (the least
    # years for each level), what the owner would do after a big fall, and their income.
    "least_years": {"high": 7, "medium": 5, "low": 3, "none": 0},
    "after_a_fall": {"more": "high", "wait": "medium", "sell": "low"},
    "income": {"steady": "high", "unsteady": "medium"},
    # Where the money goes at each level, in percent. "stocks" are shares the owner picks.
    "mix_pct": {
        "high": {"safe": 0, "index": 80, "stocks": 20},
        "medium": {"safe": 30, "index": 60, "stocks": 10},
        "low": {"safe": 60, "index": 40, "stocks": 0},
        "none": {"safe": 100, "index": 0, "stocks": 0},
    },
    "max_per_stock_pct": 5,                # of all the money, in one company
    "max_stocks": 10,                      # companies
    "max_cost_pct": 1,                     # for buying and selling again, before StockBot warns
    "spare_pct": 25,                       # room in every purchase, because whole shares never use up all of it
    "least_per_stock": 1_000,              # rupees; charges eat too much of anything smaller
    "max_of_a_days_trade_pct": 2,          # of what is traded in a stock on a normal day
    "start_without_plan": 2_500,           # rupees in one company while there is no plan
}
_LEVELS = ("none", "low", "medium", "high")

# What buying shares and keeping them costs, as brokers publish it. Checked 2026-12-28.
CHARGES = {
    "stt_pct": 0.1,                        # tax, when buying and again when selling
    "exchange_pct": 0.00307,               # NSE, both times
    "sebi_pct": 0.0001,                    # the regulator, both times
    "stamp_pct": 0.015,                    # state tax, only when buying
    "gst_pct": 18,                         # on what the broker, NSE and SEBI take
    "depository": 15.34,                   # rupees for each sale, whatever its size; brokers differ a little
}
_USUAL_ORDER_CHARGE = 20                   # rupees, for a broker that takes one

_INDEX_FUND = ("A Nifty 50 index fund owns a small piece of 50 of India's biggest companies, for a tiny yearly fee. "
               "One bad company can't hurt you much.")
_MONTHLY_DEPOSIT = "a recurring deposit, which is a fixed deposit you add to every month"


# ── what buying and selling costs ────────────────────────────────────────────
def round_trip(amount: float, order_charge: float | None = 0) -> float:
    """Rupees it costs to buy shares for this amount and to sell them again at that price.
    ``order_charge`` is what the broker takes for one order. None (not known) counts as 0,
    so whoever shows the result has to say that it comes on top."""
    return _fixed(order_charge) + amount * _rate()


def round_trip_pct(amount: float, order_charge: float | None = 0) -> float:
    return 100 * round_trip(amount, order_charge) / amount


def cheap_from(order_charge: float | None = 0) -> int:
    """The smallest purchase, in full hundreds, whose charges stay within the limit."""
    return math.ceil(_fixed(order_charge) / (LIMITS["max_cost_pct"] / 100 - _rate()) / 100) * 100


def _fixed(order_charge: float | None) -> float:
    return CHARGES["depository"] + 2 * (order_charge or 0) * (1 + CHARGES["gst_pct"] / 100)


def _rate() -> float:
    c = CHARGES
    return (2 * c["stt_pct"] + c["stamp_pct"] + 2 * (c["exchange_pct"] + c["sebi_pct"]) * (1 + c["gst_pct"] / 100)) / 100


def parts(stock_money: float, order_charge: float | None = 0, max_per_stock: float | None = None) -> tuple[int, int]:
    """How many companies the money for shares is best split over, and how many full rupees each
    gets: as many as possible while every purchase stays cheap, enough of them to respect the
    most for one company, and at most ten."""
    if stock_money <= 0:
        return 0, 0
    most, cheap = max_per_stock or stock_money, cheap_from(order_charge) * (1 + LIMITS["spare_pct"] / 100)
    count = min(LIMITS["max_stocks"], max(math.ceil(stock_money / most), int(stock_money // cheap)))
    return count, math.floor(min(most, stock_money / count))


# ── the plan ─────────────────────────────────────────────────────────────────
def plan(profile: dict) -> dict:
    """The money plan for the answers of ``money_profile.load()``. Amounts are rupees.

    ``steps``           [{title, amount, why, done}], in the order to do them. The amounts add
                        up to the money there is; "Every month" is the only one on top.
    ``stock_money``     the most in all shares the owner picks, those they already own included
    ``stock_share_pct`` the same as a share of the money
    ``max_per_stock``   the most in one company; an equal part of the money for shares is often less
    ``max_stocks``      the most companies
    ``why_no_shares``   when there is no money for shares: the reason, to follow a colon
    """
    return _Plan(profile).result()


class _Plan:
    """The amounts first, then the words for them."""

    def __init__(self, profile: dict):
        self.now, self.monthly = number(profile.get("now")) or 0, number(profile.get("monthly")) or 0
        self.spend, self.saved, self.owed = profile["spend"], profile["emergency"], profile["loans"]
        self.order_charge = number(profile.get("order_charge"))
        self.months = _months_until(profile.get("when"))
        self.level, self.held_back_by = self._risk(profile)
        self.mix = LIMITS["mix_pct"][self.level]

        self.fund_months = LIMITS["emergency_months"]["steady" if profile["steady"] else "unsteady"]
        self.fund = self.spend * self.fund_months
        self.missing = max(0, self.fund - self.saved)
        self.repay = min(self.owed, self.now)
        self.put_aside = min(self.missing, self.now - self.repay)
        rest = self.now - self.repay - self.put_aside

        most = _round_down(rest * LIMITS["max_per_stock_pct"] / 100)
        self.enough = most >= LIMITS["least_per_stock"]
        self.why_no_shares = self._why_no_shares()
        self.per_stock = 0 if self.why_no_shares else most
        self.stocks = int(self.per_stock * self.mix["stocks"] / LIMITS["max_per_stock_pct"])
        self.companies, self.each = parts(self.stocks, self.order_charge, self.per_stock)
        self.safe = rest if self.level == "none" else _round_down(rest * self.mix["safe"] / 100)
        self.index = rest - self.safe - self.stocks

    def result(self) -> dict:
        steps = [self._loans_step(), self._emergency_step(), self._safe_step(), self._index_step(),
                 self._shares_step(), self._monthly_step()]
        return {
            "headline": self._headline(), "steps": [step for step in steps if step],
            "stock_money": self.stocks, "stock_share_pct": 0 if self.why_no_shares else self.mix["stocks"],
            "max_per_stock": self.per_stock, "max_stocks": self.companies,
            "warnings": self._warnings(), "why_no_shares": self.why_no_shares,
        }

    def _risk(self, profile: dict) -> tuple[str, str | None]:
        """How much risk fits, and which answer holds it back (None when none does)."""
        years = LIMITS["least_years"]
        found = {
            "time": next((level for level in reversed(_LEVELS) if self.months is None or self.months >= 12 * years[level]), "none"),
            "feel": LIMITS["after_a_fall"][profile["feel"]],
            "income": LIMITS["income"]["steady" if profile["steady"] else "unsteady"],
        }
        lowest = min(found.values(), key=_LEVELS.index)
        return lowest, None if lowest == "high" else next(answer for answer, level in found.items() if level == lowest)

    def _why_no_shares(self) -> str | None:
        """Reasons that stay come before steps that can be finished."""
        if not self.mix["stocks"]:
            if self.held_back_by == "feel":
                return "you said you would sell after a big fall, and single companies can fall more than an index fund"
            return f"you need this money {self._when()}, and shares you pick need at least {LIMITS['least_years']['medium']} years"
        if self.owed:
            return "first pay off your costly loans"
        if self.missing:
            return "first fill your emergency fund"
        if not self.enough:
            return f"with less than about {rupees(_least_money())} the charges would eat too much"
        return None

    def _when(self) -> str:
        """'in 8 months', 'in 4 years and 11 months', 'in 8 years'"""
        years, months = divmod(self.months, 12)
        if self.months < 1:
            return "now" if self._too_late else "in less than a month"
        if years < 2:
            return f"in {_many(self.months, 'month')}"
        return f"in {years} years" + (f" and {_many(months, 'month')}" if months and years < 7 else "")

    @property
    def _too_late(self) -> bool:
        return self.months is not None and self.months < 0

    # ── the steps ────────────────────────────────────────────────────────────
    def _loans_step(self) -> dict:
        if not self.owed:
            why = "You have none. Good."
        else:
            why = f"They cost you more than {LIMITS['costly_loan_pct']}% a year. Nothing you can buy earns that for sure, so this comes first."
            if 0 < self.repay < self.owed:
                why += f" That leaves {rupees(self.owed - self.repay)} to pay back."
        return _step("Pay off costly loans", self.repay, why, done=not self.owed)

    def _emergency_step(self) -> dict:
        if not self.missing:
            why = f"You have {rupees(self.saved)}. That is enough for {_many(int(self.saved // self.spend), 'month')}."
        else:
            why = (f"{rupees(self.spend)} a month for {self.fund_months} months is {rupees(self.fund)}"
                   f"{f', and you have {rupees(self.saved)}' if self.saved else ''}. ")
            if not self.put_aside:
                why += "This comes after the loans." if self.owed else "Fill it with your monthly money."
            elif self.put_aside < self.missing:
                why += f"{rupees(self.missing - self.put_aside)} is still missing after this."
            else:
                why += ("Keep it in a savings account, or a fixed deposit you can end any day. Then you never have to "
                        "sell shares at a bad moment.")
        return _step("Fill your emergency fund", self.put_aside, why, done=not self.missing)

    def _safe_step(self) -> dict | None:
        if not self.safe:
            return None
        if self._too_late:
            why = "The day you needed it has come. Keep it in a savings account until you use it or choose a new day."
        elif self.level == "none":
            why = (f"You need it {self._when()}. Shares and index funds can lose 40% and then take years to recover. "
                   + ("Keep it in a savings account." if self.months < 3 else "Use a fixed deposit that ends before you need the money."))
        elif self.held_back_by == "time":
            why = f"You need the money {self._when()}, so this part stays out of the market. Use a fixed deposit that ends before then."
        else:
            why = "Use a fixed deposit. It doesn't fall when shares fall, so a bad year is easier to sit out."
        return _step("Keep this money safe" if self.level == "none" else "Keep a part safe", self.safe, why)

    def _index_step(self) -> dict | None:
        if not self.index:
            return None
        part = "the main part" if self.index > self.now / 2 else "the rest"
        return _step(f"Put {part} in an index fund", self.index, _INDEX_FUND)

    def _shares_step(self) -> dict:
        if not self.why_no_shares:
            each = f"Split it over {self.companies} companies in different kinds of business, about {rupees(self.each)} each. "
            because = {"time": f"you need the money {self._when()}" if self.months is not None else "", "feel": "a big fall would worry you",
                       "income": "your income changes from month to month"}.get(self.held_back_by)
            size = (f"It is only {self.mix['stocks']}% of your money, because {because}." if because
                    else f"It is {self.mix['stocks']}% of your money, so a mistake doesn't hurt much.")
            return _step("Shares you pick", self.stocks, each + size)
        if self.mix["stocks"]:
            first = self.owed or self.missing
            why = "Not yet. " + ("Finish the steps above first. " if first else "")
            why += (f"Then change your answers: up to {self.mix['stocks']}% of the rest can go here." if self.enough
                    else f"With less than about {rupees(_least_money())}{' left' if first else ''} to invest, the charges would eat too much of it.")
        elif self.held_back_by == "feel":
            why = "Not for now. You said you would sell after a big fall, and single companies can fall more than an index fund."
        else:
            why = f"Not with this money. Shares you pick need at least {LIMITS['least_years']['medium']} years."
        return _step("Shares you pick", 0, why)

    def _monthly_step(self) -> dict | None:
        if not self.monthly:
            return None
        loans, fund = self.owed - self.repay, self.missing - self.put_aside
        if loans:
            why = self._paying_back(loans, fund)
        elif fund:
            why = f"Put it into the emergency fund until that is full, in {_time(math.ceil(fund / self.monthly), 'about')}."
        elif self.level == "none":
            # Banks offer recurring deposits from 6 months.
            why = f"Keep it safe too, in a savings account{f' or {_MONTHLY_DEPOSIT}' if self.months >= 6 else ''}."
        else:
            safe = self.monthly * self.mix["safe"] / 100
            why = (f"Put about {rupees(self.monthly - safe)} into an index fund and {rupees(safe)} into {_MONTHLY_DEPOSIT}." if safe
                   else "Put it into an index fund with an automatic payment. Apps call that a SIP.")
            if not self.index:             # then no step above says what an index fund is
                why += f" {_INDEX_FUND}"
            if self.mix["stocks"]:
                why += " When your money has grown, answer the questions again. Your limit for shares grows with it."
        return _step("Every month", self.monthly, why)

    def _paying_back(self, loans: float, fund: float) -> str:
        """What the monthly money does for the loans. How high their interest is was not asked, only
        that it is above a limit. So this can name the shortest time, never a sure one."""
        interest = LIMITS["costly_loan_pct"] / 100 / 12        # of what is still owed, every month
        if loans * interest >= self.monthly:
            return (f"Use it for the loans. But their interest alone is more than {rupees(loans * interest)} a month, so this can never "
                    "pay them off. Try to add more, or ask a bank to swap them for a cheaper loan.")
        months = -math.log(1 - loans * interest / self.monthly) / math.log(1 + interest) + fund / self.monthly
        return (f"Use it for the loans {'first, then for the emergency fund' if fund else 'until they are gone'}. "
                f"That takes {_time(max(1, int(months)), 'at least')}, depending on the interest.")

    # ── in words ─────────────────────────────────────────────────────────────
    def _headline(self) -> str:
        if self._too_late:
            return "The day you needed this money has come. Change your answers if you have a new plan."
        if self.owed:
            return "Pay off your costly loans first. No shares yet."
        if self.missing:
            return "Fill your emergency fund first. No shares yet."
        if self.level == "none":
            return f"Keep this money safe. You need it {self._when()}."
        if self.stocks:
            safe = "Keep a part safe, put most" if self.safe else "Put most of it"
            return f"{safe} in an index fund, and up to {rupees(self.stocks)} in shares you pick."
        if self.level == "low":
            return "A safe part and an index fund fit you best. No shares you pick for now."
        return "Start with an index fund. Shares you pick can come later."

    def _warnings(self) -> list[str]:
        if not self.stocks:
            return []
        each, cost, pct = self.each, round_trip(self.each, self.order_charge), round_trip_pct(self.each, self.order_charge)
        if pct > LIMITS["max_cost_pct"]:
            return [f"Charges are high for small purchases. Buying shares for {rupees(each)} and selling them later costs about "
                    f"{rupees(cost)}, {pct_text(pct)} of the money{ON_TOP if self.order_charge is None else ''}. "
                    + (f"With a broker that takes nothing for each order it would be about {rupees(round_trip(each))}." if self.order_charge
                       else f"From about {rupees(cheap_from())} for each purchase it is {LIMITS['max_cost_pct']}% or less.")]
        pct = round_trip_pct(each, _USUAL_ORDER_CHARGE)
        if self.order_charge is None and pct > LIMITS["max_cost_pct"]:
            return [f"Look up what your broker takes for each order. If it is ₹{_USUAL_ORDER_CHARGE}, buying shares for {rupees(each)} and "
                    f"selling them later costs {pct_text(pct)} of the money."]
        return []


ON_TOP = ", plus what your broker takes for each order"


def pct_text(pct: float) -> str:
    """3.004 -> '3%', 1.24 -> '1.2%', 24.6 -> '25%', and 1.04 -> 'just over 1%', so that a
    warning about more than 1% never seems to complain about 1%."""
    limit = LIMITS["max_cost_pct"]
    if limit < pct < limit + 0.05:
        return f"just over {limit}%"
    return f"{pct:.1f}".removesuffix(".0") + "%" if pct < 10 else f"{grouped(pct)}%"


def _step(title: str, amount: float, why: str, done: bool = False) -> dict:
    return {"title": title, "amount": amount, "why": why, "done": done}


def _least_money() -> float:
    """The money from which the most for one company is worth its charges."""
    return LIMITS["least_per_stock"] / LIMITS["max_per_stock_pct"] * 100


def _months_until(day: str | None) -> int | None:
    """Full months from today to a day, below 0 once it has passed. None without a day:
    the money is only meant to grow."""
    if not day:
        return None
    then, today = date.fromisoformat(day), paths.today_ist()
    return (then.year - today.year) * 12 + then.month - today.month - (then.day < today.day)


def _round_down(amount: float) -> int:
    """To full 50 rupees: 'at most ₹2,250' is easier to follow than 'at most ₹2,278.35'."""
    return int(amount // 50) * 50


def _time(months: int, about: str) -> str:
    """'about 14 months', 'more than 4 years'"""
    return f"{about} {_many(months, 'month')}" if months <= 36 else f"more than {(months - 1) // 12} years"


def _many(n: int, one: str) -> str:
    return f"{n} {one}{'' if n == 1 else 's'}"
