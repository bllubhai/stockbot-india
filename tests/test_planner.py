"""The money plan: the order of the steps, how much may go into shares, and what charges do."""

import random
import re
import unittest
from datetime import date, datetime
from unittest import mock

from core import money_profile, paths, planner

NOW = datetime(2026, 12, 28, 20, 0, tzinfo=paths.IST)
ANSWERS = {"spend": 12000.0, "steady": True, "emergency": 36000.0, "loans": 0.0, "now": 45000.0, "monthly": None,
           "goal": "house", "when": "2034-12-28", "feel": "more", "order_charge": 0.0}


class Case(unittest.TestCase):
    def setUp(self):
        self.today(NOW)

    def today(self, moment):
        patch = mock.patch.object(paths, "now_ist", lambda: moment)
        patch.start()
        self.addCleanup(patch.stop)

    def plan(self, **changes):
        return planner.plan({**ANSWERS, **changes})

    @staticmethod
    def amounts(plan):
        return {step["title"]: step["amount"] for step in plan["steps"]}

    @staticmethod
    def step(plan, words):
        return next(step for step in plan["steps"] if words in step["title"])


class WorkedExamples(Case):
    """Four people with ₹45,000."""

    def test_savings_ready_eight_years_high_risk(self):
        plan = self.plan()
        self.assertEqual(self.amounts(plan), {
            "Pay off costly loans": 0, "Fill your emergency fund": 0,
            "Put the main part in an index fund": 36000, "Shares you pick": 9000})
        self.assertEqual([step["done"] for step in plan["steps"]], [True, True, False, False])
        self.assertEqual((plan["stock_money"], plan["stock_share_pct"], plan["max_per_stock"], plan["max_stocks"]), (9000, 20, 2250, 4))
        self.assertEqual(plan["headline"], "Put most of it in an index fund, and up to ₹9,000 in shares you pick.")
        self.assertEqual((plan["warnings"], plan["why_no_shares"]), ([], None))

    def test_the_same_with_medium_risk(self):
        plan = self.plan(feel="wait")
        self.assertEqual(self.amounts(plan), {
            "Pay off costly loans": 0, "Fill your emergency fund": 0, "Keep a part safe": 13500,
            "Put the main part in an index fund": 27000, "Shares you pick": 4500})
        self.assertEqual((plan["stock_money"], plan["stock_share_pct"], plan["max_per_stock"], plan["max_stocks"]), (4500, 10, 2250, 2))
        self.assertIn("because a big fall would worry you", self.step(plan, "Shares")["why"])

    def test_no_emergency_fund_means_no_shares_yet(self):
        plan = self.plan(emergency=0.0)
        self.assertEqual(self.amounts(plan), {
            "Pay off costly loans": 0, "Fill your emergency fund": 36000, "Put the rest in an index fund": 9000, "Shares you pick": 0})
        self.assertFalse(self.step(plan, "emergency")["done"])
        self.assertEqual((plan["stock_money"], plan["stock_share_pct"], plan["max_per_stock"], plan["max_stocks"]), (0, 0, 0, 0))
        self.assertEqual(plan["headline"], "Fill your emergency fund first. No shares yet.")
        self.assertIn("₹12,000 a month for 3 months is ₹36,000", self.step(plan, "emergency")["why"])
        self.assertIn("Finish the steps above first. With less than about ₹20,000 left to invest", self.step(plan, "Shares")["why"])

    def test_money_needed_in_two_years_is_kept_safe(self):
        plan = self.plan(when="2028-12-28")
        self.assertEqual(self.amounts(plan), {
            "Pay off costly loans": 0, "Fill your emergency fund": 0, "Keep this money safe": 45000, "Shares you pick": 0})
        self.assertEqual(plan["headline"], "Keep this money safe. You need it in 2 years.")
        self.assertEqual(plan["stock_money"], 0)


class HowMuchRisk(Case):
    def test_the_lower_of_what_they_can_and_want_decides(self):
        years = {"2029-12-27": 0, "2030-06-30": 0, "2031-12-27": 0, "2031-12-28": 10, "2033-12-27": 10, "2033-12-28": 20, "2060-01-01": 20}
        for when, can in years.items():
            for feel, want in {"sell": 0, "wait": 10, "more": 20}.items():
                for steady, income in {True: 20, False: 10}.items():
                    with self.subTest(when=when, feel=feel, steady=steady):
                        plan = self.plan(when=when, feel=feel, steady=steady, emergency=72000.0)
                        self.assertEqual(plan["stock_share_pct"], min(can, want, income))
                        self.assertEqual(plan["stock_money"], 45000 * min(can, want, income) / 100)

    def test_nothing_goes_into_the_market_for_less_than_three_years(self):
        self.assertEqual(self.step(self.plan(when="2029-12-27"), "safe")["amount"], 45000)
        self.assertEqual(self.step(self.plan(when="2029-12-28"), "index fund")["amount"], 18000)

    def test_a_deposit_has_to_end_in_time(self):
        for when, fixed, recurring in (("2027-01-20", False, False), ("2027-04-28", True, False), ("2027-06-28", True, True), ("2026-12-01", False, False)):
            with self.subTest(when):
                plan = self.plan(when=when, monthly=5000.0)
                self.assertEqual("fixed deposit that ends before" in self.step(plan, "safe")["why"], fixed)
                self.assertEqual("recurring deposit" in self.step(plan, "Every month")["why"], recurring)
                self.assertIn("savings account", self.step(plan, "Every month")["why"])

    def test_someone_who_would_sell_gets_no_plan_full_of_shares(self):
        plan = self.plan(feel="sell")
        self.assertEqual((self.step(plan, "safe")["amount"], self.step(plan, "index fund")["amount"]), (27000, 18000))
        self.assertIn("You said you would sell", self.step(plan, "Shares")["why"])

    def test_money_without_a_day_may_wait_long(self):
        self.assertEqual(self.plan(goal="grow", when=None)["stock_share_pct"], 20)

    def test_the_reason_for_a_small_share_is_the_one_that_holds_it_back(self):
        why = lambda **changes: self.step(self.plan(**changes), "Shares")["why"]
        self.assertIn("because you need the money in 5 years and 3 months", why(when="2032-03-30"))
        self.assertIn("because your income changes from month to month", why(steady=False, emergency=72000.0))

    def test_a_leap_day(self):
        self.today(datetime(2028, 2, 29, 12, 0, tzinfo=paths.IST))
        self.assertEqual(self.plan(when="2033-02-28")["stock_share_pct"], 0)
        self.assertEqual(self.plan(when="2033-03-01")["stock_share_pct"], 10)

    def test_a_day_that_has_passed(self):
        plan = self.plan(when="2026-12-01")
        self.assertIn("has come", plan["headline"])
        self.assertEqual(self.step(plan, "safe")["amount"], 45000)
        self.assertIn("you need this money now", plan["why_no_shares"])


class TheOrder(Case):
    def test_loans_then_the_fund_then_everything_else(self):
        plan = self.plan(loans=10000.0, emergency=16000.0)
        self.assertEqual(self.amounts(plan), {
            "Pay off costly loans": 10000, "Fill your emergency fund": 20000, "Put the rest in an index fund": 15000, "Shares you pick": 0})
        self.assertEqual(plan["headline"], "Pay off your costly loans first. No shares yet.")

    def test_what_comes_after_the_first_steps(self):
        plan = self.plan(now=100_000.0, emergency=0.0)
        self.assertEqual((plan["stock_money"], self.step(plan, "index fund")["amount"]), (0, 64000))
        self.assertIn("Finish the steps above first. Then change your answers: up to 20% of the rest can go here.", self.step(plan, "Shares")["why"])

    def test_loans_bigger_than_the_money(self):
        plan = self.plan(loans=80000.0, emergency=0.0, monthly=5000.0)
        self.assertEqual(self.amounts(plan), {"Pay off costly loans": 45000, "Fill your emergency fund": 0, "Shares you pick": 0, "Every month": 5000})
        self.assertIn("leaves ₹35,000 to pay back", self.step(plan, "loans")["why"])
        self.assertIn("comes after the loans", self.step(plan, "emergency")["why"])
        self.assertEqual(self.step(plan, "Every month")["why"],
                         "Use it for the loans first, then for the emergency fund. That takes at least 14 months, depending on the interest.")

    def test_paying_back_loans_is_never_promised_too_early(self):
        def months(left, rate, monthly):
            count = 0
            while left > 0 and count < 2000:
                left, count = left * (1 + rate / 1200) - monthly, count + 1
            return count
        for left, monthly in ((300, 5000), (5000, 5000), (35000, 5000), (200000, 5000), (500000, 10000), (99000, 1000)):
            with self.subTest(left=left, monthly=monthly):
                why = self.step(self.plan(loans=45000.0 + left, monthly=float(monthly)), "Every month")["why"]
                said, unit = re.search(r"at least (\d+) (month)|more than (\d+) (year)", why).group(1, 3)
                least = int(said) if said else int(unit) * 12
                fastest = months(left, 12, monthly)
                self.assertTrue(max(1, fastest - (1 if said else 12)) <= least <= fastest <= months(left, 24, monthly), (least, fastest))

    def test_too_little_to_ever_pay_back_the_loans(self):
        # 35,000 at 12% costs 350 a month before anything is paid back.
        why = self.step(self.plan(loans=80000.0, monthly=350.0), "Every month")["why"]
        self.assertIn("interest alone is more than ₹350 a month, so this can never pay them off", why)
        self.assertNotIn("months", why)

    def test_an_income_that_changes_needs_a_bigger_fund(self):
        plan = self.plan(steady=False)
        self.assertEqual(self.step(plan, "emergency")["amount"], 36000)
        self.assertIn("for 6 months is ₹72,000, and you have ₹36,000", self.step(plan, "emergency")["why"])
        self.assertEqual(plan["stock_money"], 0)

    def test_monthly_money_fills_the_fund_first(self):
        plan = self.plan(now=30000.0, emergency=0.0, monthly=5000.0)
        self.assertIn("₹6,000 is still missing", self.step(plan, "emergency")["why"])
        self.assertIn("until that is full, in about 2 months", self.step(plan, "Every month")["why"])
        for monthly, time in ((9000.0, "in about 1 month."), (6000 / 36, "in about 36 months."), (6000 / 37, "in more than 3 years."),
                              (6000 / 48, "in more than 3 years."), (6000 / 49, "in more than 4 years.")):
            self.assertIn(time, self.step(self.plan(now=30000.0, emergency=0.0, monthly=monthly), "Every month")["why"])

    def test_monthly_money_is_split_like_the_rest(self):
        self.assertIn("₹3,500 into an index fund and ₹1,500 into a recurring deposit", self.step(self.plan(feel="wait", monthly=5000.0), "Every month")["why"])
        self.assertIn("Keep it safe too", self.step(self.plan(when="2028-01-01", monthly=5000.0), "Every month")["why"])

    def test_only_monthly_money(self):
        plan = self.plan(now=0.0, monthly=5000.0)
        self.assertEqual(plan["headline"], "Start with an index fund. Shares you pick can come later.")
        self.assertEqual(self.amounts(plan), {"Pay off costly loans": 0, "Fill your emergency fund": 0, "Shares you pick": 0, "Every month": 5000})

    def test_an_index_fund_is_explained_exactly_once(self):
        for changes in ({}, {"now": 0.0}, {"now": 0.0, "feel": "wait"}, {"now": 36000.0, "emergency": 0.0}, {"feel": "sell"}):
            with self.subTest(changes):
                told = " ".join(step["why"] for step in self.plan(**{"monthly": 5000.0, **changes})["steps"])
                self.assertEqual(told.count("A Nifty 50 index fund owns"), 1)

    def test_a_reason_that_stays_is_named_before_a_step_that_ends(self):
        self.assertIn("in 2 years", self.plan(when="2028-12-28", emergency=0.0)["why_no_shares"])
        self.assertEqual(self.plan(emergency=0.0)["why_no_shares"], "first fill your emergency fund")

    def test_too_little_money_to_split(self):
        self.assertEqual(self.plan(now=19900.0)["stock_money"], 0)
        self.assertIn("less than about ₹20,000", self.plan(now=19900.0)["why_no_shares"])
        self.assertEqual(self.plan(now=20000.0)["max_per_stock"], 1000)

    def test_a_lot_of_money_goes_into_at_most_ten_companies(self):
        plan = self.plan(now=1_000_000.0)
        self.assertEqual((plan["stock_money"], plan["max_per_stock"], plan["max_stocks"]), (200000, 50000, 10))
        self.assertIn("10 companies in different kinds of business, about ₹20,000 each", self.step(plan, "Shares")["why"])

    def test_a_part_is_in_full_rupees(self):
        self.assertEqual(planner.parts(8000), (3, 2666))
        self.assertEqual(planner.parts(0), (0, 0))


class Charges(Case):
    def test_added_up_by_hand(self):
        # ₹10,000 bought and sold again at ₹20 an order. Tax 10 + 10, stamp 1.50, NSE 0.307 twice, SEBI 0.01 twice,
        # broker 20 twice, 18% GST on the last three together, and 15.34 for taking the shares out of the account.
        by_hand = 20 + 1.5 + 0.614 + 0.02 + 40 + 0.18 * (0.614 + 0.02 + 40) + 15.34
        self.assertAlmostEqual(planner.round_trip(10000, 20), by_hand, places=6)
        self.assertAlmostEqual(planner.round_trip(2250), 20.35, places=2)

    def test_cheap_from_is_where_one_percent_begins(self):
        for order_charge in (0, None, 5, 20, 50):
            with self.subTest(order_charge):
                least = planner.cheap_from(order_charge)
                self.assertLessEqual(planner.round_trip_pct(least, order_charge), 1)
                self.assertGreater(planner.round_trip_pct(least - 100, order_charge), 1)

    def test_the_owner_is_warned_above_one_percent_in_rupees(self):
        self.assertEqual(self.plan(order_charge=0.0)["warnings"], [])
        warning, = self.plan(order_charge=20.0)["warnings"]
        self.assertIn("Buying shares for ₹2,250 and selling them later costs about ₹68, 3% of the money.", warning)
        self.assertIn("a broker that takes nothing for each order it would be about ₹20", warning)
        warning, = self.plan(now=25000.0)["warnings"]
        self.assertIn("From about ₹2,000 for each purchase it is 1% or less.", warning)

    def test_an_unknown_charge_is_not_called_free(self):
        warning, = self.plan(order_charge=None)["warnings"]
        self.assertEqual(warning, "Look up what your broker takes for each order. If it is ₹20, buying shares for ₹2,250 and selling them later costs 3% of the money.")
        self.assertIn("plus what your broker takes", self.plan(order_charge=None, now=25000.0)["warnings"][0])
        self.assertEqual(self.plan(order_charge=None, now=1_000_000.0)["warnings"], [], "₹20 an order is little next to ₹20,000")

    def test_no_word_about_charges_without_shares(self):
        self.assertEqual(self.plan(order_charge=20.0, feel="sell")["warnings"], [])


class AnyAnswers(Case):
    """What has to be true whatever somebody answers."""

    def answers(self, dice):
        options = {q["id"]: [option["value"] for option in q["options"]] for q in money_profile.QUESTIONS if "options" in q}
        money = lambda most: dice.choice((0, dice.randrange(most), round(dice.random() * most, 2)))
        answers = {
            "spend": dice.choice((1, 500, 12000, 87654.32)), "steady": dice.random() < 0.6, "emergency": money(400000), "loans": money(60000) * (dice.random() < 0.3),
            "now": money(3_000_000), "monthly": dice.choice((None, 0, 1, 4999.5)), "goal": dice.choice(options["goal"]),
            "when": f"{dice.randrange(2027, 2050)}-{dice.randrange(1, 13):02d}-{dice.randrange(1, 29):02d}", "feel": dice.choice(options["feel"]),
            "order_charge": dice.choice((None, 0, 15.93, 20, 999))}
        if answers["goal"] == "grow" and dice.random() < 0.5:
            answers["when"] = None
        if not answers["now"] and not answers["monthly"]:
            answers["now"] = 45000
        return answers

    def test_the_limits_always_hold_and_the_words_are_whole(self):
        dice = random.Random(7)
        with_shares = 0
        for _ in range(4000):
            answers = self.answers(dice)
            self.assertEqual(money_profile.problems(answers), [], answers)
            plan = planner.plan(answers)
            with self.subTest(answers=answers):
                steps = {step["title"]: step["amount"] for step in plan["steps"] if step["title"] != "Every month"}
                self.assertAlmostEqual(sum(steps.values()), answers["now"], places=4)
                self.assertTrue(all(amount >= 0 for amount in steps.values()))
                self.assertEqual(steps["Shares you pick"], plan["stock_money"])
                self.assertLessEqual(plan["stock_money"], answers["now"] * plan["stock_share_pct"] / 100)
                self.assertLessEqual(plan["max_per_stock"], answers["now"] * 0.05)
                self.assertEqual(plan["stock_money"] > 0, plan["why_no_shares"] is None)
                if plan["stock_money"]:
                    with_shares += 1
                    fund = answers["spend"] * (3 if answers["steady"] else 6)
                    self.assertTrue(not answers["loans"] and answers["emergency"] >= fund and answers["feel"] != "sell")
                    self.assertTrue(answers["when"] is None or answers["when"] >= date(2031, 12, 28).isoformat())
                    self.assertTrue(1 <= plan["max_stocks"] <= 10)
                    self.assertLessEqual(plan["stock_money"] / plan["max_stocks"], plan["max_per_stock"])
                for text in [plan["headline"], *plan["warnings"], *(step["why"] for step in plan["steps"])]:
                    self.assertRegex(text, r"^[A-Z₹].*\.$")
                    self.assertNotRegex(text, r"None|nan|inf\b|  |₹-|₹0(?!\.[1-9])|\b1 (months|companies|years)\b|\.\.", re.I)
        self.assertGreater(with_shares, 300)


if __name__ == "__main__":
    unittest.main()
