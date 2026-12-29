"""BUY or DON'T BUY: every reason to say no, their order, and what must never matter."""

import copy
import random
import re
import unittest
from datetime import date

import numpy as np
import pandas as pd

from core import clean_facts, decide, factors, rules

RULE = rules.section("buy")
TODAY = "2026-12-24"


def fact(points, best, text):
    return {"text": text, "points": points, "best": best}


def stock(symbol="STAR", company=100.0, price=100.0, half=60.0, year=120.0, **more):
    """A record as scan.py makes it, healthy unless told otherwise."""
    row = {
        "symbol": symbol, "name": f"{symbol} Limited", "kind": "company", "sector": "Industrials", "industry": "Machinery",
        "price": 100.0, "price_date": TODAY, "ret_1m": 2.0, "ret_6m": half, "ret_12m": year, "vol": 30.0,
        "high_52w": 110.0, "low_52w": 60.0, "worst_fall_1y": -15.0, "above_200dma": True, "days_below_200dma": 0,
        "sessions": 268, "traded_today": True, "traded_126": 126, "market_cap_cr": 60000.0, "turnover_cr": 80.0,
        "size": "Big", "selling": "Easy", "completeness": 95, "missing": [], "facts_date": "2026-12-20",
        "fields": {"eps": 10.0, "pe": 12.0, "profit_margin": 0.2, "debt_equity": 10.0, "revenue_growth": 0.2, "earnings_growth": 0.2},
        "factors": {
            "Fundamentals": {"score": company, "missing": [], "reasons": [fact(20, 20, "Sales grew 24% in a year. That is fast")]},
            "Financial Health": {"score": company, "missing": [], "reasons": [fact(15, 15, "Earns ₹24 a year for every ₹100 of owners' money")]},
            "Valuation": {"score": price, "missing": [], "reasons": [fact(25, 25, "You pay ₹12 for each ₹1 of yearly profit. That is cheap")]},
        },
        "years": [{"year": y, "profit": 1e9, "op_cash": 1e9} for y in (2023, 2024, 2025, 2026)],
        "pledge": {"pledged_pct": 0.0, "promoter_change": 0.0}, "bank": None, "flags": [], "flags_checked": True, "serious": [],
    }
    row.update(more)
    return row


def market(count=60):
    """Ordinary stocks, none of them the best at everything."""
    return [stock(f"S{i}", company=10 + i, price=10 + (i * 7) % count, half=-20.0 + (i * 11) % count, year=-20.0 + (i * 13) % count)
            for i in range(count)]


def judge_one(row, others=None):
    return decide.judge([*(others or market()), row])[-1]


def codes(answer):
    return [b["code"] for b in answer["blockers"]]


def every_text(answer):
    yield from [answer["headline"], answer["flip"], *answer["why"], *answer["risks"], *(b["text"] for b in answer["blockers"])]
    for part in answer["pillars"].values():
        yield from [part["label"], *part["good"], *part["bad"]]


class TheBuy(unittest.TestCase):
    def test_a_stock_that_is_best_at_everything_is_a_buy(self):
        a = judge_one(stock())
        self.assertEqual((a["verdict"], a["code"], a["blockers"], a["careful"]), ("BUY", "OK", [], False))
        self.assertGreaterEqual(a["rank"], RULE["min_rank"])
        self.assertEqual([a["pillars"][p]["label"] for p in ("company", "price", "trend")], ["Strong", "Cheap", "Rising"])
        self.assertEqual(a["headline"], "Strong business at a low price, and the price is rising.")
        self.assertEqual(len(a["why"]), 3)
        self.assertIn("best 5 in 100", a["flip"])

    def test_the_words_are_dont_buy_for_everything_else(self):
        self.assertEqual({a["verdict"] for a in decide.judge([*market(), stock()])}, {"BUY", "DON'T BUY"})

    def test_too_few_stocks_to_compare_can_never_give_a_buy(self):
        """The best of five is not "among the best 5 of 100"."""
        self.assertEqual({a["verdict"] for a in decide.judge([*market(4), stock()])}, {"DON'T BUY"})

    def test_the_best_of_ten_is_just_enough(self):
        a = judge_one(stock(), market(9))
        self.assertEqual((a["rank"], a["verdict"]), (95.0, "BUY"))

    def test_an_empty_market(self):
        self.assertEqual(decide.judge([]), [])


class WhatSpeaksAgainstIt(unittest.TestCase):
    def assertBlocked(self, code, row, words=None):
        a = judge_one(row)
        self.assertEqual((a["verdict"], a["code"]), ("DON'T BUY", code), a["blockers"])
        if words:
            self.assertRegex(a["blockers"][0]["text"], words)
        return a

    def assertFine(self, row):
        a = judge_one(row)
        self.assertEqual((a["verdict"], a["blockers"]), ("BUY", []))
        return a

    def test_red_flag(self):
        warning = {"code": "GSM", "level": "block", "text": "NSE has put this stock on its strictest watch list."}
        a = self.assertBlocked("RED_FLAG", stock(flags=[warning]), "strictest watch list")
        self.assertIn("strictest", a["headline"])
        calm = {"code": "ASM_LONG", "level": "block", "text": "NSE is watching this stock closely."}
        self.assertIn("watching", self.assertBlocked("RED_FLAG", stock(flags=[calm]))["headline"])
        self.assertEqual(codes(judge_one(stock(flags=[warning, calm]))), ["RED_FLAG", "RED_FLAG"])

    def test_delivery_only_is_not_a_red_flag(self):
        self.assertFine(stock(flags=[{"code": "BE", "level": "info", "text": "Delivery only."}]))

    def test_unread_watch_lists_are_missing_data_not_a_red_flag(self):
        for more in ({"flags_checked": False}, {"flags": None}):
            a = self.assertBlocked("NO_DATA", stock(**more), "watch lists")
            self.assertNotIn("RED_FLAG", codes(a))
            self.assertIn("watch lists", a["headline"])

    def test_not_traded_on_the_newest_day(self):
        a = self.assertBlocked("NOT_TRADING", stock(traded_today=False, price_date="2026-12-18"), "18 Dec 2026")
        self.assertIn("last trading day", a["headline"])
        self.assertBlocked("NOT_TRADING", stock(traded_today=None, price_date="2026-12-18"))
        a = self.assertBlocked("NOT_TRADING", stock() | {"price": None, "price_date": None, "traded_today": False})
        self.assertEqual(a["headline"], "There is no price for this stock.")

    def test_hardly_traded(self):
        self.assertBlocked("NOT_TRADING", stock(traded_126=RULE["min_traded_of_126"] - 1), "99 of the last 126")
        self.assertFine(stock(traded_126=RULE["min_traded_of_126"]))

    def test_a_new_listing_is_too_new_not_hardly_traded(self):
        a = self.assertBlocked("TOO_NEW", stock(sessions=43, traded_126=43, half=None, year=None), "only 43 trading days")
        self.assertNotIn("NOT_TRADING", codes(a))
        self.assertNotIn("NO_DATA", codes(a), "a missing trend is because it is new, not a second problem")
        self.assertIn("83 more trading days", a["flip"])
        self.assertBlocked("TOO_NEW", stock(sessions=RULE["min_sessions"] - 1))
        self.assertFine(stock(sessions=RULE["min_sessions"], year=None))

    def test_too_few_facts(self):
        self.assertBlocked("NO_DATA", stock(completeness=59), "59%")
        self.assertFine(stock(completeness=RULE["min_completeness"]))
        self.assertBlocked("NO_DATA", stock(completeness=None))

    def test_figures_that_were_dropped_on_purpose_say_why(self):
        demerged = clean_facts.figures({"netIncomeToCommon": 9.0}, "2026-12-20", date(2026, 12, 24), actions=[
            {"kind": "demerger", "ex_date": "2026-04-30", "factor": 2.67}])["notes"]
        a = self.assertBlocked("NO_DATA", stock(completeness=30, notes=demerged), "separate company on 30 April 2026")
        self.assertNotIn("30%", a["blockers"][0]["text"])
        self.assertBlocked("NO_DATA", stock(completeness=30, notes=["This company reports in euros."]), "30%")

    def test_old_facts(self):
        self.assertBlocked("NO_DATA", stock(facts_date="2026-11-08"), "46 days old")
        self.assertFine(stock(facts_date="2026-11-09"))
        self.assertBlocked("NO_DATA", stock(facts_date=None), "no facts")

    def test_a_part_that_cannot_be_judged(self):
        for name, words in (("Fundamentals", "how good the business is"), ("Financial Health", "how good the business is"),
                            ("Valuation", "price is fair")):
            row = stock()
            row["factors"][name] = {"score": None, "missing": ["Debt"], "reasons": []}
            a = self.assertBlocked("NO_DATA", row, words)
            self.assertIn("(debt)", a["blockers"][0]["text"])
            self.assertIsNone(a["rank"])
        self.assertBlocked("NO_DATA", stock(vol=None), "price trend")

    def test_lenders(self):
        bad_loans = {"gross_bad_loans_pct": 1.6, "net_bad_loans_pct": 0.4}
        self.assertBlocked("LENDER", stock(kind="bank"), "loans")
        self.assertBlocked("LENDER", stock(kind="lender", bank={"gross_bad_loans_pct": None, "net_bad_loans_pct": None, "capital_pct": 17.0}))
        self.assertNotIn("LENDER", codes(judge_one(stock(kind="bank", bank=bad_loans))))
        self.assertBlocked("LENDER", stock(kind="insurer", bank=bad_loans), "insurance")

    def test_weak_business(self):
        a = self.assertBlocked("WEAK", stock(company=5.0), "similar companies")
        self.assertTrue(a["careful"])
        self.assertEqual(a["pillars"]["company"]["label"], "Weak")

    def test_years_of_losses(self):
        def years(*profits, cash=(1, 1, 1, 1, 1)):
            return [{"year": 2026 - len(profits) + 1 + i, "profit": p, "op_cash": c} for i, (p, c) in enumerate(zip(profits, cash))]
        a = self.assertBlocked("LONG_TERM", stock(years=years(1, -1, 1, -1)), r"2 of the last 4 years \(2024 and 2026\)")
        self.assertEqual(a["headline"], "It lost money in 2 of the last 4 years.")
        self.assertFine(stock(years=years(1, -1, 1, 1)))
        self.assertFine(stock(years=years(-1, 1, 1, 1, -1)))       # the oldest loss is five years ago
        self.assertFine(stock(years=[{"year": 2025, "profit": None, "op_cash": None}, {"year": 2026, "profit": 1, "op_cash": None}]))
        self.assertFine(stock(years=[{"year": y, "profit": -1 if y < 2020 else 1, "op_cash": 1} for y in (2011, 2012, 2025, 2026)]))

    def test_years_of_burning_cash_only_count_for_ordinary_companies(self):
        burning = [{"year": y, "profit": 1, "op_cash": -1} for y in (2023, 2024, 2025, 2026)]
        self.assertBlocked("LONG_TERM", stock(years=burning), "used up more cash")
        self.assertFine(stock(kind="finance", years=burning))

    def test_what_ends_a_run_of_losses(self):
        def years(*profits):
            return [{"year": 2023 + i, "profit": p, "op_cash": 1} for i, p in enumerate(profits)]
        self.assertIn("One more year with a profit", judge_one(stock(years=years(-1, -1, 1, 1)))["flip"])
        self.assertIn("3 more years in a row", judge_one(stock(years=years(1, 1, -1, -1)))["flip"])

    def test_falling_price(self):
        a = self.assertBlocked("FALLING", stock(half=-40.0, year=-50.0), "down 40% in 6 months and 50% in 12 months")
        self.assertEqual((a["headline"], a["pillars"]["trend"]["label"]), ("Its price has been falling.", "Falling"))

    def test_a_slow_riser_is_never_called_falling(self):
        others = [stock(f"S{i}", company=i, price=i, half=20.0 + i, year=30.0 + i) for i in range(60)]
        a = judge_one(stock(half=5.0, year=8.0), others)
        self.assertEqual(a["code"], "FALLING")
        self.assertNotIn("alling", a["headline"] + a["pillars"]["trend"]["label"] + a["blockers"][0]["text"])

    def test_in_a_crash_the_best_stock_is_not_called_rising(self):
        others = [stock(f"S{i}", company=i, price=i, half=-60.0 + i / 10, year=-60.0 + i / 10) for i in range(60)]
        a = judge_one(stock(half=-3.0, year=-1.0), others)
        self.assertEqual((a["verdict"], a["pillars"]["trend"]["label"]), ("BUY", "Holding up"))
        self.assertNotIn("rising", a["headline"])

    def test_expensive(self):
        a = self.assertBlocked("EXPENSIVE", stock(price=5.0), "less for your money")
        self.assertEqual(a["headline"], "A strong business, but the price is too high.")
        a = judge_one(stock(price=5.0, company=40.0, fields={"eps": -3.0}))
        self.assertIn("no profit", a["headline"])

    def test_pledged_shares(self):
        a = self.assertBlocked("PLEDGE", stock(pledge={"pledged_pct": 50.1}), "pledged or locked up 50%")
        self.assertIn("locked up", a["headline"] + a["flip"])       # Just Dial's are locked by an agreement, not for a loan
        self.assertFine(stock(pledge={"pledged_pct": 50.0}))
        self.assertFine(stock(pledge=None))

    def test_good_but_not_the_best(self):
        a = judge_one(stock(company=50.0, price=50.0, half=15.0, year=15.0))
        self.assertEqual((a["verdict"], codes(a)), ("DON'T BUY", ["NOT_BEST"]))
        self.assertRegex(a["blockers"][0]["text"], r"^\d+ of 100 stocks look better")

    def test_the_order_of_reasons(self):
        everything = stock(company=0.0, price=0.0, half=-60.0, year=-60.0, kind="bank", completeness=10, sessions=130, traded_126=20,
                           flags=[{"code": "IBC", "level": "block", "text": "In insolvency."}], pledge={"pledged_pct": 90},
                           years=[{"year": 2025, "profit": -1, "op_cash": -1}, {"year": 2026, "profit": -1, "op_cash": -1}])
        found = codes(judge_one(everything, [*market(), *[stock(f"B{i}", kind="bank", company=50.0 + i, price=50.0 + i) for i in range(5)]]))
        self.assertEqual(found, [c for c in decide.CODES if c not in ("TOO_NEW", "NOT_BEST")])
        self.assertEqual(judge_one(everything)["code"], "RED_FLAG")

    def test_the_first_reason_is_the_code(self):
        a = judge_one(stock(company=0.0, half=-50.0, year=-50.0, price=0.0))
        self.assertEqual(codes(a), ["WEAK", "FALLING", "EXPENSIVE"])
        self.assertEqual(a["code"], "WEAK")
        self.assertIn("other 2 reasons", a["flip"])


class Ranks(unittest.TestCase):
    def ranks(self, rows, part):
        return [a["pillars"][part]["rank"] for a in decide.judge(rows)]

    def test_equal_stocks_share_a_rank(self):
        rows = [stock("A", company=10), stock("B", company=50), stock("C", company=50), stock("D", company=90)]
        self.assertEqual(self.ranks(rows, "company"), [12.5, 50.0, 50.0, 87.5])
        self.assertEqual(self.ranks([stock(s) for s in "ABCD"], "company"), [50.0] * 4)

    def test_equal_averages_made_of_different_parts_are_a_tie(self):
        rows = [stock("A", company=3, price=1, half=2, year=2), stock("B", company=1, price=2, half=3, year=3), stock("C", company=2, price=3, half=1, year=1)]
        self.assertEqual([a["rank"] for a in decide.judge(rows)], [50.0, 50.0, 50.0])

    def test_three_banks_are_compared_with_each_other_only(self):
        banks = [stock(f"B{i}", kind="bank", company=c, price=c) for i, c in enumerate((1.0, 2.0, 3.0))]
        self.assertEqual(self.ranks([*market(), *banks], "company")[-3:], [16.7, 50.0, 83.3])
        alone = self.ranks([*market(), banks[0]], "company")[-1]
        self.assertEqual(alone, 50.0, "a lone bank has nobody to beat or lose to")

    def test_lenders_and_insurers_do_not_mix_with_companies(self):
        base = market()
        before = self.ranks(base, "company")
        extra = [stock("L", kind="lender", company=0.0), stock("I", kind="insurer", company=0.0), stock("B", kind="bank", company=0.0)]
        after = self.ranks([*base, *extra], "company")
        self.assertEqual(after, [*before, 50.0, 50.0, 50.0])

    def test_brokers_and_exchanges_are_compared_with_companies(self):
        rows = [stock("A", company=10), stock("F", kind="finance", company=20)]
        self.assertEqual(self.ranks(rows, "company"), [25.0, 75.0])

    def test_a_stock_without_an_answer_does_not_move_the_others(self):
        base = market()
        blank = stock("BLANK", factors={}, half=None, year=None, vol=None, fields={}, facts_date=None, completeness=0)
        before, after = decide.judge(base), decide.judge([*base, blank])
        self.assertEqual([a["rank"] for a in after], [*(a["rank"] for a in before), None])

    def test_the_year_only_counts_with_a_year_of_prices(self):
        rows = [stock("A", half=10, year=90), stock("B", half=20, year=10), stock("C", half=30, year=50, sessions=251)]
        # C is ranked on 6 months only. A and B are ranked against each other for the year.
        self.assertEqual(self.ranks(rows, "trend"), [(16.7 + 75) / 2 // 0.1 / 10, 37.5, 83.3])

    def test_a_calmer_climb_is_a_better_trend(self):
        rows = [stock("CALM", half=20, year=20, vol=20.0), stock("WILD", half=20, year=20, vol=80.0)]
        self.assertEqual(self.ranks(rows, "trend"), [75.0, 25.0])

    def test_a_price_that_never_moves_has_no_trend(self):
        self.assertIsNone(self.ranks([*market(), stock("FLAT", half=0.0, year=0.0, vol=0.0)], "trend")[-1])

    def test_the_answer_can_be_checked_from_the_saved_numbers(self):
        for a in decide.judge([*market(200), stock()]):
            passes = (a["rank"] >= RULE["min_rank"] and a["pillars"]["company"]["rank"] >= RULE["min_company"]
                      and a["pillars"]["price"]["rank"] >= RULE["min_price"] and a["pillars"]["trend"]["rank"] >= RULE["min_trend"])
            self.assertEqual(a["verdict"] == "BUY", passes)

    def test_careful_is_the_weakest_fifth(self):
        judged = decide.judge(market(100))
        self.assertEqual(sum(a["careful"] for a in judged), 20)
        self.assertTrue(all(a["careful"] == (a["pillars"]["company"]["rank"] <= 20) for a in judged))
        exactly = decide.judge([stock(str(i), company=c) for i, c in enumerate((1, 1, 2, 3, 4))])[0]
        self.assertEqual((exactly["pillars"]["company"]["rank"], exactly["careful"]), (20.0, True))


class WhatMayNeverMatter(unittest.TestCase):
    DECIDED = ("verdict", "code", "rank", "blockers", "careful")

    def decided(self, rows):
        return [{k: a[k] for k in self.DECIDED} | {"parts": {p: v["rank"] for p, v in a["pillars"].items()}} for a in decide.judge(rows)]

    def test_news_filings_forecasts_sector_and_size_never_change_the_answer(self):
        rows = [*market(), stock()]
        before = self.decided(rows)
        shouted = []
        for row in rows:
            row = copy.deepcopy(row)
            row |= {"news": [{"title": "FRAUD! Shares crash 50%", "mood": "bad"}], "filings": [{"title": "Default", "mood": "bad", "material": True}],
                    "serious": ["It reported a fraud to NSE (16 Dec 2026)."], "sector": "Utilities", "industry": "Coal",
                    "size": "Tiny", "market_cap_cr": 40.0, "selling": "Hard", "turnover_cr": 0.01, "nifty500": False}
            row["fields"] |= {"target_price": 1.0, "analysts": 40, "sector": "Utilities", "beta": 9.0}
            for name in ("Macro", "Competitive", "Future Potential", "Sentiment/Tech"):
                row["factors"][name] = {"score": 0, "used": False, "reasons": [fact(-50, 10, "Terrible")], "missing": []}
            shouted.append(row)
        self.assertEqual(self.decided(shouted), before)

    def test_a_serious_filing_is_the_first_thing_a_buyer_reads(self):
        a = judge_one(stock(serious=["It reported a fraud to NSE (16 Dec 2026)."], size="Tiny", market_cap_cr=90.0))
        self.assertEqual(a["verdict"], "BUY")
        self.assertEqual(a["risks"][0], "It reported a fraud to NSE (16 Dec 2026).")
        self.assertTrue(a["headline"].startswith("Read the warning first."))

    def test_same_question_same_answer(self):
        rows = [*market(), stock(), stock("BANK", kind="bank")]
        kept = copy.deepcopy(rows)
        first = decide.judge(rows)
        self.assertEqual(rows, kept, "the records passed in must not change")
        self.assertEqual(decide.judge(rows), first)
        self.assertEqual(decide.judge(first), first, "an answer can be judged again with the rest of the market")

    def test_the_order_of_the_stocks_does_not_matter(self):
        rows = [*market(), stock()]
        shuffled = rows[:]
        random.Random(3).shuffle(shuffled)
        self.assertEqual({a["symbol"]: a for a in decide.judge(rows)}, {a["symbol"]: a for a in decide.judge(shuffled)})

    def test_blank_values_from_pandas_are_missing_not_numbers(self):
        a = judge_one(stock(ret_12m=np.nan, days_below_200dma=pd.NA, above_200dma=pd.NA, worst_fall_1y=float("nan"), turnover_cr=np.nan,
                            pledge={"pledged_pct": float("nan")}))
        self.assertEqual(a["verdict"], "BUY")
        self.assertFalse(any("nan" in t.lower() for t in every_text(a)))


class Words(unittest.TestCase):
    def test_a_small_or_hard_to_sell_company_always_says_so(self):
        terrible = dict(worst_fall_1y=-70.0, serious=["A.", "B.", "C.", "D."], pledge={"pledged_pct": 45.0})
        for more, words in (({"market_cap_cr": 120.0, "size": "Tiny"}, "tiny company"), ({"market_cap_cr": 900.0, "size": "Small"}, "small company"),
                            ({"turnover_cr": 0.12, "selling": "Hard"}, "₹12 lakh")):
            risks = judge_one(stock(**terrible, **more))["risks"]
            self.assertEqual(len(risks), 4)
            self.assertRegex(" ".join(risks).lower(), words)
        self.assertNotRegex(" ".join(judge_one(stock())["risks"]).lower(), "company|sell")

    def test_size_is_worked_out_when_the_record_has_none(self):
        self.assertIn("tiny company", " ".join(judge_one(stock(size=None, selling=None, market_cap_cr=100.0))["risks"]).lower())

    def test_the_worst_risk_comes_first(self):
        fields = {"eps": -4.0, "profit_margin": -0.2, "debt_equity": 260.0, "earnings_growth": -0.4, "revenue_growth": -0.02}
        risks = judge_one(stock(fields=fields, worst_fall_1y=-38.0, pledge={"pledged_pct": 30.0}))["risks"]
        for risk, words in zip(risks, ("losing money", "locked up 30%", "Heavy debt: ₹260", "Its profit is falling")):
            self.assertIn(words, risk)

    def test_a_blocker_is_not_repeated_as_a_risk(self):
        a = judge_one(stock(pledge={"pledged_pct": 80.0}, years=[{"year": 2025, "profit": -1}, {"year": 2026, "profit": -1}]))
        self.assertNotRegex(" ".join(a["risks"]), "pledged|lost money")

    def test_what_pulls_it_down_is_part_of_its_rank(self):
        """Wanbury was "pulled down most" by a loss of 2023, which its rank knows nothing of."""
        weak = stock(company=5.0, years=[{"year": y, "profit": -1e9 if y == 2023 else 1e9, "op_cash": 1e9} for y in (2023, 2024, 2025, 2026)])
        weak["factors"]["Fundamentals"]["reasons"] = [fact(-15, 20, "Last quarter's profit was 40% lower than a year before"), fact(0, 0, "A note")]
        a = judge_one(weak)
        self.assertIn("It lost money in 2023.", a["pillars"]["company"]["bad"])
        self.assertIn("pulls it down most: last quarter's profit was 40% lower", a["flip"])

    def test_how_long_under_the_average_is_not_overstated_or_understated(self):
        for sessions, below, words in ((270, 71, "for at least 71 trading days"), (270, 70, "for 70 trading days"), (268, 1, "for 1 trading day.")):
            self.assertIn(words, " ".join(judge_one(stock(sessions=sessions, days_below_200dma=below))["pillars"]["trend"]["bad"]))

    def test_amounts_too_small_to_name(self):
        risks = " ".join(judge_one(stock(turnover_cr=0.004, selling="Hard"))["risks"])
        self.assertIn("Hard to sell: less than ₹1 lakh of its shares is traded", risks)

    def test_a_price_that_did_not_move(self):
        for half, year, words in ((0.2, 57.0, "about the same as 6 months ago, and up 57% in 12 months"), (0.2, 0.1, "about the same as 6 months ago, and about the same as 12 months ago"),
                                  (4.0, -0.3, "up 4% in 6 months, and about the same as 12 months ago"), (-9.0, -14.0, "down 9% in 6 months and 14% in 12 months"), (-9.0, 14.0, "down 9% in 6 months, and up 14% in 12 months")):
            trend = judge_one(stock(half=half, year=year))["pillars"]["trend"]
            self.assertIn(f"The price is {words}.", trend["good"] + trend["bad"])

    def test_a_buyer_is_told_what_could_not_be_checked(self):
        risks = " ".join(judge_one(stock(years=[], pledge=None))["risks"])
        self.assertRegex(risks, "yearly accounts could not be read")
        self.assertRegex(risks, "could not be checked if the main owners")
        self.assertNotRegex(" ".join(judge_one(stock(company=0.0, years=[], pledge=None))["risks"]), "could not be")
        self.assertRegex(" ".join(judge_one(stock())["risks"]), "could not be checked if a one-time gain")
        fields = stock()["fields"]
        for more in ({"one_time_gain": 0.0}, {"eps": -1.0}):
            self.assertNotIn("one-time", " ".join(judge_one(stock(fields=fields | more))["risks"]))

    def test_every_sentence_is_finished_and_has_no_leftovers(self):
        rng = random.Random(7)
        rows = market()
        for i in range(400):
            maybe = lambda *options: rng.choice(options)
            rows.append(stock(
                f"R{i}", company=maybe(None, 0.0, 30.0, 95.0), price=maybe(None, 0.0, 50.0, 99.0), half=maybe(None, -44.4, 0.0, 0.3, 71.0), year=maybe(None, -60.0, 0.2, 9.0),
                vol=maybe(None, 0.0, 18.0, 90.0), kind=maybe("company", "bank", "lender", "insurer", "finance"), sessions=maybe(0, 12, 130, 251, 268),
                traded_126=maybe(0, 99, 126), traded_today=maybe(True, False, None), price_date=maybe(TODAY, "2026-12-01", None), size=maybe(None, "Tiny", "Small", "Big"),
                selling=maybe(None, "Hard", "OK"), market_cap_cr=maybe(None, 0.4, 88.0, 7000.0, 5e5), turnover_cr=maybe(None, 0.0, 0.004, 0.3, 12.0),
                completeness=maybe(None, 20, 80), facts_date=maybe(None, "2026-01-01", TODAY), flags=maybe(None, [], [{"code": "XX", "level": "block"}]),
                pledge=maybe(None, {}, {"pledged_pct": 12.0, "promoter_change": -4.0}, {"pledged_pct": 75.0}),
                bank=maybe(None, {"gross_bad_loans_pct": 6.5, "capital_pct": 9.0}), days_below_200dma=maybe(None, 0, 1, 90), worst_fall_1y=maybe(None, -5.0, -52.0),
                years=maybe([], [{"year": 2026, "profit": -1, "op_cash": -1}], [{"year": 2024 + k, "profit": -1, "op_cash": -1} for k in range(3)]),
                fields=maybe({}, {"eps": -1.0}, {"book_value": -5.0, "eps": 0.2}, {"pe": 88.0, "earnings_growth": -0.5, "revenue_growth": -0.3, "debt_equity": 150.0}),
                factors=maybe({}, stock()["factors"])))
        for a in decide.judge(rows):
            self.assertLessEqual(len(a["why"]), 3)
            self.assertLessEqual(len(a["risks"]), 4)
            self.assertEqual(len(a["risks"]), len(set(a["risks"])))
            self.assertTrue(a["headline"] and a["flip"])
            self.assertEqual(a["verdict"] == "BUY", not a["blockers"])
            for text in every_text(a):
                self.assertNotRegex(text, r"None|nan|NaN|\{|\}|\.\.|  | ,|₹-", a["symbol"])
            for text in [a["headline"], a["flip"], *a["why"], *a["risks"], *(b["text"] for b in a["blockers"])]:
                self.assertRegex(text, r"^[A-Z₹0-9].*[.!?]$")

    def test_no_jargon(self):
        rows = [*market(), stock(), stock("B", kind="bank"), stock("X", company=0.0, price=0.0, half=-30.0, year=-40.0, pledge={"pledged_pct": 60.0}, traded_126=3)]
        for a in decide.judge(rows):
            for text in every_text(a):
                self.assertNotRegex(text, re.compile(r"\b(?:P/E|ROE|EBITDA|DMA|NPA|drawdown|volatility|momentum|percentile|liquidity|fundamentals|valuation)\b", re.I))


class SizeAndSelling(unittest.TestCase):
    def test_steps(self):
        self.assertEqual([decide.size(v) for v in (20000, 19999, 5000, 500, 499, 0)], ["Big", "Medium", "Medium", "Small", "Tiny", "Tiny"])
        self.assertEqual([decide.selling(v) for v in (5, 4.9, 0.5, 0.49, 0)], ["Easy", "OK", "OK", "Hard", "Hard"])

    def test_unknown_is_unknown(self):
        self.assertEqual([decide.size(None), decide.size(float("nan")), decide.selling(None), decide.selling("?")], [None] * 4)


class TrendInputs(unittest.TestCase):
    def panel(self, **columns):
        longest = max(len(v) for v in columns.values())
        index = pd.bdate_range(end=TODAY, periods=longest)
        return pd.DataFrame({k: [np.nan] * (longest - len(v)) + list(v) for k, v in columns.items()}, index=index, dtype=float)

    def test_returns_and_range(self):
        close = np.linspace(100, 200, 260)
        t = decide.trend_inputs(self.panel(UP=close)).loc["UP"]
        self.assertAlmostEqual(t["ret_6m"], (close[-1] / close[-126] - 1) * 100, places=2)
        self.assertAlmostEqual(t["ret_12m"], (close[-1] / close[-252] - 1) * 100, places=2)
        self.assertAlmostEqual(t["ret_1m"], (close[-1] / close[-22] - 1) * 100, places=2)
        self.assertEqual((t["sessions"], t["days_below_200dma"], bool(t["above_200dma"]), t["worst_fall_1y"]), (260, 0, True, 0.0))
        self.assertAlmostEqual(t["high_52w"], 200.0, places=2)

    def test_a_young_stock_has_no_long_numbers(self):
        t = decide.trend_inputs(self.panel(OLD=np.full(300, 5.0), HALF=np.linspace(10, 20, 126), NEW=np.linspace(10, 12, 125)))
        self.assertEqual(t["sessions"].to_dict(), {"OLD": 300, "HALF": 126, "NEW": 125})
        self.assertAlmostEqual(t.at["HALF", "ret_6m"], 100.0)
        self.assertTrue(pd.isna(t.at["NEW", "ret_6m"]) and pd.isna(t.at["HALF", "ret_12m"]) and pd.isna(t.at["HALF", "above_200dma"]))

    def test_days_without_a_trade_do_not_break_or_flatter_it(self):
        rng = np.random.default_rng(1)
        close = 100 * np.exp(np.cumsum(rng.normal(0, 0.03, 260)))
        gappy = close.copy()
        gappy[[-126, -252, -100, -50]] = np.nan
        t = decide.trend_inputs(self.panel(FULL=close, GAPPY=gappy))
        self.assertAlmostEqual(t.at["GAPPY", "ret_6m"], (close[-1] / close[-127] - 1) * 100, places=2)   # the last price known that day
        rare = np.where(np.arange(260) % 3 == 2, close, np.nan)
        rare[0] = close[0]
        t = decide.trend_inputs(self.panel(FULL=close, RARE=rare))
        self.assertGreater(t.at["RARE", "vol"], t.at["FULL", "vol"] * 1.3, "a stock that hardly trades must not look calm")

    def test_a_blank_last_day_keeps_the_last_price(self):
        close = list(np.linspace(100, 200, 260))
        t = decide.trend_inputs(self.panel(OTHER=close, STOPPED=[*close[:-1], np.nan]))
        self.assertAlmostEqual(t.at["STOPPED", "ret_6m"], (close[-2] / close[-126] - 1) * 100, places=2)
        self.assertEqual(t.at["STOPPED", "sessions"], 260)

    def test_days_under_the_long_average(self):
        close = [100.0] * 220 + [90.0] * 30
        t = decide.trend_inputs(self.panel(DOWN=close, FLAT=[7.3] * 250)).loc
        self.assertEqual((bool(t["DOWN"]["above_200dma"]), t["DOWN"]["days_below_200dma"]), (False, 30))
        self.assertEqual((bool(t["FLAT"]["above_200dma"]), t["FLAT"]["days_below_200dma"]), (True, 0))
        always = decide.trend_inputs(self.panel(SINKING=np.linspace(200, 100, 240))).loc["SINKING"]
        self.assertEqual(always["days_below_200dma"], 41)          # every day that has an average

    def test_worst_fall(self):
        t = decide.trend_inputs(self.panel(A=[100, 120, 60, 90, 130, 117])).loc["A"]
        self.assertAlmostEqual(t["worst_fall_1y"], -50.0)

    def test_stocks_that_never_traded_and_empty_tables(self):
        t = decide.trend_inputs(self.panel(A=[1.0, 2.0], GHOST=[np.nan, np.nan]))
        self.assertEqual(t.at["GHOST", "sessions"], 0)
        self.assertTrue(pd.isna(t.at["GHOST", "high_52w"]))
        self.assertEqual(len(decide.trend_inputs(pd.DataFrame())), 0)
        self.assertEqual(len(decide.trend_inputs(pd.DataFrame(columns=["A", "B"], dtype=float))), 2)

    def test_a_row_can_go_straight_into_a_record(self):
        t = decide.trend_inputs(self.panel(A=np.linspace(10, 20, 150))).loc["A"].to_dict()
        a = judge_one(stock() | t | {"symbol": "A"})
        self.assertIn(a["verdict"], ("BUY", "DON'T BUY"))
        self.assertFalse(any("NA" in x for x in every_text(a)))


class WithTheRealChecks(unittest.TestCase):
    def test_scores_from_factors_flow_through(self):
        good = {"sector": "Industrials", "industry": "Machinery", "revenue_growth": 0.3, "earnings_growth": 0.4, "profit_margin": 0.22, "free_cash_flow": 2e9,
                "total_revenue": 1e10, "debt_equity": 5.0, "current_ratio": 2.5, "roe": 0.26, "pe": 11.0, "peg": 0.6, "pb": 1.5, "ev_ebitda": 6.0, "ebitda": 3e9, "eps": 9.0}
        bad = good | {"revenue_growth": -0.2, "earnings_growth": -0.5, "profit_margin": 0.01, "free_cash_flow": -1e9, "debt_equity": 300.0, "current_ratio": 0.5,
                      "roe": 0.01, "pe": 90.0, "peg": 4.0, "pb": 14.0, "ev_ebitda": 40.0}
        middling = good | {"revenue_growth": 0.12, "earnings_growth": 0.05, "debt_equity": 60.0, "roe": 0.12, "pe": 22.0, "peg": 1.5, "pb": 4.0, "ev_ebitda": 13.0}
        rows = [stock("BAD", fields=bad, factors=factors.score_all(bad), half=-30.0, year=-30.0),
                *[stock(f"MID{i}", fields=middling, factors=factors.score_all(middling), half=float(-i), year=float(-i)) for i in range(30)]]
        a = judge_one(stock(fields=good, factors=factors.score_all(good)), rows)
        self.assertEqual(a["verdict"], "BUY")
        self.assertIn("₹26 a year for every ₹100", " ".join(a["pillars"]["company"]["good"]))
        worst = decide.judge([*rows, stock(fields=good, factors=factors.score_all(good))])[0]
        self.assertEqual(worst["code"], "WEAK")
        self.assertIn("Last quarter's sales were 20% lower than a year before.", worst["pillars"]["company"]["bad"])
        self.assertIn("Last quarter's profit was 50% lower than a year before.", worst["risks"])


class UnusualProfit(unittest.TestCase):
    """A cheap price that rests on one very good year is a trap for a long-term owner."""

    def risks(self, eps, years=(1e9, 1e9, 1e9, 1e9), **more):
        fields = stock()["fields"] | {"eps": eps, "shares": 1e8}
        accounts = [{"year": 2023 + i, "profit": p, "op_cash": 1e9} for i, p in enumerate(years)]
        a = judge_one(stock(fields=fields, years=accounts, **more))
        self.assertEqual(a["verdict"], "BUY")          # it warns, it never decides
        return [r for r in a["risks"] if "unusually high" in r]

    def test_three_times_the_usual_profit_is_a_warning_with_both_numbers(self):
        self.assertEqual(self.risks(eps=30.0), [
            "Its profit is unusually high now: ₹300 crore in a year, when ₹100 crore was normal over the last 4 years. "
            "If that doesn't last, the price is not as low as it looks."])

    def test_ordinary_growth_is_not(self):
        self.assertEqual(self.risks(eps=19.0), [])

    def test_a_one_time_gain_is_a_risk_with_its_size(self):
        fields = stock()["fields"] | {"shares": 1e8, "eps": 13.0, "one_time_gain": 1.5e9}
        self.assertIn("₹150 crore of its yearly profit did not come from its business", " ".join(judge_one(stock(fields=fields))["risks"]))
        self.assertNotIn("did not come", " ".join(judge_one(stock(fields=fields | {"one_time_gain": 1e8}))["risks"]))

    def test_nothing_is_said_when_the_usual_profit_cannot_be_known(self):
        self.assertEqual(self.risks(eps=30.0, years=(1e9, 1e9)), [])
        self.assertEqual(self.risks(eps=30.0, years=(1e9, None, 1e9, 1e9)), [])
        self.assertEqual(self.risks(eps=None), [])
        self.assertEqual(self.risks(eps=30.0, years=(-9e9, 1e9, 1e9, 1e9)), [])

if __name__ == "__main__":
    unittest.main()
