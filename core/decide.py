"""
BUY or DON'T BUY, with the reasons.

A stock is judged on three things, each a rank from 0 to 100:

    company   how good the business is, among similar companies
    price     what you get for your money, among similar companies
    trend     how steadily the price has risen, among all stocks

Only a stock whose average of the three is among the best 5 in every 100, that is weak
in none of them and that nothing speaks against, is a BUY. Every number of that rule
is in ``core/rules.json``.

``judge()`` is a pure function. It downloads nothing and does not look at the clock: the
newest price date in the rows is "today". News, filings, expert forecasts, the sector
and the size of a company are shown beside the answer and never change it.
"""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from datetime import date

import numpy as np
import pandas as pd

from core import factors, rules
from core.factors import crore, number, percent

BUY, DONT_BUY = "BUY", "DON'T BUY"

# What speaks against a stock, the most important first.
CODES = ("RED_FLAG", "NOT_TRADING", "TOO_NEW", "NO_DATA", "LENDER", "WEAK", "LONG_TERM", "FALLING",
         "EXPENSIVE", "PLEDGE", "NOT_BEST")

_YEAR, _MONTH = 252, 21                    # trading days
_LONG_AVERAGE = 200
_FEWEST_MOVES = 60                         # daily moves needed before their size means anything
_UNUSUAL = 2                               # times the usual profit from which it may not last
_PARTS = ("company", "price", "trend")
_PEERS = {"bank": "banks", "lender": "lenders", "insurer": "insurers"}


# ── what the price did ───────────────────────────────────────────────────────
def trend_inputs(close_panel: pd.DataFrame) -> pd.DataFrame:
    """Per stock, from a table of closing prices (a row per trading day, a column per
    stock, blank where it did not trade). Percentages are percent numbers.

    ``ret_6m`` and ``ret_12m`` compare the newest price with the first of the last 126 and
    252 trading days. ``vol`` is how much the price swings in a year, measured over the
    last 252 days. ``sessions`` counts trading days since the stock's first price in the
    table, also the ones it was not traded on. What cannot be known is blank, never 0.
    """
    prices = close_panel[~close_panel.index.duplicated(keep="last")].sort_index()
    paid = prices.to_numpy(dtype=float, na_value=np.nan)
    paid = np.where(paid > 0, paid, np.nan)
    days, stocks = paid.shape
    traded = ~np.isnan(paid)
    known = _carry_forward(paid)           # on a day without trades the old price still stands
    sessions = np.where(traded.any(axis=0), days - traded.argmax(axis=0), 0) if days else np.zeros(stocks, int)

    def change(window: int) -> np.ndarray:
        if days < window:
            return np.full(stocks, np.nan)
        return np.where(sessions >= window, (known[-1] / known[-window] - 1) * 100, np.nan)

    empty = np.full(stocks, np.nan)
    high = low = fall = swing = empty
    if days:
        year = paid[-_YEAR:]
        with np.errstate(invalid="ignore"):
            high, low = np.fmax.reduce(year, axis=0), np.fmin.reduce(year, axis=0)
            top = np.fmax.accumulate(known[-_YEAR:], axis=0)
            fall = np.fmin.reduce(known[-_YEAR:] / top - 1, axis=0) * 100
        swing = _swing(paid, known)
    above, below_for = _against_average(known, sessions)
    return pd.DataFrame({
        "ret_1m": change(_MONTH + 1), "ret_6m": change(rules.section("buy")["min_sessions"]), "ret_12m": change(_YEAR),
        "vol": swing,
        "above_200dma": pd.array(above, dtype="boolean"), "days_below_200dma": pd.array(below_for, dtype="Int64"),
        "sessions": sessions, "high_52w": high, "low_52w": low, "worst_fall_1y": fall,
    }, index=prices.columns).round(3)


def _carry_forward(paid: np.ndarray) -> np.ndarray:
    row = np.where(np.isnan(paid), 0, np.arange(len(paid))[:, None])
    return np.take_along_axis(paid, np.maximum.accumulate(row, axis=0), axis=0) if len(paid) else paid


def _swing(paid: np.ndarray, known: np.ndarray) -> np.ndarray:
    """Yearly volatility in percent. Days without a trade are skipped: counting them as
    calm days would make a stock that hardly trades look like a steady one."""
    out = np.full(paid.shape[1], np.nan)
    moves = np.log(paid[1:] / known[:-1])[-(_YEAR - 1):]
    enough = (~np.isnan(moves)).sum(axis=0) >= _FEWEST_MOVES
    if enough.any():
        out[enough] = np.nanstd(moves[:, enough], axis=0, ddof=1) * math.sqrt(_YEAR) * 100
    return out


def _against_average(known: np.ndarray, sessions: np.ndarray) -> tuple[list, list]:
    """Is the price above its average of 200 days, and if not, for how many days in a row?"""
    days, stocks = known.shape
    above, below_for = [None] * stocks, [None] * stocks
    if days < _LONG_AVERAGE:
        return above, below_for
    total = np.cumsum(np.vstack([np.zeros(stocks), np.nan_to_num(known)]), axis=0)
    average = (total[_LONG_AVERAGE:] - total[:-_LONG_AVERAGE]) / _LONG_AVERAGE
    # A hair of tolerance, so that a price that never moves is not "below" itself.
    under = known[_LONG_AVERAGE - 1:] < average * (1 - 1e-9)
    for i in np.flatnonzero(sessions >= _LONG_AVERAGE):
        column = under[-(sessions[i] - _LONG_AVERAGE + 1):, i][::-1]
        above[i] = not column[0]
        below_for[i] = int(len(column) if column.all() else column.argmin())
    return above, below_for


def size(market_cap_cr: float | None) -> str | None:
    """"Big", "Medium", "Small" or "Tiny", from the company's worth in ₹ crore."""
    return _step(market_cap_cr, "size_cr")


def selling(turnover_cr: float | None) -> str | None:
    """How easily it can be sold: "Easy", "OK" or "Hard", from what is traded on a normal
    day in ₹ crore."""
    return _step(turnover_cr, "selling_cr_a_day")


def _step(value, section: str) -> str | None:
    value = number(value)
    if value is None or value < 0:
        return None
    steps = sorted(rules.section(section).items(), key=lambda step: -step[1])
    return next(name for name, at_least in steps if value >= at_least)


# ── the answer ───────────────────────────────────────────────────────────────
def judge(rows: list[dict]) -> list[dict]:
    """Every stock record with its answer added, in the same order. The records passed in
    are not changed. Ranks compare the rows with each other, so pass the whole market.

    Added: pillars, rank, verdict, code, headline, why, risks, blockers, flip, careful.
    """
    rule = rules.section("buy")
    kinds = [row.get("kind") or factors.kind(row.get("fields")) for row in rows]
    parts = {
        "company": _ranks_among_peers([_company_score(row) for row in rows], kinds),
        "price": _ranks_among_peers([_score(row, "Valuation") for row in rows], kinds),
        "trend": _trend_ranks(rows),
    }
    average = [None if None in three else sum(three) / 3 for three in zip(*parts.values())]
    # Rounded to what is shown and saved, so that anyone can check an answer by its record.
    ranks = {part: [_rounded(r) for r in found] for part, found in {**parts, "rank": _ranks(average)}.items()}
    today = max((day for day in (_day(row.get("price_date")) for row in rows) if day), default=None)

    judged = []
    for i, row in enumerate(rows):
        case = _Case(row, kinds[i], {part: ranks[part][i] for part in (*_PARTS, "rank")}, today, rule)
        judged.append({**row, **case.answer()})
    return judged


def _score(row: dict, name: str) -> float | None:
    return number(((row.get("factors") or {}).get(name) or {}).get("score"))


def _company_score(row: dict) -> float | None:
    growth, health = _score(row, "Fundamentals"), _score(row, "Financial Health")
    return None if growth is None or health is None else (growth + health) / 2


def _ranks(values: list) -> list:
    """For each value, how many of 100 it beats. Equal values share a rank, and each counts
    as half beaten: a lone company is in the middle, and the best of three is not "100"."""
    known = sorted(round(v, 6) for v in values if v is not None)
    out = []
    for v in values:
        if v is None:
            out.append(None)
            continue
        lower = bisect_left(known, round(v, 6))
        same = bisect_right(known, round(v, 6)) - lower
        out.append(100 * (lower + same / 2) / len(known))
    return out


def _ranks_among_peers(values: list, kinds: list[str]) -> list:
    """Banks are compared with banks, lenders with lenders, insurers with insurers, and all
    other companies with each other."""
    out = [None] * len(values)
    groups = [kind if kind in _PEERS else "company" for kind in kinds]
    for group in set(groups):
        at = [i for i, g in enumerate(groups) if g == group]
        for i, rank in zip(at, _ranks([values[i] for i in at])):
            out[i] = rank
    return out


def _trend_ranks(rows: list[dict]) -> list:
    """Return for each unit of swing, over 6 and 12 months, ranked among all stocks."""
    def steadiness(row, key):
        gained, swing = number(row.get(key)), number(row.get("vol"))
        return None if gained is None or not swing or swing < 0 else gained / swing

    half = _ranks([steadiness(row, "ret_6m") for row in rows])
    year = _ranks([steadiness(row, "ret_12m") if (number(row.get("sessions")) or 0) >= _YEAR else None for row in rows])
    return [h if y is None or h is None else (h + y) / 2 for h, y in zip(half, year)]


def _rounded(value: float | None) -> float | None:
    return None if value is None else round(value, 1)


def _day(value) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


# ── one stock ────────────────────────────────────────────────────────────────
class _Case:
    """One stock's facts and ranks, and what follows from them."""

    def __init__(self, row: dict, kind: str, ranks: dict, today: date | None, rule: dict):
        self.row, self.kind, self.ranks, self.today, self.rule = row, kind, ranks, today, rule
        self.fields = row.get("fields") or {}
        self.peers = _PEERS.get(kind, "similar companies")
        # By the calendar: Screener's table for ABB goes from 2012 straight to 2024.
        years = sorted((y for y in row.get("years") or [] if y.get("year")), key=lambda y: y["year"])
        self.years = [y for y in years if y["year"] > years[-1]["year"] - rule["years_looked_at"]]
        self.half, self.year = number(row.get("ret_6m")), number(row.get("ret_12m"))
        self.reasons = {
            "company": self._reasons("Fundamentals") + self._reasons("Financial Health"),
            "price": self._reasons("Valuation"),
        }

    def answer(self) -> dict:
        self.blockers = self._blockers()
        self.pillars = {part: self._pillar(part) for part in _PARTS}
        self.code = self.blockers[0]["code"] if self.blockers else "OK"
        company = self.ranks["company"]
        return {
            "pillars": self.pillars, "rank": self.ranks["rank"],
            "verdict": DONT_BUY if self.blockers else BUY, "code": self.code,
            "headline": self._headline(), "why": self._why(), "risks": self._risks(),
            "blockers": self.blockers, "flip": self._flip(),
            "careful": company is not None and company <= rules.section("careful")["company_at_or_below"],
        }

    # facts in a handy form
    def get(self, key: str) -> float | None:
        return number(self.row.get(key))

    def field(self, key: str) -> float | None:
        return number(self.fields.get(key))

    def _reasons(self, name: str) -> list[dict]:
        return ((self.row.get("factors") or {}).get(name) or {}).get("reasons") or []

    def _bad_years(self, key: str) -> list[int]:
        return [y["year"] for y in self.years if (number(y.get(key)) or 0) < 0]

    @property
    def loss_years(self) -> list[int]:
        return self._bad_years("profit")

    @property
    def cash_burn_years(self) -> list[int]:
        """Only ordinary companies: a bank or broker that lends more "burns cash" by growing."""
        return self._bad_years("op_cash") if self.kind == "company" else []

    @property
    def pledged(self) -> float | None:
        return number((self.row.get("pledge") or {}).get("pledged_pct"))

    # ── what speaks against it ───────────────────────────────────────────────
    def _blockers(self) -> list[dict]:
        found: list[tuple[str, str]] = []
        found += [("RED_FLAG", flag.get("text") or "NSE has a warning on this stock.") for flag in self._warnings()]
        found += [("NOT_TRADING", text) for text in self._not_trading()]
        found += [("TOO_NEW", text) for text in self._too_new()]
        found += [("NO_DATA", text) for text in self._no_data()]
        found += [("LENDER", text) for text in self._lender()]
        if self._below("company", "min_company"):
            found.append(("WEAK", f"As a business it beats only {_floor(self.ranks['company'])} of 100 {self.peers}. "
                                  f"It should beat at least {self.rule['min_company']}."))
        found += [("LONG_TERM", text) for text in self._long_term()]
        if self._below("trend", "min_trend"):
            found.append(("FALLING", self._falling()))
        if self._below("price", "min_price"):
            found.append(("EXPENSIVE", f"You get less for your money than at most {self.peers}: as a deal it beats only "
                                       f"{_floor(self.ranks['price'])} of 100. It should beat at least {self.rule['min_price']}."))
        if self.pledged is not None and self.pledged > self.rule["max_pledged_pct"]:
            found.append(("PLEDGE", f"The main owners (promoters) have pledged or locked up {self.pledged:.0f}% of their shares, "
                                    "usually for loans. If they can't repay, those shares can be sold and the price can crash."))
        if not found and self.ranks["rank"] < self.rule["min_rank"]:
            found.append(("NOT_BEST", f"{_ahead(self.ranks['rank'])} of 100 stocks look better. "
                                      f"StockBot only says BUY for the best {100 - self.rule['min_rank']} of 100."))
        return [{"code": code, "text": text} for code, text in found]

    def _below(self, part: str, limit: str) -> bool:
        return self.ranks[part] is not None and self.ranks[part] < self.rule[limit]

    def _warnings(self) -> list[dict]:
        return [f for f in self.row.get("flags") or [] if f.get("level") == "block"]

    def _not_trading(self) -> list[str]:
        if self.get("price") is None:
            return ["There is no price for it, so it can't be judged or bought."]
        out = []
        traded_on, today = _day(self.row.get("price_date")), self.row.get("traded_today")
        if today is None:
            today = traded_on == self.today
        if not today:
            last = f" Its last price is from {_written(traded_on)}." if traded_on and traded_on != self.today else ""
            out.append(f"Nobody traded it on the last trading day.{last}")
        days, needed, window = self.get("traded_126"), self.rule["min_traded_of_126"], self.rule["min_sessions"]
        if days is not None and days < needed and (self.get("sessions") or 0) >= window:
            out.append(f"It was traded on only {days:.0f} of the last {window} trading days, so you may not find a buyer "
                       "when you want to sell.")
        return out

    def _too_new(self) -> list[str]:
        days, needed = self.get("sessions") or 0, self.rule["min_sessions"]
        if days >= needed:
            return []
        return [f"It has only {days:.0f} trading days of prices. StockBot needs {needed}, about six months, to see a trend."]

    def _no_data(self) -> list[str]:
        out = []
        if self.row.get("flags") is None or self.row.get("flags_checked") is False:
            out.append("StockBot could not check NSE's watch lists, so it can't rule out a warning on this stock.")
        read_on, known = _day(self.row.get("facts_date")), self.get("completeness")
        old = (self.today - read_on).days if read_on and self.today else 0
        if read_on is None:
            out.append("StockBot has no facts about this company yet.")
        elif known is None or known < self.rule["min_completeness"]:
            out += [note for note in self.row.get("notes") or [] if "not used" in note or "too long ago" in note][:1] \
                or [f"Only {known or 0:.0f}% of the facts StockBot needs could be found."]
        elif old > self.rule["max_facts_age_days"]:
            out.append(f"The facts about this company are {old} days old. They may no longer be true.")
        if read_on is not None:
            for part, what in (("company", "how good the business is"), ("price", "if the price is fair")):
                if self.ranks[part] is None:
                    out.append(f"Too many facts are missing to say {what}{self._missing(part)}.")
        if self.ranks["trend"] is None and not self._too_new():
            out.append("Its price trend could not be worked out.")
        return out

    def _missing(self, part: str) -> str:
        names = ("Fundamentals", "Financial Health") if part == "company" else ("Valuation",)
        gone = [m for n in names for m in ((self.row.get("factors") or {}).get(n) or {}).get("missing") or []]
        return f" ({', '.join(g[0].lower() + g[1:] for g in gone[:3])})" if gone else ""

    def _lender(self) -> list[str]:
        if self.kind == "insurer":
            return ["It is an insurance company. Its accounts need checks that StockBot can't do."]
        if self.kind in ("bank", "lender") and not factors.loans_checked(self.row.get("bank")):
            return ["It lives from lending money, and StockBot could not check how many of its loans are not being paid back."]
        return []

    def _long_term(self) -> list[str]:
        out, count = [], len(self.years)
        if len(self.loss_years) > self.rule["max_loss_years"]:
            out.append(f"It lost money in {len(self.loss_years)} of the last {count} years ({_listed(self.loss_years)}).")
        if len(self.cash_burn_years) > self.rule["max_cash_burn_years"]:
            out.append(f"Its everyday business used up more cash than it brought in, in {len(self.cash_burn_years)} "
                       f"of the last {count} years ({_listed(self.cash_burn_years)}).")
        return out

    def _falling(self) -> str:
        beats = f"beats only {_floor(self.ranks['trend'])} of 100 stocks. It should beat at least {self.rule['min_trend']}."
        if self.half < 0:
            return f"{self._moved()} Its price trend {beats}"
        return f"{self._moved()} But measured against how much it swings, its price trend {beats}"

    # ── the three parts ──────────────────────────────────────────────────────
    def _pillar(self, part: str) -> dict:
        rank = self.ranks[part]
        good, bad = self._trend_facts() if part == "trend" else self._facts(part)
        return {"rank": rank, "label": self._label(part, rank), "good": good, "bad": bad}

    def _label(self, part: str, rank: float | None) -> str:
        if rank is None:
            return "Not known"
        if part == "company":
            return "Strong" if rank >= 70 else "OK" if rank >= 40 else "Weak"
        if part == "price":
            return "Cheap" if rank >= 70 else "Fair" if rank >= 40 else "A bit pricey" if rank >= 25 else "Expensive"
        # The rank compares with other stocks. When all of them fall, the best one still
        # did not "rise", so the word has to fit what the price really did.
        if rank >= 70:
            return "Rising" if self.half > 0 else "Holding up"
        if rank >= 40:
            return "Steady" if self.half > -10 else "Slipping"
        return "Falling" if self.half < 0 or (self.year or 0) < 0 else "Slow"

    def _facts(self, part: str) -> tuple[list[str], list[str]]:
        """What earned points and what did not, the weightiest first."""
        found = self.reasons[part]
        good = sorted((r for r in found if r["points"] > 0 and r["points"] * 2 >= r.get("best", 0)), key=lambda r: -r["points"])
        bad = sorted((r for r in found if r["points"] <= 0), key=lambda r: r["points"])
        good, bad = [_sentence(r["text"]) for r in good], [_sentence(r["text"]) for r in bad]
        if part == "company" and self.years:
            known = [y for y in self.years if number(y.get("profit")) is not None]
            if len(known) >= 3 and not self.loss_years:
                good.insert(1, f"It made a profit in each of the last {len(known)} years.")
            elif self.loss_years:
                bad.insert(0, f"It lost money in {_listed(self.loss_years)}.")
        return good, bad

    def _trend_facts(self) -> tuple[list[str], list[str]]:
        good, bad = [], []
        if self.half is not None:
            (good if self.half > 0 else bad).append(self._moved())
        below = self.get("days_below_200dma")
        if below:
            bad.append(f"{self._under_average()}.")
        elif below == 0:
            good.append("The price is above its average of the last 200 trading days.")
        if self._restless():
            bad.append(self._restless())
        return good, bad

    def _moved(self) -> str:
        """'Up 14% in 6 months and 31% in 12 months.'"""
        def way(change):
            return f"{'up' if change > 0 else 'down'} {percent(change)}"

        def over(change, months):
            return f"about the same as {months} months ago" if abs(change) < 0.5 else f"{way(change)} in {months} months"

        if self.year is None:
            text = over(self.half, 6)
        elif min(abs(self.half), abs(self.year)) >= 0.5 and (self.half > 0) == (self.year > 0):
            text = f"{way(self.half)} in 6 months and {percent(self.year)} in 12 months"
        else:
            text = f"{over(self.half, 6)}, and {over(self.year, 12)}"
        return f"The price is {text}."

    def _under_average(self) -> str:
        """How long it is under its 200-day average. That average only exists from the 200th
        saved day on, so when it was under it on all of them, nobody knows since when."""
        below = self.get("days_below_200dma")
        least = "at least " if below > (self.get("sessions") or 0) - _LONG_AVERAGE else ""
        return f"The price has been below its average of the last 200 trading days for {least}{_days(below)}"

    def _restless(self) -> str | None:
        swing = self.get("vol")
        if swing is None or swing < 60:
            return None
        return f"Its price jumps around a lot: about {0.8 * swing / math.sqrt(_YEAR):.0f}% up or down on a normal day."

    # ── in words ─────────────────────────────────────────────────────────────
    def _headline(self) -> str:
        if self.code == "OK":
            business = "Strong business" if self.ranks["company"] >= 70 else "Decent business"
            price = {"Cheap": "at a low price", "Fair": "at a fair price"}.get(self.pillars["price"]["label"], "at a slightly high price")
            trend = {"Rising": "and the price is rising", "Holding up": "and the price is holding up better than most",
                     "Slipping": "and the price has slipped less than most"}.get(self.pillars["trend"]["label"], "and the price is steady")
            first = "Read the warning first. " if self.row.get("serious") else ""
            return f"{first}{business} {price}, {trend}."
        return getattr(self, f"_say_{self.code.lower()}")()

    def _say_red_flag(self) -> str:
        code = str(self._warnings()[0].get("code"))
        if code.startswith("ASM"):
            return "NSE is watching this stock closely because of unusual price moves."
        return {"IBC": "The company is, or was until recently, in court because it can't pay its debts.",
                "GSM": "NSE has put this stock on its strictest watch list.",
                "BZ": "The company broke NSE's rules, and trading in it is restricted.",
                }.get(code, "NSE has a warning on this stock.")

    def _say_not_trading(self) -> str:
        if self.get("price") is None:
            return "There is no price for this stock."
        if self.row.get("traded_today") is False or _day(self.row.get("price_date")) != self.today:
            return "Nobody traded this stock on the last trading day."
        return "This stock is hardly traded, so selling it again could be hard."

    def _say_too_new(self) -> str:
        return f"Too new to judge: it has only {self.get('sessions') or 0:.0f} trading days of prices."

    def _say_no_data(self) -> str:
        if "watch lists" in self.blockers[0]["text"]:
            return "StockBot could not check NSE's watch lists."
        return "There are not enough facts to judge this stock."

    def _say_lender(self) -> str:
        return "StockBot can't judge insurance companies." if self.kind == "insurer" else "StockBot can't check how many of its loans go bad."

    def _say_weak(self) -> str:
        return f"A weaker business than most {self.peers}."

    def _say_long_term(self) -> str:
        bad = len(self.loss_years)
        if bad > self.rule["max_loss_years"]:
            return f"It lost money in {bad} of the last {len(self.years)} years."
        return f"Its business used up cash in {len(self.cash_burn_years)} of the last {len(self.years)} years."

    def _say_falling(self) -> str:
        if self.half < 0:
            return "Its price has been falling."
        return "Its price is lower than a year ago." if (self.year or 0) < 0 else "Its price trend is weaker than most."

    def _say_expensive(self) -> str:
        if factors.loses_money(self.fields):
            return "It makes no profit, and the price does not make up for that."
        return "A strong business, but the price is too high." if self.ranks["company"] >= 70 else "The price is too high for what you get."

    def _say_pledge(self) -> str:
        return f"Its main owners have pledged or locked up {self.pledged:.0f}% of their shares."

    def _say_not_best(self) -> str:
        best = 100 - self.rule["min_rank"]
        return (f"Good, but not one of the best {best} in every 100 stocks." if self.ranks["rank"] >= 80
                else "Nothing stands out as bad, but many stocks look better.")

    def _why(self) -> list[str]:
        """The best points: one from each part, the strongest part first, then more of them."""
        parts = sorted(_PARTS, key=lambda p: -(self.ranks[p] if self.ranks[p] is not None else -1))
        good = [self.pillars[p]["good"] for p in parts]
        return [facts[i] for i in range(3) for facts in good if len(facts) > i][:3]

    def _flip(self) -> str:
        """What would change the answer. For a BUY it completes "DON'T BUY if ..."."""
        rule, ranks = self.rule, self.ranks
        if self.code == "OK":
            slack = {"company": ranks["company"] - rule["min_company"], "price": ranks["price"] - rule["min_price"],
                     "trend": ranks["trend"] - rule["min_trend"]}
            part = min(slack, key=slack.get)
            what = {"company": f"its business falls below {rule['min_company']} of 100 {self.peers}",
                    "price": f"its price becomes a worse deal than {100 - rule['min_price']} of 100 {self.peers}",
                    "trend": f"its price trend falls below {rule['min_trend']} of 100 stocks"}[part]
            return (f"It drops out of the best {100 - rule['min_rank']} in 100 (it beats {_floor(ranks['rank'])} now), {what} "
                    f"(it beats {_floor(ranks[part])} now), or NSE puts it on a watch list.")
        text = getattr(self, f"_flip_{self.code.lower()}")()
        others = len({b["code"] for b in self.blockers}) - 1
        if others:
            text += f" The other {'reason' if others == 1 else f'{others} reasons'} above would have to go too."
        return text

    def _flip_red_flag(self) -> str:
        return "NSE takes it off the list. Then StockBot looks at it again."

    def _flip_not_trading(self) -> str:
        days, needed, window = self.get("traded_126"), self.rule["min_traded_of_126"], self.rule["min_sessions"]
        now = f" (now {days:.0f})" if days is not None else ""
        return f"People trade it again: on the newest day, and on at least {needed} of the last {window} trading days{now}."

    def _flip_too_new(self) -> str:
        left = self.rule["min_sessions"] - (self.get("sessions") or 0)
        months = round(left / _MONTH)
        about = "less than a month" if left < 15 else "about a month" if months <= 1 else f"about {months} months"
        return f"Time. After {_days(left).replace('trading days', 'more trading days')} ({about}) StockBot can judge it."

    def _flip_no_data(self) -> str:
        if "watch lists" in self.blockers[0]["text"]:
            return "NSE's watch lists can be read again. Update StockBot when your internet works."
        return "StockBot finds newer and more complete facts about the company."

    def _flip_lender(self) -> str:
        if self.kind == "insurer":
            return "Nothing for now. Insurers need a different kind of check."
        return "StockBot can read in the company's own filing how many of its loans are not paid back."

    def _flip_weak(self) -> str:
        # Not the first "bad" sentence: that can be about past losses, which are not in the rank.
        bad = [r for r in self.reasons["company"] if r["points"] <= 0 and r.get("best")]
        weight = f" What pulls it down most: {_inside(min(bad, key=lambda r: r['points'])['text'])}." if bad else ""
        return (f"Its business gets better than at least {self.rule['min_company']} of 100 {self.peers} "
                f"(now {_floor(self.ranks['company'])}).{weight}")

    def _flip_long_term(self) -> str:
        key, allowed = ("profit", self.rule["max_loss_years"]) if len(self.loss_years) > self.rule["max_loss_years"] \
            else ("op_cash", self.rule["max_cash_burn_years"])
        bad = [(number(y.get(key)) or 0) < 0 for y in self.years]
        window = self.rule["years_looked_at"]
        good_years = next(n for n in range(1, window + 1) if sum(([*bad, *[False] * n])[-window:]) <= allowed)
        what = "a profit" if key == "profit" else "cash from its everyday business"
        return f"{'One more year' if good_years == 1 else f'{good_years} more years in a row'} with {what}."

    def _flip_falling(self) -> str:
        return (f"The price climbs for some months, until its trend beats {self.rule['min_trend']} of 100 stocks "
                f"(now {_floor(self.ranks['trend'])}).")

    def _flip_expensive(self) -> str:
        return (f"The price falls or the profit grows, until it is a better deal than {self.rule['min_price']} of 100 {self.peers} "
                f"(now {_floor(self.ranks['price'])}).")

    def _flip_pledge(self) -> str:
        return (f"The main owners free their shares, until {self.rule['max_pledged_pct']}% or less is pledged or locked up "
                f"(now {self.pledged:.0f}%).")

    def _flip_not_best(self) -> str:
        part = min(_PARTS, key=lambda p: self.ranks[p])
        what = {"company": f"its business (it beats {_floor(self.ranks[part])} of 100 {self.peers})",
                "price": f"its price (a better deal than {_floor(self.ranks[part])} of 100 {self.peers})",
                "trend": f"its price trend (it beats {_floor(self.ranks[part])} of 100 stocks)"}[part]
        return (f"It climbs from {_floor(self.ranks['rank'])} to {self.rule['min_rank']} of 100. "
                f"Its weakest part is {what}.")

    # ── what could hurt ──────────────────────────────────────────────────────
    def _risks(self) -> list[str]:
        """The four worst, the worst first. What a blocker already says is not repeated, and
        a small or hard-to-sell company always says so."""
        told = {b["code"] for b in self.blockers}
        found = sorted(self._all_risks(told), key=lambda r: -r[0])[:4]
        small = self._small()
        if small and small not in found:
            found = [*found[:3], small]
        return [_sentence(text) for _, text in found]

    def _small(self) -> tuple[int, str] | None:
        worth, a_day = self.get("market_cap_cr"), self.get("turnover_cr")
        size_now, sells = self.row.get("size") or size(worth), self.row.get("selling") or selling(a_day)
        kind = {"Tiny": "A tiny company", "Small": "A small company"}.get(size_now)
        value = f" (worth {crore(worth)})" if worth else ""
        about = "" if (a_day or 0) < 0.0095 else "only about "         # "less than ₹1 lakh"
        trade = f"{about}{crore(a_day)} of its shares {'is' if a_day < 0.995 else 'are'} traded on a normal day" if a_day else "it is hardly traded"
        if sells == "Hard":
            return (74, f"{kind}{value} that is hard to sell: {trade}") if kind else (72, f"Hard to sell: {trade}")
        if size_now == "Tiny":
            return 66, f"{kind}{value}. One bad event can hit it hard, and few people check its accounts"
        if size_now == "Small":
            return 44, f"{kind}{value}. Its price can swing more than that of a big one"
        return None

    def _all_risks(self, told: set[str]) -> list[tuple[int, str]]:
        """(how bad from 0 to 100, sentence) for everything that could hurt a buyer."""
        found = [(100, text) for text in self.row.get("serious") or []]
        found += [(90 if f.get("level") == "warn" else 5, f.get("text") or "") for f in self.row.get("flags") or []
                  if f.get("level") in ("warn", "info") and f.get("text")]
        small = self._small()
        found += [small] if small else []
        found += self._money_risks(told) + self._price_risks(told) + self._unknown_risks()
        return found

    def _money_risks(self, told: set[str]) -> list[tuple[int, str]]:
        out, by_text = [], {r["text"]: r for part in self.reasons.values() for r in part}

        def said(start: str) -> str | None:
            """The sentence the checks already found for this fact."""
            return next((text for text in by_text if text.startswith(start)), None)

        margin, debt = self.field("profit_margin"), self.field("debt_equity")
        if factors.loses_money(self.fields):
            loses = said("Loses ")
            out.append((85, f"It is losing money. It {loses[0].lower()}{loses[1:]}" if loses else "It is losing money"))
        if factors.owes_more_than_it_owns(self.fields):
            out.append((84, "It owes more than everything it owns"))
        elif self.kind == "company" and debt is not None and debt >= 100:
            out.append((76 if debt >= 200 else 52, f"{'Heavy' if debt >= 200 else 'A lot of'} debt: ₹{debt:.0f} borrowed for every ₹100 of owners' money"))
        if self.pledged and "PLEDGE" not in told:
            out.append((80 if self.pledged > 25 else 50 if self.pledged > 10 else 20,
                        f"The main owners (promoters) have pledged or locked up {percent(self.pledged)} of their shares, usually for loans"))
        gain = factors.one_time_gain(self.fields)
        if gain:
            out.append((60, f"{crore(gain)} of its yearly profit did not come from its business, but from a sale, investments or the like. "
                            "StockBot leaves it out, so other sites may show a lower price for each ₹1 of profit"))
        if factors.side_profit(self.fields):
            out.append((60, "A large part of its profit did not come from its business, but from other income or a one-time gain. It may not come again"))
        profit = self.field("earnings_growth")
        if profit is not None and profit < -factors.FLAT:
            out.append((70 if profit <= -0.25 else 56 if profit <= -0.10 else 40, said("Last quarter's profit") or "Its profit is falling"))
        now, usual = self._profit_now_and_usual()
        if usual and now >= _UNUSUAL * usual:
            out.append((62, f"Its profit is unusually high now: {crore(now / 1e7)} in a year, when {crore(usual / 1e7)} was normal "
                            f"over the last {len(self.years)} years. If that doesn't last, the price is not as low as it looks"))
        sales = self.field("revenue_growth")
        if sales is not None and sales < -factors.FLAT:
            out.append((58 if sales <= -0.10 else 36, said("Last quarter's sales") or said("Last quarter's income") or "Its sales are falling"))
        if said("It reports a profit, but"):
            out.append((45, said("It reports a profit, but")))
        if said("Has only "):
            out.append((42, said("Has only ")))
        if "LONG_TERM" not in told:
            if self.loss_years:
                out.append((46, f"It lost money in {_listed(self.loss_years)}"))
            if self.cash_burn_years:
                out.append((34, f"Its everyday business used up cash in {_listed(self.cash_burn_years)}"))
        bank = self.row.get("bank") or {}
        bad, own = number(bank.get("gross_bad_loans_pct")), number(bank.get("capital_pct"))
        if bad is not None and bad >= 3:
            out.append((78 if bad >= 5 else 48, f"₹{bad:.1f} of every ₹100 it lent is not being paid back"))
        if own is not None and own < factors.SMALLEST_CUSHION:
            out.append((82, f"Its safety cushion is thin: ₹{own:.1f} for every ₹100 of risky loans, when banks need ₹{factors.SMALLEST_CUSHION}"))
        sold = number((self.row.get("pledge") or {}).get("promoter_change"))
        if sold is not None and sold <= -2:
            out.append((47, f"The main owners (promoters) own {-sold:.0f}% less of the company than before"))
        pe = self.field("pe")
        if pe is not None and pe >= 45:
            out.append((44, f"You pay {factors.rupees(pe)} for each ₹1 of yearly profit. If growth slows, the price can fall a lot"))
        return out

    def _profit_now_and_usual(self) -> tuple[float, float]:
        """Profit of the last twelve months, and the yearly average before that (0 when it
        can't be known). Refiners, metal and shipping companies earn a lot for a year or
        two and then little again, and look cheapest just before it ends."""
        each, shares = self.field("eps"), self.field("shares")
        past = [number(y.get("profit")) for y in self.years]
        if each is None or shares is None or len(past) < 3 or None in past:
            return 0, 0
        return each * shares, max(sum(past) / len(past), 0)

    def _price_risks(self, told: set[str]) -> list[tuple[int, str]]:
        out = []
        fall, below, days = self.get("worst_fall_1y"), self.get("days_below_200dma"), self.get("sessions") or 0
        if fall is not None and fall <= -25:
            out.append((68 if fall <= -50 else 54 if fall <= -35 else 32,
                        f"In the last year its price once fell {-fall:.0f}% from its highest point. That can happen again"))
        if below:
            out.append((43 if below >= 20 else 24, self._under_average()))
        if self._restless():
            out.append((41, self._restless()))
        if days < _YEAR and "TOO_NEW" not in told and days:
            out.append((49, f"There are only {_days(days)} of prices, so there is little history to judge it by"))
        return out

    def _unknown_risks(self) -> list[tuple[int, str]]:
        """Checks that could not be made. Before anyone buys, that matters."""
        out = []
        if self.get("market_cap_cr") is None:
            out.append((35, "It is not known how big this company is"))
        if self.blockers:
            return out
        if not any(number(y.get("profit")) is not None for y in self.years):
            out.append((79, "Its yearly accounts could not be read, so it is not known if it made a profit every year"))
        if self.pledged is None:
            out.append((77, "It could not be checked if the main owners (promoters) have pledged their shares for loans"))
        if self.kind == "company" and self.field("one_time_gain") is None and factors.loses_money(self.fields) is False:
            out.append((30, "It could not be checked if a one-time gain is part of its profit"))
        gone = [m for n in factors.USED for m in ((self.row.get("factors") or {}).get(n) or {}).get("missing") or []]
        if gone:
            out.append((28, f"Some facts could not be used: {', '.join(g[0].lower() + g[1:] for g in gone[:3])}"))
        return out


# ── small helpers ────────────────────────────────────────────────────────────
def _floor(rank: float) -> int:
    """97.8 -> 97. Rounded down, so nothing is said to beat more stocks than it does."""
    return math.floor(rank)


def _ahead(rank: float) -> int:
    """How many of 100 stocks are better, at least 1."""
    return max(1, math.ceil(100 - rank))


def _days(count: float) -> str:
    return f"{count:.0f} trading day{'' if count == 1 else 's'}"


def _listed(years: list) -> str:
    """[2023, 2024, 2026] -> '2023, 2024 and 2026'"""
    names = [str(y) for y in years]
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def _written(day: date) -> str:
    return f"{day.day} {day:%b %Y}"


def _sentence(text: str) -> str:
    text = text.strip()
    return text if text.endswith((".", "!", "?")) else f"{text}."


def _inside(text: str) -> str:
    """A sentence made ready to stand inside another one. Only its first part is used."""
    first = text.split(". ")[0].rstrip(".")
    return first[0].lower() + first[1:]
