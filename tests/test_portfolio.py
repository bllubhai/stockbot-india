"""How much of a stock is suggested: never more than the plan, the money or the market allows,
and always with the reason."""

import json
import math
import random
import re
import shutil
import tempfile
import unittest
from datetime import datetime
from unittest import mock

from core import paths, planner, portfolio, sell_rules, universe
from core.factors import grouped

NOW = datetime(2026, 12, 28, 20, 0, tzinfo=paths.IST)
# The plan for these answers: ₹9,000 for shares in 4 companies, ₹2,250 for each.
PLAN = {"spend": 12000.0, "steady": True, "emergency": 36000.0, "loans": 0.0, "now": 45000.0, "monthly": None,
        "goal": "house", "when": "2034-12-28", "feel": "more", "order_charge": 0.0, "saved_at": "2026-12-01T10:00:00+05:30"}
INVITATION = "Fill in the Money plan to get an amount that fits you."


def stock(symbol="ABC", price=350.5, **more):
    return {"symbol": symbol, "name": f"{symbol} Limited", "sector": "Technology", "price": price, "turnover_cr": 88.0,
            "size": "Medium", "selling": "Easy", "verdict": "BUY", "code": "OK", **more}


def owned(symbol="ABC", invested=1000.0, value=None, **more):
    return {"symbol": symbol, "name": f"{symbol} Limited", "qty": 5, "invested": invested,
            "value": invested if value is None else value, **more}


class Case(unittest.TestCase):
    def setUp(self):
        folder, before = tempfile.mkdtemp(), paths.data()
        paths.set_data_root(folder)
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        self.addCleanup(paths.set_data_root, before)
        self.patch(paths, "now_ist", lambda: NOW)

    def patch(self, *args):
        patch = mock.patch.object(*args)
        patch.start()
        self.addCleanup(patch.stop)

    def suggest(self, it=None, profile=PLAN, positions=(), **more):
        advice = portfolio.suggest_amount(it or stock(), profile, list(positions), **more)
        json.dumps(advice, allow_nan=False)
        self.assertEqual(set(advice), {"shares", "amount", "cost", "cost_pct", "why", "warnings"})
        return advice


class WithAPlan(Case):
    def test_whole_shares_within_the_part_for_one_company(self):
        advice = self.suggest()
        self.assertEqual((advice["shares"], advice["amount"]), (6, 2103.0))
        self.assertTrue(advice["why"].startswith("6 shares, about ₹2,103, would fit your money plan: about ₹2,250 for each company."))
        self.assertEqual(self.suggest(stock(price=750.0))["shares"], 3)
        self.assertEqual(self.suggest(stock(price=2250.0))["why"][:21], "1 share, about ₹2,250")

    def test_one_share_that_costs_more_than_the_part(self):
        advice = self.suggest(stock(price=4120.0))
        self.assertEqual((advice["shares"], advice["amount"], advice["cost"]), (0, 0, None))
        self.assertEqual(advice["why"], "Your money plan has at most ₹2,250 for one company. One share costs ₹4,120, so StockBot suggests none.")
        self.assertIn("One share costs ₹2,250.40, so StockBot suggests none.", self.suggest(stock(price=2250.4))["why"], "not 'at most ₹2,250, and it costs ₹2,250'")

    def test_the_first_share_may_cost_more_than_an_equal_part(self):
        # ₹1,00,000: eight parts of ₹2,500, but the plan page says that one company may get up to ₹5,000.
        plan = {**PLAN, "now": 100_000.0}
        for price, shares in ((900.0, 2), (2500.0, 1), (2501.0, 1), (3000.0, 1), (5000.0, 1), (5000.5, 0)):
            self.assertEqual(self.suggest(stock(price=price), plan)["shares"], shares, price)
        self.assertTrue(self.suggest(stock(price=3000.0), plan)["why"].startswith("1 share, about ₹3,000, would fit your money plan: at most ₹5,000 in one company."))
        second = self.suggest(stock(price=2500.0), plan, [owned(invested=2500.0)])
        self.assertEqual((second["shares"], second["why"]), (0, "You already have ₹2,500 in it. Your money plan has about ₹2,500 for each company. So StockBot suggests no more now."))
        self.assertEqual(self.suggest(stock(price=3000.0), plan, [owned(invested=1000.0)])["shares"], 0, "only the first one may")
        last = self.suggest(stock(price=3000.0), plan, [owned(f"S{i}", 3000.0) for i in range(6)])
        self.assertIn("Only ₹2,000 of that is left, and one share costs ₹3,000, so StockBot suggests no more now.", last["why"])

    def test_the_most_on_the_plan_page_is_the_most_here(self):
        for now in (20_000.0, 45_000.0, 60_000.0, 123_456.0, 1_000_000.0):
            for feel in ("wait", "more"):
                plan = {**PLAN, "now": now, "feel": feel}
                most = planner.plan(plan)["max_per_stock"]
                self.assertEqual([self.suggest(stock(price=price), plan)["shares"] for price in (float(most), most + 0.05)], [1, 0])

    def test_a_plan_without_shares_says_what_comes_first(self):
        for change, reason in (({"emergency": 0.0}, "first fill your emergency fund"), ({"loans": 5000.0}, "first pay off your costly loans"),
                               ({"when": "2028-12-28"}, "in 2 years"), ({"feel": "sell"}, "you would sell after a big fall")):
            with self.subTest(change):
                advice = self.suggest(profile={**PLAN, **change})
                self.assertEqual((advice["shares"], advice["amount"]), (0, 0))
                self.assertIn(reason, advice["why"])

    def test_a_lot_of_money_is_not_put_into_four_companies(self):
        self.assertEqual(self.suggest(stock(price=100.0), {**PLAN, "now": 1_000_000.0})["amount"], 20000)

    def test_the_plans_own_amounts_do_not_bring_a_warning_about_charges(self):
        for now in (60_000.0, 80_000.0, 100_000.0, 150_000.0, 400_000.0):
            for feel in ("wait", "more"):
                for price in (12.3, 350.5, 499.0):
                    self.assertEqual(self.suggest(stock(price=price), {**PLAN, "now": now, "feel": feel})["warnings"], [], (now, feel, price))

    def test_a_price_that_fits_to_the_last_paisa(self):
        # 1,100 / 2.2 is a hair under 500 for a computer.
        self.assertEqual(self.suggest(stock(price=2.2), {**PLAN, "now": 22000.0})["shares"], 500)

    def test_an_old_plan_is_mentioned(self):
        warning, = self.suggest(profile={**PLAN, "saved_at": "2025-11-01T10:00:00+05:30"})["warnings"]
        self.assertIn("more than a year old", warning)


class WithoutAPlan(Case):
    def test_a_careful_amount_and_one_invitation(self):
        advice = self.suggest(profile=None)
        self.assertEqual((advice["shares"], advice["amount"]), (7, 2453.5))
        self.assertTrue(advice["why"].startswith("7 shares, about ₹2,454, would be a careful amount."))
        for it in (stock(), stock(price=4120.0), stock(verdict="DON'T BUY", code="WEAK"), stock(turnover_cr=0.001)):
            why = self.suggest(it, profile=None)["why"]
            self.assertTrue(why.endswith(INVITATION))
            self.assertEqual(why.count("Money plan"), 1)
        self.assertNotIn(INVITATION, self.suggest()["why"])

    def test_the_brokers_part_is_not_known(self):
        self.assertIn("about ₹21 in charges, plus what your broker takes for each order.", self.suggest(profile=None)["why"])


class AlreadyOwned(Case):
    def test_what_they_have_counts(self):
        advice = self.suggest(positions=[owned(invested=1051.5)])
        self.assertEqual(advice["shares"], 3)
        self.assertTrue(advice["why"].startswith("You already have ₹1,052 in it. 3 more shares, about ₹1,052, would still fit"))

    def test_enough_of_it(self):
        for position in (owned(invested=2250.0), owned(invested=1000.0, value=2600.0), owned(invested=9000.0)):
            advice = self.suggest(positions=[position])
            self.assertEqual(advice["shares"], 0)
            self.assertIn("StockBot suggests no more now", advice["why"])

    def test_a_fall_does_not_make_room_for_more(self):
        advice = self.suggest(positions=[owned(invested=2250.0, value=900.0)])
        self.assertEqual(advice["shares"], 0)
        self.assertIn("You already put ₹2,250 into it.", advice["why"], "they don't have that much in it any more")
        self.assertIn("You already put ₹9,000 into shares.", self.suggest(positions=[owned("S1", 9000.0, 4000.0)])["why"])

    def test_too_little_is_left_for_one_more_share(self):
        why = self.suggest(positions=[owned(invested=1900.0)])["why"]
        self.assertIn("Only ₹350 of that is left, and one share costs ₹350.50", why)
        self.assertNotIn("is left", self.suggest(positions=[owned(invested=2249.5)])["why"], "half a rupee is nothing")
        self.assertIn("too little to be worth the charges", self.suggest(stock(price=10.0), positions=[owned(invested=1900.0)])["why"])

    def test_a_position_without_a_price_counts_with_what_was_paid(self):
        for unknown in (None, float("nan")):
            position = {**owned(invested=2250.0), "value": unknown}
            self.assertEqual(self.suggest(positions=[position])["shares"], 0)
            # ₹1,000 that became ₹5,000, and ₹4,000 that nobody can price: ₹9,000 in all, so the plan is full.
            self.assertEqual(self.suggest(positions=[owned("S1", 1000.0, 5000.0), {**owned("S2", 4000.0), "value": unknown}])["shares"], 0)

    def test_a_stock_that_changed_its_symbol_is_the_same_stock(self):
        self.patch(universe, "resolve", lambda symbol: {"OLDNAME": "NEWNAME"}.get(symbol, symbol))
        self.assertEqual(self.suggest(stock("NEWNAME"), positions=[owned("OLDNAME", 2250.0)])["shares"], 0)

    def test_the_money_for_all_shares_is_used_up(self):
        positions = [owned(f"S{i}", 2250.0) for i in range(4)]
        advice = self.suggest(positions=positions)
        self.assertEqual(advice["shares"], 0)
        self.assertIn("You already have ₹9,000 in shares. Your money plan has ₹9,000 for shares.", advice["why"])
        advice = self.suggest(positions=[*positions[:2], owned("S2", 2250.0, 3250.0)])
        self.assertEqual((advice["shares"], advice["amount"]), (3, 1051.5))
        self.assertIn("₹1,250 of it is left", advice["why"])

    def test_more_in_shares_than_in_the_whole_plan(self):
        advice = self.suggest(positions=[owned("S1", 20000.0, 46000.0)])
        self.assertIn("worth more than all the money in your money plan", advice["warnings"][0])
        self.assertEqual(self.suggest(positions=[owned("S1", 50000.0, 20000.0)])["warnings"], [], "₹20,000 is not more than ₹45,000")

    def test_without_a_plan_they_get_a_little_more_at_most(self):
        self.assertEqual(self.suggest(profile=None, positions=[owned(invested=5000.0)])["shares"], 0)
        self.assertEqual(self.suggest(stock(price=100.0), profile=None, positions=[owned(invested=1000.0)])["shares"], 15)

    def test_the_same_kind_of_business(self):
        positions = [owned("BANKA", sector="Banks and finance"), owned("SOFT", sector="Technology")]
        warning, = self.suggest(positions=positions)["warnings"]
        self.assertEqual(warning, "You already own SOFT in the same kind of business (Technology). A bad year there would hit both.")
        self.assertEqual(self.suggest(stock(sector=None), positions=[owned("X", sector=None)])["warnings"], [])
        more = self.suggest(positions=[owned("ABC", 100.0, sector="Technology")])
        self.assertEqual((more["shares"], more["warnings"]), (6, []), "more of a stock is not a second one of its kind")

    def test_the_kind_of_business_comes_from_the_newest_update(self):
        # Positions from my_stocks carry no kind of business of their own.
        paths.write_json(paths.data("last_scan.json"), {"schema": 3, "stocks": [stock("SOFT")]})
        self.assertIn("You already own SOFT", self.suggest(positions=[owned("SOFT")])["warnings"][0])

    def test_no_more_of_a_stock_that_says_sell(self):
        # A company in serious trouble can still rank as a BUY for others. The two answers must not disagree here.
        for answer, code in (("SELL", "DANGER"), ("WATCH", "CHECK_PRICE"), ("WATCH", "NSE_WATCHES")):
            with self.subTest(code):
                advice = self.suggest(positions=[owned(answer={"answer": answer, "code": code, "headline": "Here is why."})])
                self.assertEqual((advice["shares"], advice["amount"]), (0, 0))
                self.assertEqual(advice["why"], f"You own it, and StockBot says {answer}: Here is why.")
        for answer in ({"answer": "WATCH", "code": "LOSS", "headline": "Down 21%."}, {"answer": "KEEP", "code": "OK", "headline": "Fine."}, None):
            self.assertEqual(self.suggest(positions=[owned(answer=answer)])["shares"], 3)

    def test_the_sell_rules_name_these_reasons_the_same_way(self):
        position = {**owned(), "price": 100.0, "avg_now_terms": 100.0}
        watched = {"flags": [{"code": "ASM_LONG", "level": "block", "text": "NSE is watching it."}]}
        mistyped = {**position, "avg_now_terms": 200.0, "avg_at_most": 105.0, "doubts": ["You wrote ₹200, but it traded near ₹105."]}
        self.assertEqual({sell_rules.decide(position, None, None, watched)["code"],
                          sell_rules.decide(mistyped, {"above_200dma": False}, None, {})["code"]}, set(portfolio._NOT_MORE))

    def test_no_more_of_a_stock_that_is_a_big_part_already(self):
        # My stocks says so too, but often only as its second reason. Both have to draw the line in the same place.
        plan, lines = {**PLAN, "now": 1_000_000.0}, set()
        for others in (4, 5, 9):
            for worth in (900.0, 1200.0, 1300.0, 2200.0, 2300.0, 6000.0):
                positions = [owned("ABC", worth * 1.3, worth), *(owned(f"S{i}", 1000.0) for i in range(others))]
                weight = 100 * worth / (worth + 1000 * others)
                says = sell_rules.decide({**positions[0], "price": 77.0, "avg_now_terms": 100.0, "weight_pct": weight, "stocks_owned": others + 1}, None, None, {})
                self.assertEqual(says["code"], "LOSS")
                advice = self.suggest(profile=plan, positions=[{**positions[0], "answer": says}, *positions[1:]])
                too_much = any("of all the money you have in shares" in why for why in says["why"])
                self.assertEqual(advice["shares"] == 0, too_much, (others, worth))
                lines.add(too_much)
        self.assertEqual(lines, {True, False})
        self.assertEqual(advice["why"], "You own it, and it is more than 20% of all your money in shares. One bad surprise there would hurt a lot, so StockBot suggests no more now.")

    def test_as_many_companies_as_the_plan_has(self):
        four = [owned(f"S{i}", 1000.0) for i in range(4)]
        advice = self.suggest(positions=four)
        self.assertEqual((advice["shares"], advice["why"]),
                         (0, "You already own 4 companies, and your money plan has 4 at most, so StockBot suggests no new one now."))
        self.assertEqual(self.suggest(stock(verdict="DON'T BUY", code="WEAK"), positions=four)["why"],
                         "StockBot would not buy this stock now. You already own 4 companies, and your money plan has 4 at most.")
        self.assertEqual(self.suggest(stock("S1"), positions=four)["shares"], 3, "more of one they have is not a new one")
        self.assertEqual(self.suggest(positions=four[1:])["shares"], 6)

    def test_many_companies_without_a_plan_are_a_warning(self):
        advice = self.suggest(profile=None, positions=[owned(f"S{i}", 1000.0) for i in range(11)])
        self.assertEqual((advice["shares"], advice["warnings"]), (7, ["You already own 11 companies, and more are hard to keep an eye on."]))

    def test_only_the_three_most_useful_warnings(self):
        advice = self.suggest(stock(price=45.0, turnover_cr=0.0085, selling="Hard"), None, [owned(f"S{i}", 1000.0, sector="Technology") for i in range(11)])
        for warning, says in zip(advice["warnings"], ("Charges are high", "Few people trade it", "in the same kind of business"), strict=True):
            self.assertIn(says, warning)


class HardToSell(Case):
    def test_never_more_than_two_percent_of_a_normal_day(self):
        advice = self.suggest(stock(price=45.0, turnover_cr=0.0085, selling="Hard"))
        self.assertEqual((advice["shares"], advice["amount"]), (37, 1665.0))         # 2% of ₹85,000 is ₹1,700
        self.assertIn("Only about ₹85,000 of its shares are traded on a normal day", advice["why"])
        self.assertTrue(any("limit order" in warning for warning in advice["warnings"]))

    def test_what_they_have_counts_here_too(self):
        advice = self.suggest(stock(price=45.0, turnover_cr=0.0085, selling="Hard"), positions=[owned(invested=1700.0)])
        self.assertEqual(advice["shares"], 0)
        self.assertIn("could be hard to sell again", advice["why"])

    def test_so_little_trade_that_nothing_is_careful(self):
        nobody = "Hardly anybody trades it. It could be very hard to sell again. So StockBot suggests none."
        for traded, price, says in ((0.0, 5.0, nobody), (0.0001, 5.0, nobody), (0.0001, 90.0, nobody),
                                    (0.002, 5.0, "Only about ₹20,000 of its shares are traded on a normal day. More than about ₹400 could be hard to sell again. "
                                                 "That is too little to be worth the charges, so StockBot suggests none.")):
            with self.subTest(traded=traded, price=price):
                advice = self.suggest(stock(price=price, turnover_cr=traded, selling="Hard"))
                self.assertEqual((advice["shares"], advice["why"]), (0, says))

    def test_unknown_trade_is_not_called_easy(self):
        for unknown in (None, float("nan")):
            advice = self.suggest(stock(turnover_cr=unknown, selling=None))
            self.assertEqual(advice["shares"], 6)
            self.assertIn("doesn't know how much of it is traded", advice["warnings"][0])


class Refused(Case):
    def test_dont_buy_means_no_shares_but_the_most_is_named(self):
        advice = self.suggest(stock(verdict="DON'T BUY", code="WEAK"))
        self.assertEqual((advice["shares"], advice["amount"]), (0, 0))
        self.assertEqual(advice["why"], "StockBot would not buy this stock now. If you still want it, buy at most 6 shares, about ₹2,103.")

    def test_dont_buy_and_too_expensive(self):
        self.assertEqual(self.suggest(stock(price=4120.0, verdict="DON'T BUY", code="WEAK"))["why"],
                         "StockBot would not buy this stock now. Your money plan has at most ₹2,250 for one company, and one share costs ₹4,120.")
        self.assertEqual(self.suggest(stock(price=1500.0, verdict="DON'T BUY", code="WEAK"), positions=[owned(invested=1000.0)])["why"],
                         "StockBot would not buy this stock now. You already have ₹1,000 in it. Your money plan has about ₹2,250 for each company. "
                         "Only ₹1,250 of that is left, and one share costs ₹1,500.")

    def test_a_stock_nobody_checked(self):
        why = self.suggest(stock(verdict="DON'T BUY", code="NOT_CHECKED"))["why"]
        self.assertTrue(why.startswith("StockBot has not checked this stock yet."))

    def test_without_a_price_nothing_can_be_said(self):
        for price in (None, float("nan"), 0, -5):
            advice = self.suggest(stock(price=price, verdict="DON'T BUY", code="NOT_CHECKED"))
            self.assertEqual((advice["shares"], advice["amount"]), (None, None), "unknown is not zero")
            self.assertIn("no price", advice["why"])


class Charges(Case):
    def test_shown_in_rupees_and_a_warning_above_one_percent(self):
        cheap = self.suggest()
        self.assertEqual((cheap["cost"], cheap["cost_pct"], cheap["warnings"]), (20.02, 0.95, []))
        self.assertIn("Buying and later selling costs about ₹20 in charges.", cheap["why"])
        dear = self.suggest(profile={**PLAN, "order_charge": 20.0})
        self.assertEqual((dear["cost"], dear["cost_pct"]), (67.22, 3.2))
        self.assertNotIn("charges", dear["why"])
        self.assertEqual(dear["warnings"], ["Charges are high for such a small purchase: about ₹67 to buy it and sell it again, 3.2% of the money."])
        self.assertIn("just over 1% of the money", self.suggest(stock(price=1900.0))["warnings"][0])

    def test_a_charge_nobody_wrote_down_is_said_to_come_on_top(self):
        self.assertIn("plus what your broker takes for each order", self.suggest(profile={**PLAN, "order_charge": None})["why"])
        self.assertNotIn("plus what your broker takes", self.suggest()["why"])


class OwnSum(Case):
    """``stock_money``: the owner says how much is for shares."""

    def test_it_replaces_the_plans_sum(self):
        self.assertEqual(self.suggest(stock(price=100.0), stock_money=45000.0)["amount"], 2200)       # never above 5% of all the money
        self.assertEqual(self.suggest(stock(price=100.0), profile=None, stock_money=45000.0)["amount"], 4500)
        self.assertEqual(self.suggest(stock(price=100.0), profile=None, stock_money=6000.0)["amount"], 3000)

    def test_it_works_against_the_plans_advice_but_says_so(self):
        advice = self.suggest(stock(price=100.0), {**PLAN, "emergency": 0.0}, stock_money=10000.0)
        self.assertEqual(advice["amount"], 2500)
        self.assertIn("leaves out shares for now: first fill your emergency fund", advice["warnings"][0])

    def test_no_money(self):
        for nothing in (0, 0.5, -100):
            advice = self.suggest(stock_money=nothing)
            self.assertEqual((advice["shares"], advice["why"]), (0, "There is no money for shares, so StockBot suggests none."))


class Split(Case):
    def picks(self, *kinds, price=350.5, **more):
        return [stock(f"P{i}", price, sector=kind, **more) for i, kind in enumerate(kinds)]

    def split(self, picks, money, positions=(), profile=None):
        rows = portfolio.split(picks, money, list(positions), profile)
        json.dumps(rows, allow_nan=False)
        return rows

    def test_equal_parts_in_whole_shares_with_their_charges(self):
        rows = self.split(self.picks("Technology", "Health", "Property", "Oil, gas and coal", "Telecom and media"), 10_000)
        self.assertEqual([(r["symbol"], r["shares"], r["amount"], r["cost"], r["warnings"]) for r in rows],
                         [(f"P{i}", 7, 2453.5, 20.8, []) for i in range(4)])

    def test_one_from_each_kind_of_business(self):
        rows = self.split(self.picks("Banks and finance", "Banks and finance", None, "Health", None), 10_000)
        self.assertEqual([r["symbol"] for r in rows], ["P0", "P2", "P3"])

    def test_not_what_they_have_nor_its_kind(self):
        positions = [owned("P1"), owned("OTHER", sector="Health")]
        rows = self.split(self.picks("Technology", "Property", "Health", "Oil, gas and coal"), 10_000, positions)
        self.assertEqual([r["symbol"] for r in rows], ["P0", "P3"])

    def test_few_picks_do_not_get_bigger_parts(self):
        self.assertEqual([r["amount"] for r in self.split(self.picks("Technology"), 45000)], [4206.0])

    def test_a_pick_that_does_not_fit_makes_room_for_the_next(self):
        picks = [stock("DEAR", 5000.0, sector="Property"), stock("TINY", 45.0, sector="Health", turnover_cr=0.0001),
                 stock("NOPRICE", None, sector="Telecom and media"), stock("BAD", verdict="DON'T BUY", sector="Oil, gas and coal"), stock("GOOD")]
        self.assertEqual([r["symbol"] for r in self.split(picks, 9000)], ["GOOD"])

    def test_a_tiny_company_does_not_take_the_place_of_a_better_purchase(self):
        # Only ₹400 of it is easy to sell. The charges would be 4% of that, and it is of the same kind as the next one.
        picks = [stock("TINY", 45.0, turnover_cr=0.002), stock("GOOD")]
        self.assertEqual([r["symbol"] for r in self.split(picks, 9000)], ["GOOD"])
        self.assertEqual(self.split([stock(price=10.0)], 900), [])

    def test_at_most_ten_companies_with_the_ones_they_have(self):
        picks = self.picks(*(f"Kind {i}" for i in range(20)))
        self.assertEqual(len(self.split(picks, 500_000)), 10)
        self.assertEqual(len(self.split(picks, 500_000, [owned(f"S{i}") for i in range(7)])), 3)
        self.assertEqual(self.split(picks, 500_000, [owned(f"S{i}") for i in range(12)]), [])

    def test_charges_decide_how_many_parts(self):
        picks = self.picks(*(f"Kind {i}" for i in range(20)), price=10.0)
        self.assertEqual([r["amount"] for r in self.split(picks, 1500)], [1500])
        self.assertIn("1.2% of the money", self.split(picks, 1500)[0]["warnings"][0])
        self.assertEqual([r["amount"] for r in self.split(picks, 9000, profile={**PLAN, "order_charge": 20.0})], [2250] * 4)
        self.assertEqual([r["amount"] for r in self.split(picks, 90000, profile=PLAN)], [2250] * 4)       # never more than the plan has
        self.assertEqual([r["amount"] for r in self.split(picks, 90000, [owned("S1")], PLAN)], [2250] * 3)
        self.assertEqual([r["amount"] for r in self.split(picks, 6000, profile={**PLAN, "emergency": 0.0})], [3000] * 2)

    def test_no_money_no_split(self):
        for nothing in (0, None, -5, float("nan")):
            self.assertEqual(self.split(self.picks("Technology"), nothing), [])
        self.assertEqual(self.split([], 9000), [])


class AnySituation(Case):
    """What has to be true for every stock, plan and set of shares."""

    def test_the_limits_always_hold_and_the_words_are_whole(self):
        dice, bought = random.Random(11), 0
        kinds = ("Technology", "Health", None)
        for _ in range(6000):
            it = stock(price=round(10 ** dice.uniform(-1, 5), 2), sector=dice.choice(kinds), turnover_cr=dice.choice((None, 0.0, 10 ** dice.uniform(-4, 3))),
                       selling=dice.choice(("Easy", "OK", "Hard")), verdict=dice.choice(("BUY", "BUY", "DON'T BUY")), code=dice.choice(("OK", "NOT_CHECKED")))
            profile = dice.choice((None, {**PLAN, "now": 10 ** dice.uniform(3, 7), "feel": dice.choice(("sell", "wait", "more")),
                                          "emergency": dice.choice((0.0, 36000.0)), "order_charge": dice.choice((None, 0.0, 20.0))}))
            positions = [owned(symbol, 10 ** dice.uniform(1, 5), dice.choice((None, 10 ** dice.uniform(1, 5))), sector=dice.choice(kinds))
                         for symbol in dice.sample(("ABC", *(f"S{i}" for i in range(12))), dice.randrange(9))]
            advice = self.suggest(it, profile, positions)
            with self.subTest(it=it, profile=profile, positions=positions):
                shares, amount = advice["shares"], advice["amount"]
                self.assertIsInstance(shares, int)
                self.assertGreaterEqual(shares, 0)
                self.assertAlmostEqual(amount, shares * it["price"], places=1)
                self.assertLessEqual(len(advice["warnings"]), 3)
                for text in (advice["why"], *advice["warnings"]):
                    self.assertRegex(text, r"^[A-Z0-9].*\.$")
                    self.assertNotRegex(text, r"None|nan|inf\b|  |₹-|₹0(?!\.\d)|\b1 (more )?shares|\.\.", re.I)
                if not shares:
                    continue
                bought += 1
                self.assertEqual(it["verdict"], "BUY")
                have = sum(max(p["invested"], p["value"]) for p in positions if p["symbol"] == "ABC")
                everything = max(sum(p[key] for p in positions) for key in ("invested", "value"))
                easy = math.inf if it["turnover_cr"] is None else 0.02 * it["turnover_cr"] * 1e7
                most, part, whole = 2500, 2500, math.inf
                if profile:
                    plan = planner.plan(profile)
                    most, whole = plan["max_per_stock"], plan["stock_money"]
                    part = planner.parts(whole, profile["order_charge"], most)[1]
                    self.assertTrue(have or len(positions) < plan["max_stocks"])
                fits = lambda amount: amount + have <= min(most, easy) + 0.01 and amount + everything <= whole + 0.01
                self.assertTrue(fits(amount))
                self.assertTrue(amount + have <= part + 0.01 or shares == 1 and not have, "only a first share may be more than a part")
                self.assertFalse(amount + it["price"] + have <= part and fits(amount + it["price"]), "one more would fit too")
                self.assertIn(f"{grouped(shares)} ", advice["why"])
        self.assertGreater(bought, 500)


if __name__ == "__main__":
    unittest.main()
