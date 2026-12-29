"""The summary on top of My stocks: one sentence that says what to do, and what comes next."""

import shutil
import tempfile
import types
import unittest
from unittest import mock

from core import holdings, my_week, paths

SCAN = {"price_date": "2026-12-28", "market": {"text": "The 500 biggest companies together fell 0.8% that day."}}


def owned(symbol, name=None, value=1100.0, invested=1000.0, index_value=1050.0):
    return {"symbol": symbol, "name": name or f"{symbol.title()} Limited", "value": value, "invested": invested, "index_value": index_value,
            "gain": None if value is None else value - invested}


def says(answer, urgent=False):
    return {"answer": answer, "headline": f"Why it says {answer}.", "urgent": urgent}


class MyWeek(unittest.TestCase):
    def setUp(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        self.addCleanup(paths.set_data_root, paths.data())
        paths.set_data_root(folder)
        self.asked = []
        self.events = []
        self.calendar = types.SimpleNamespace(upcoming=self.upcoming)
        self.universe = types.SimpleNamespace(added_since=lambda since: [
            {"symbol": "FRESH", "name": "Fresh Limited", "listed_on": "2026-12-24", "series": "EQ", "days_listed": 4}] if since == "2026-12-14" else [])

    def upcoming(self, symbols=None, days=45):
        self.asked.append((sorted(symbols), days))
        return self.events

    def build(self, answers, scan=SCAN, positions=None):
        """``answers``: symbol -> what sell_rules said."""
        positions = [owned(symbol) for symbol in answers] if positions is None else positions
        return my_week.build(positions, answers, scan, self.universe, self.calendar, "2026-12-14")

    def test_what_to_do(self):
        keep, watch, sell = says("KEEP"), says("WATCH"), says("SELL")
        for answers, todo in (
                ({"TCS": keep}, "Nothing to do. You can keep your stock."),
                ({"TCS": keep, "INFY": keep, "ITC": keep}, "Nothing to do. You can keep all 3 stocks."),
                ({"TCS": keep, "INFY": watch}, "Nothing to sell. Keep an eye on Infy."),
                ({"TCS": watch, "INFY": watch, "ITC": keep}, "Nothing to sell. Keep an eye on 2 of your 3 stocks."),
                ({"TCS": watch, "INFY": sell, "ITC": keep}, "One stock needs a decision: Infy."),
                ({"TCS": keep, "INFY": says("SELL", urgent=True)}, "Look at this today: Infy."),
                ({"TCS": sell, "INFY": says("SELL", urgent=True), "ITC": sell}, "3 stocks need a decision. Start with Infy.")):
            with self.subTest(todo=todo):
                self.assertEqual(self.build(answers)["todo"], todo)

    def test_before_the_first_check_nothing_is_called_fine(self):
        self.assertEqual(self.build({"TCS": says("KEEP")}, scan=None)["todo"], "Update StockBot to get an answer for your stocks.")
        self.assertEqual(self.build({"TCS": says("SELL", urgent=True)}, scan=None)["todo"], "Look at this today: Tcs.")

    def test_a_repaired_list_is_mentioned_until_something_is_more_important(self):
        with mock.patch.object(holdings, "notice", lambda: "The file with your stocks was damaged."):
            self.assertEqual(self.build({"TCS": says("KEEP")})["todo"], "Please check your list of stocks. Its file was damaged.")
            self.assertEqual(self.build({"TCS": says("SELL")})["todo"], "One stock needs a decision: Tcs.")

    def test_the_most_urgent_three_come_first(self):
        positions = [owned("SMALL", value=10.0), owned("BIG", value=9000.0), owned("W", value=99999.0), owned("GONE", value=5.0), owned("K"),
                     owned("NOPRICE", value=None)]
        answers = {"SMALL": says("SELL"), "BIG": says("SELL"), "W": says("WATCH"), "GONE": says("SELL", urgent=True), "K": says("KEEP"),
                   "NOPRICE": says("WATCH")}
        look = self.build(answers, positions=positions)["needs_look"]
        self.assertEqual([stock["symbol"] for stock in look], ["GONE", "BIG", "SMALL"])
        self.assertEqual(look[0], {"symbol": "GONE", "name": "Gone Limited", "answer": "SELL", "headline": "Why it says SELL.", "urgent": True})
        self.assertEqual(self.build({"TCS": says("KEEP")})["needs_look"], [])

    def test_a_stock_without_an_answer_is_left_out(self):
        got = self.build({}, positions=[owned("TCS")])
        self.assertEqual(got["needs_look"], [])

    def test_the_next_two_weeks(self):
        self.events = [{"symbol": "TCS", "date": "2027-01-08", "kind": "results", "text": "Quarterly results are due."}]
        got = self.build({"TCS": says("KEEP"), "INFY": says("KEEP")})
        self.assertEqual(got["dates"], [{**self.events[0], "name": "Tcs Limited"}])
        self.assertEqual(self.asked, [(["INFY", "TCS"], 14)])

    def test_the_market_and_new_companies(self):
        got = self.build({"TCS": says("KEEP")})
        self.assertEqual(got["market"], SCAN["market"]["text"])
        self.assertEqual(got["new_listings"], [{"symbol": "FRESH", "name": "Fresh Limited", "listed_on": "2026-12-24"}])
        for scan in (None, {}, {"market": None}, {"market": {"text": None}}):
            self.assertIsNone(self.build({"TCS": says("KEEP")}, scan=scan)["market"])

    def test_the_money(self):
        for positions, money in (
                ([owned("A", value=1_24_500.0, invested=1_00_000.0, index_value=1_10_000.0)],
                 "Your stocks are worth ₹1,24,500, ₹24,500 (24%) more than you paid. The same money in an index fund would be ₹1,10,000. "
                 "All of it is in one company."),
                ([owned("A", value=900.0, index_value=None), owned("B", value=1000.0)],
                 "Your stocks are worth ₹1,900, ₹100 (5%) less than you paid. All of it is in two companies."),
                ([owned("A", value=1000.0, index_value=1000.0)] * 3, "Your stocks are worth ₹3,000, about what you paid."),
                ([owned("A", value=None), owned("B")], "The price of A is not known, so there is no total."),
                ([owned(name, value=None) for name in "ABC"], "The price of 3 stocks is not known, so there is no total.")):
            with self.subTest(money=money):
                self.assertEqual(self.build({}, positions=positions)["money"], money)

    def test_nobody_owns_anything(self):
        got = self.build({})
        self.assertEqual((got["needs_look"], got["dates"], got["money"], self.asked), ([], [], None, []))
        self.assertEqual(got["todo"], "You haven't added any stocks yet.")


if __name__ == "__main__":
    unittest.main()
