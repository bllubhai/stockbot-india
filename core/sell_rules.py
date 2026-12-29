"""
KEEP, WATCH or SELL for a stock the owner has, always with the reason.

The owner invests for years and asked to be told when to sell. Most of the time the right
answer is "nothing to do", so SELL needs a reason that matters to a long-term owner:

    DANGER     NSE lists it for insolvency or broken rules, it stopped trading, or the company
               reported serious trouble
    WEAKER     the business was among the weakest in two checks at least a week apart
    BROKEN     the business was weak in two checks, and the price has been under its average of
               200 trading days for months
    BIG_LOSS   the price is far below what the owner paid, and still under that average

Being under that average is never enough: within three years it happens to 9 of 10 stocks. Only
BIG_LOSS could be tried on old prices. It limits damage, it does not raise returns, and some of
its sales are mistakes. The owner is told so, in ``_TEST`` below.

What is not known never counts against a stock: a missing check, a price that may have been
typed wrongly and a fall nobody can explain end in WATCH at most. All numbers of the rule are in
``core/rules.json`` under "sell".
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, timedelta

from core import paths, rules
from core.factors import grouped, number
from core.universe import day_text

KEEP, WATCH, SELL = "KEEP", "WATCH", "SELL"

# Of 2,630 stocks, one paused for more than 3 weeks in 2026 and came back, and none for a month.
_STOPPED_DAYS = 30
_TREND_DAYS = 14                           # an older check says nothing about today's price and its average
_MOST_REASONS = 4

_AVERAGE = "the average of its last 200 trading days"
_LISTS = {       # NSE's lists that mean SELL, and what the owner reads first
    "IBC": "NSE lists this company for insolvency. Shareholders often lose everything then, so sell if you still can.",
    "GSM": "NSE has put this stock on its strictest watch list. Selling gets harder there, so don't wait.",
    "BZ": "The company broke NSE's rules, and trading in it is restricted. Selling can get harder, so don't wait.",
}

# What the BIG_LOSS rule did for 52,140 purchases made from 2020 to 2023 and held for three years.
# It only speaks for the limit it was tried with.
_TEST = {"big_loss_pct": 35, "text": [
    "This rule limits damage. It does not make you richer on average: in a test on six years of real prices the average result "
    "stayed about the same, but the worst 1 in 20 lost 39% instead of 69%.",
    "About 3 in 10 of these sales turned out to be a mistake: the stock recovered. Nobody can tell which ones beforehand.",
    "In the test the money then went into many companies at once, as in an index fund. One other stock can fall just as hard."]}
_CAUTION = ("This is a careful rule, not a proven one. Weak companies did worse than the average stock in StockBot's checks from May "
            "to September 2026, but that is too short to be sure.")


def decide(position: dict, now: dict | None, before: dict | None, context: dict) -> dict:
    """The answer for one stock.

    ``position`` comes from ``holdings.positions()``. ``now`` and ``before`` are its records in the
    two newest checks at least a week apart, None where there is none. ``context["flags"]`` holds
    NSE's warnings of today.

    ``headline`` is the answer in words and ``why`` the facts behind it. ``sell_if`` says what would
    turn it into SELL, and for a SELL what else the owner should know. ``urgent`` is True when
    waiting is dangerous. ``tax`` is only filled for a SELL, because only then does it matter.
    """
    case = _Case(position, now, before, context)
    sell = case.sell()
    watch = case.watch({reason.code for reason in sell})
    reasons = [*sell, *watch]
    answer = SELL if sell else WATCH if watch else KEEP
    first = reasons[0] if reasons else case.keep()
    urgent = first.code == "DANGER"
    return {
        "answer": answer, "code": first.code, "headline": first.headline, "urgent": urgent,
        "why": ([r.text for r in reasons][:_MOST_REASONS] or case.good()) + case.notes(answer),
        "sell_if": first.more if answer == SELL else case.sell_if(first.code),
        "checked_on": case.checked_on, "tax": case.tax(urgent) if answer == SELL else None,
    }


@dataclass
class _Reason:
    code: str
    headline: str                          # what it means
    text: str = ""                         # the facts behind it
    more: list[str] = field(default_factory=list)      # for a SELL: what would change it, and how sure it is


class _Case:
    """What is known about one owned stock, and what follows from it."""

    def __init__(self, position: dict, now: dict | None, before: dict | None, context: dict):
        self.rule = rules.section("sell")
        self.position, self.now, before, context = position, now or {}, before or {}, context or {}
        if _apart(self.now.get("price_date"), before.get("price_date"), unknown=math.inf) < self.rule["scan_gap_days"]:
            before = {}                    # too soon after it to count as a second check
        self.never_checked = now is None and not before
        self.flags = self.now.get("flags") or [] if context.get("flags") is None else context["flags"]
        self.company, self.earlier = _business_rank(self.now), _business_rank(before)
        self.earlier_on = before.get("price_date")
        self.pledged = number((self.now.get("pledge") or {}).get("pledged_pct"))
        self.pledged_before = number((before.get("pledge") or {}).get("pledged_pct"))
        fresh = _apart(position.get("price_date"), self.now.get("price_date")) <= _TREND_DAYS
        above = self.now.get("above_200dma")
        self.above = bool(above) if fresh and above is not None else None
        self.below = number(self.now.get("days_below_200dma")) if fresh else None
        self.paid, self.price = number(position.get("avg_now_terms")), number(position.get("price"))
        self.change = self._since(self.paid)
        # The change without what may not be true: a mistyped price, and falls nobody can explain.
        falls = math.prod(1 + fall["move_pct"] / 100 for fall in position.get("falls") or [])
        self.sure_change = self._since((number(position.get("avg_at_most")) or self.paid or 0) * falls)

    @property
    def checked_on(self) -> str | None:
        """The day of the check the answer rests on."""
        if self.company is not None:
            return max(filter(None, (self.now.get("price_date"), self.now.get("facts_date"))), default=None)
        return self.earlier_on if self.earlier is not None else None

    def _since(self, paid: float | None) -> float | None:
        """How far the price is from what was paid, in percent."""
        return round(100 * (self.price / paid - 1), 6) if paid and self.price is not None else None

    def _fell(self, limit: float) -> bool:
        return self.change is not None and self.change <= -limit

    # ── SELL ─────────────────────────────────────────────────────────────────
    def sell(self) -> list[_Reason]:
        rule, found = self.rule, self._danger()
        worst = None if None in (self.company, self.earlier) else max(self.company, self.earlier)
        if worst is not None and worst <= rule["weaker_company"]:
            found.append(_Reason(
                "WEAKER", "The business was among the weakest in two checks in a row. For a long-term owner that is the main reason "
                          "to sell.", self._business(),
                [f"The answer changes if the business beats more than {rule['weaker_company']} of 100 similar companies in the "
                 "next check.", _CAUTION]))
        elif worst is not None and worst < rule["broken_company"] and (self.below or 0) >= rule["broken_sessions_below_200dma"]:
            found.append(_Reason(
                "BROKEN", "The business is weak, and the price has not recovered for months.",
                f"{self._business()} {self._under_average()}",
                [f"The answer changes if the business beats {rule['broken_company']} of 100 similar companies in the next check, "
                 f"or if the price climbs above {_AVERAGE}.", _CAUTION]))
        if self._big_loss() and not self._unsure():
            business = [] if self.company is None or self.company < rule["broken_company"] else [
                f"The business itself still beats {math.floor(self.company)} of 100 similar companies. This rule does not look "
                "at that."]
            tested = _TEST["text"] if rule["big_loss_pct"] == _TEST["big_loss_pct"] else []
            found.append(_Reason(
                "BIG_LOSS", f"The price is down {_pct(self.change)} since you bought it and shows no recovery yet. Selling now "
                            "keeps a big loss from getting bigger.", f"{self._loss()} It is still below {_AVERAGE}.",
                [f"The answer changes if the price climbs above {self._limit()}, or above {_AVERAGE}.", *business, *tested]))
        return found

    def _danger(self) -> list[_Reason]:
        """The most serious first. Each says what the owner can do, because selling may be hard by then."""
        found, p = [], self.position
        if p.get("left_nse"):
            found.append(_Reason(
                "DANGER", "It has left NSE's list. Look in your broker app what happened to your shares.",
                f"It was on NSE's list until {day_text(p['left_nse'])}. Companies leave it when they merge, are bought, or are "
                "thrown off the exchange.",
                ["If it merged into another company, your broker app shows shares of that one. Then remove this stock here and add "
                 "the new one, with what you paid for the old one.",
                 "If your broker app still shows your old shares, ask your broker how to sell them. Some can still be sold on BSE.",
                 "If they are worth nothing now, write down a sale at ₹0.01 a share. Then the loss stays in your record."]))
        found += [_Reason("DANGER", _LISTS[flag["code"]], flag["text"], [
            "Selling can be slow in a stock like this. If your order does not go through, try again on the next days or ask your "
            "broker.",
            "The answer changes when NSE takes it off that list."]) for flag in self.flags if flag.get("code") in _LISTS]
        if serious := self.now.get("serious"):
            found.append(_Reason(
                "DANGER", "The company reported serious trouble to the stock exchange. Don't wait to see how it ends.",
                " ".join(serious),
                ["StockBot reads such reports by itself and can get one wrong. Look it up in the news or on NSE's website before "
                 "you sell.",
                 "The answer changes when three months pass without new trouble."]))
        if not p.get("left_nse") and (p.get("days_without_trade") or 0) >= _STOPPED_DAYS:
            found.append(_Reason(
                "DANGER", f"Nobody has traded it on NSE since {day_text(p['price_date'])}. Ask your broker if you can still sell it.",
                f"That is {p['days_without_trade']} days without a single trade. Nobody can say when trading starts again, or at "
                "what price.",
                ["The answer changes when it is traded again. Then try to sell it in your broker app."]))
        return found

    def _big_loss(self) -> bool:
        return self._fell(self.rule["big_loss_pct"]) and self.above is False

    def _unsure(self) -> _Reason | None:
        """Why a big loss may not be real. Then a person has to look before anyone sells. A loss that
        is big enough without the doubtful part is not in doubt."""
        doubts, falls = self.position.get("doubts"), self.position.get("falls")
        if self.sure_change is not None and self.sure_change <= -self.rule["big_loss_pct"]:
            return None
        if doubts:
            return _Reason("CHECK_PRICE", "This looks like a big loss, but the price you wrote down may be wrong. Check that first.",
                           doubts[0])
        if falls:
            fall = min(falls, key=lambda f: f["move_pct"])
            return _Reason("CHECK_PRICE", f"The price fell {_pct(fall['move_pct'])} in one day, on {day_text(fall['date'])}. Find out why "
                                          "before you decide.",
                           "NSE lists no split or demerger for that day. If it was bad news, the loss is real and StockBot's rule says "
                           "SELL. If a part of the company was split off, you may own shares of that part too.")
        return None

    # ── WATCH ────────────────────────────────────────────────────────────────
    def watch(self, sold_for: set[str]) -> list[_Reason]:
        """Things to keep an eye on, without those a reason to sell already says."""
        rule, found, p = self.rule, [], self.position
        if (self._big_loss() or p.get("doubts") and self._fell(rule["watch_loss_pct"])) and self._unsure():
            found.append(self._unsure())
        found += [_Reason("NSE_WATCHES", "NSE has this stock on a watch list. Don't buy more of it for now.", flag["text"])
                  for flag in self.flags if flag.get("level") in ("block", "warn") and flag.get("code") not in _LISTS]
        newest = self.company if self.company is not None else self.earlier
        if newest is not None and newest <= rule["weaker_company"] and "WEAKER" not in sold_for:
            check = "the newest check" if self.company is not None else "the last check that had enough facts"
            found.append(_Reason("WEAK_ONCE", f"The business looked weak in {check}. One check can be wrong, so wait for the next "
                                              "one.", self._business()))
        rose = None if None in (self.pledged, self.pledged_before) else self.pledged - self.pledged_before
        if (self.pledged or 0) > rule["watch_pledged_pct"] or (rose or 0) >= rule["watch_pledge_rise"]:
            more = f", {rose:.0f} points more than in the check before" if (rose or 0) >= 1 else ""
            found.append(_Reason("PLEDGE", "The main owners have borrowed a lot against their shares. Keep an eye on that.",
                                 f"The main owners (promoters) have pledged {_pct(self.pledged)} of their shares for loans{more}. If they "
                                 "can't repay, those shares are sold and the price can crash."))
        if self._fell(rule["watch_loss_pct"]) and "BIG_LOSS" not in sold_for:
            found.append(_Reason("LOSS", f"The price is down {_pct(self.change)} since you bought it. That alone is no reason to "
                                         "sell.", self._loss() + self._why_not_yet()))
        if (self.below or 0) >= rule["watch_sessions_below_200dma"] and not sold_for & {"BROKEN", "BIG_LOSS"}:
            found.append(_Reason("BELOW_AVERAGE", "The price has been weak for a while. That alone is no reason to sell.",
                                 f"{self._under_average()} Within three years that happens to 9 of 10 stocks for three months or "
                                 "longer."))
        limit, weight = rule["watch_weight_pct"], number(p.get("weight_pct"))
        # With five stocks or fewer, one of them is always above a fifth of the money, whatever the owner does.
        if weight is not None and weight > limit and p.get("stocks_owned", 100) > 100 / limit:
            found.append(_Reason("TOO_MUCH", "A big part of your money is in this one company. Don't add more to it.",
                                 f"It is {_pct(weight)} of all the money you have in shares. Above {limit}%, one bad surprise "
                                 "hurts a lot."))
        return found

    # ── KEEP ─────────────────────────────────────────────────────────────────
    def keep(self) -> _Reason:
        if self.never_checked:
            return _Reason("NOT_CHECKED", "StockBot has not checked this company yet. Update StockBot to get a real answer.")
        if self.company is None and self.earlier is not None:
            return _Reason("OK", "The newest check found too few facts about this company. In the one before it was not among the "
                                 "weakest, and nothing else speaks for selling.")
        blind = [what for what, unknown in (("the business itself", self.company is None),
                                            ("NSE's warning lists", self.now.get("flags_checked") is False)) if unknown]
        if blind:
            return _Reason("OK", f"StockBot found no reason to sell, but it could not check {' and '.join(blind)}.")
        if self.company < self.rule["broken_company"]:
            return _Reason("OK", "The business is weaker than most, but not weak enough to sell. Nothing to do for now.")
        how = "strong" if self.company >= 70 else "doing fine"
        holds = " and the price is holding up" if self.above else ""
        return _Reason("OK", f"The company is {how}{holds}. Nothing to do.")

    def good(self) -> list[str]:
        """What speaks for keeping it."""
        found = []
        if self.company is not None and self.company >= self.rule["broken_company"]:
            found.append(f"As a business it beats {math.floor(self.company)} of 100 similar companies.")
        if self.above:
            found.append(f"The price is above {_AVERAGE}.")
        if self.change is not None:
            found.append("The price is about what you paid." if abs(self.change) < 0.1 else
                         f"The price is up {_pct(self.change)} since you bought it." if self.change > 0 else
                         f"The price is down {_pct(self.change)} since you bought it. Ups and downs like that are normal.")
        if self.now.get("flags_checked") and not any(flag.get("level") in ("block", "warn") for flag in self.flags):
            found.append("It is on none of NSE's warning lists.")
        return found

    def notes(self, answer: str) -> list[str]:
        """What happened to the shares themselves. Next to a warning only what changes the numbers:
        a split is no reason for anything."""
        return [note["text"] for note in self.position.get("notes") or [] if answer == KEEP or note["counts"]]

    # ── the facts in words ───────────────────────────────────────────────────
    def _business(self) -> str:
        """'As a business it beats only 14 of 100 similar companies. On 14 December 2026 it was 12.'"""
        if self.company is None:
            return (f"The newest check found too few facts about it. {self._then()} it beat only {math.floor(self.earlier)} of 100 similar "
                    "companies as a business.")
        text = f"As a business it beats only {math.floor(self.company)} of 100 similar companies."
        if self.earlier is not None:
            text += f" {self._then()} it was {math.floor(self.earlier)}."
        then = _business_rank((self.position.get("lots") or [{}])[0].get("snapshot") or {})
        if then is not None and then - self.company >= 10:
            text += f" When you bought it, it was {math.floor(then)}."
        return text

    def _then(self) -> str:
        return f"On {day_text(self.earlier_on)}" if self.earlier_on else "In the check before"

    def _under_average(self) -> str:
        return f"The price has been below {_AVERAGE} for {self.below:.0f} trading days in a row."

    def _loss(self) -> str:
        # A part of what was paid may have left the company since, for example in a demerger.
        explained = any(note["counts"] for note in self.position.get("notes") or [])
        same = ("the equivalent of ", ", as explained below") if explained else ("", "")
        return (f"You paid {same[0]}{_rupees(self.paid)} for one share{same[1]}. Now it is {_rupees(self.price)}, "
                f"{_pct(self.change)} less.")

    def _why_not_yet(self) -> str:
        """What keeps a loss from being a reason to sell."""
        limit = self.rule["big_loss_pct"]
        if not self._fell(limit):
            return f" StockBot's rule for big losses starts at {limit}%."
        if self.above:
            return f" But it is back above {_AVERAGE}, so it is recovering."
        if self._big_loss():
            return ""
        return f" StockBot can't tell if it is recovering, because it does not know {_AVERAGE} right now."

    # ── what would change the answer ─────────────────────────────────────────
    def _limit(self) -> str | None:
        """The price at which a loss becomes a big one."""
        return _rupees(self.paid * (1 - self.rule["big_loss_pct"] / 100)) if self.paid else None

    def sell_if(self, code: str) -> list[str]:
        """What would turn KEEP or WATCH into SELL. What is closest comes first."""
        rule, limit = self.rule, self._limit()
        beats = f" It beats {math.floor(self.company)} now." if self.company is not None else ""
        so_far = f" ({self.below:.0f} so far)" if self.below else ""
        ways = {
            "business": f"The business is among the weakest {rule['weaker_company']} of 100 in two checks, a week or more apart.{beats}",
            "both": f"The business beats fewer than {rule['broken_company']} of 100 in two checks, and the price stays below its "
                    f"200-day average for {rule['broken_sessions_below_200dma']} trading days{so_far}.",
            "loss": limit and f"The price falls to {limit}, {rule['big_loss_pct']}% below what you paid, and is below its 200-day average.",
            "danger": "NSE lists it for insolvency or broken rules, trading stops, or the company reports serious trouble.",
        }
        closest = {"LOSS": "loss", "CHECK_PRICE": "loss", "BELOW_AVERAGE": "both", "NSE_WATCHES": "danger", "PLEDGE": "danger"}.get(code)
        return [ways[way] for way in sorted(ways, key=lambda way: way != closest) if ways[way]]

    def tax(self, urgent: bool) -> dict | None:
        """The tax on selling now. If a short wait would lower it and waiting is not dangerous, that
        is said as well."""
        from core import tax
        if self.price is None or not self.position.get("lots"):
            return None
        found = tax.estimate(self.position["lots"], self.price)
        days, now, later = found["days_to_long_term"], found["tax_now"], found["tax_if_waited"]
        if urgent or None in (days, now, later) or days > self.rule["tax_wait_days"] or now - later < 1:
            return found
        until = day_text((paths.today_ist() + timedelta(days=days)).isoformat())
        less = f"about {_rupees(later)}" if later >= 1 else "nothing"
        return found | {"note": f"{found['note']} If you wait {days} more day{'' if days == 1 else 's'}, until {until}, it drops to "
                                f"{less} at the same price. But the price can fall by more than that while you wait."}


# ── small helpers ────────────────────────────────────────────────────────────
def _business_rank(record: dict) -> float | None:
    return number(((record.get("pillars") or {}).get("company") or {}).get("rank"))


def _apart(newer: str | None, older: str | None, unknown: float = 0) -> float:
    """Days from one date to a later one."""
    return (date.fromisoformat(newer) - date.fromisoformat(older)).days if newer and older else unknown


def _pct(change: float) -> str:
    """A size without its sign, rounded down: 34.96 -> '34.9%'. So a text never says that a limit was
    reached when it was not."""
    return f"{math.floor(abs(change) * 10 + 1e-6) / 10:.1f}".removesuffix(".0") + "%"


def _rupees(amount: float) -> str:
    return f"₹{grouped(amount)}" if amount >= 100 else f"₹{amount:.2f}"
