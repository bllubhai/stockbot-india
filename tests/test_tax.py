"""The tax estimate, with sums that can be checked by hand."""

import unittest
from datetime import date, datetime
from unittest import mock

from core import paths, tax


def lot(on, qty, price, **more):
    return {"on": on, "qty": qty, "price": price, **more}


def with_bonus(on, qty, price, bonus_on):
    """Bought before a 1:1 bonus. The free shares cost nothing and are owned from the day they came."""
    return {"symbol": "TCS", "on": on, "qty": 2 * qty, "price": price,
            "shares": [{"qty": qty, "cost": qty * price, "since": on}, {"qty": qty, "cost": 0.0, "since": bonus_on}]}


class Tax(unittest.TestCase):
    def setUp(self):
        self.on(2026, 12, 28)
        patch = mock.patch.object(paths, "now_ist", lambda: self.now)
        patch.start()
        self.addCleanup(patch.stop)
        self.split = 1.0
        patch = mock.patch("core.prices.split_factor", lambda symbol, since: self.split)
        patch.start()
        self.addCleanup(patch.stop)

    def on(self, *day):
        self.now = datetime(*day, 12, 0, tzinfo=paths.IST)

    def test_a_short_term_gain(self):
        got = tax.estimate([lot("2026-06-01", 10, 100)], 200)
        self.assertEqual((got["short_gain"], got["long_gain"], got["tax_now"]), (1000, 0, 208), "20% of 1,000, and 4% on top of that")
        self.assertEqual(got["note"], "If you sell all of it now, keep about ₹208 aside for tax.")
        self.assertEqual(got["as_of"], "2026-12-27")

    def test_a_long_term_gain_is_free_up_to_a_limit(self):
        got = tax.estimate([lot("2024-06-03", 1000, 100)], 225)
        self.assertEqual((got["long_gain"], got["tax_now"], got["days_to_long_term"]), (125_000, 0, None))
        self.assertEqual(got["note"], "No tax to pay, if your long-term gains of this tax year stay under ₹1,25,000.")
        self.assertEqual(tax.estimate([lot("2024-06-03", 1000, 100)], 325)["tax_now"], 13_000, "12.5% of the 1,00,000 above it, plus 4%")

    def test_more_than_12_months_means_the_day_after_the_birthday(self):
        for bought, sold, long in (("2025-12-28", "2026-12-28", False), ("2025-12-27", "2026-12-28", True),
                                   ("2025-12-28", "2026-12-29", True), ("2024-02-29", "2025-02-28", False)):
            with self.subTest(bought=bought, sold=sold):
                self.assertEqual(tax._long_from(date.fromisoformat(bought)) <= date.fromisoformat(sold), long)
        self.assertEqual(tax._long_from(date(2024, 2, 29)), date(2025, 3, 1))

    def test_waiting(self):
        got = tax.estimate([lot("2026-01-10", 10, 100)], 200)
        self.assertEqual((got["tax_now"], got["days_to_long_term"], got["tax_if_waited"]), (208, 14, 0), "long-term from 11 January 2027")
        # Two purchases: only the first one is long-term by then.
        got = tax.estimate([lot("2026-01-10", 10, 100), lot("2026-09-01", 10, 150)], 200)
        self.assertEqual((got["short_gain"], got["days_to_long_term"], got["tax_if_waited"]), (1500, 14, 104))
        got = tax.estimate([lot("2026-01-10", 10, 300)], 200)
        self.assertEqual((got["days_to_long_term"], got["tax_if_waited"]), (None, None), "waiting does not lower a tax of nothing")

    def test_the_oldest_shares_are_sold_first(self):
        lots = [lot("2026-09-01", 10, 180), lot("2024-06-03", 10, 100)]
        got = tax.estimate(lots, 200, qty=10)
        self.assertEqual((got["short_gain"], got["long_gain"], got["tax_now"]), (0, 1000, 0))
        got = tax.estimate(lots, 200, qty=15)
        self.assertEqual((got["short_gain"], got["long_gain"]), (100, 1000))

    def test_losses(self):
        got = tax.estimate([lot("2026-06-01", 10, 300)], 200)
        self.assertEqual((got["short_gain"], got["tax_now"]), (-1000, 0))
        self.assertIn("at a loss, so there is no tax", got["note"])
        # A short-term loss lowers a long-term gain ...
        self.assertEqual(tax.estimate([lot("2024-06-03", 1000, 100), lot("2026-06-01", 1000, 425)], 325)["tax_now"], 0)
        # ... but a long-term loss does not lower a short-term gain.
        got = tax.estimate([lot("2024-06-03", 10, 500), lot("2026-06-01", 10, 100)], 200)
        self.assertEqual((got["long_gain"], got["short_gain"], got["tax_now"]), (-3000, 1000, 208))
        self.assertIn("keep about ₹208 aside", got["note"])

    def test_bonus_shares_cost_nothing_and_are_young(self):
        """Bought 10 at 1,000 long ago, 10 free ones in June, now 600 each. The page shows a gain of
        2,000. For the tax office it is a long-term loss of 4,000 and a short-term gain of 6,000."""
        got = tax.estimate([with_bonus("2025-01-06", 10, 1000, "2026-06-01")], 600)
        self.assertEqual((got["long_gain"], got["short_gain"], got["tax_now"]), (-4000, 6000, 1248))
        got = tax.estimate([with_bonus("2025-01-06", 10, 1000, "2026-06-01")], 600, qty=10)
        self.assertEqual((got["long_gain"], got["short_gain"], got["tax_now"]), (-4000, 0, 0))

    def test_a_year_without_known_rates_is_not_guessed(self):
        """An error here would close My stocks on the first of April."""
        self.on(2027, 4, 1)
        got = tax.estimate([lot("2026-06-01", 10, 100)], 200)
        self.assertEqual((got["tax_now"], got["tax_if_waited"], got["short_gain"], got["as_of"]), (None, None, 1000, None))
        self.assertEqual(got["note"], "StockBot does not know the tax rates of 2027-28, so it can't say how much tax you would pay.")
        self.on(2027, 3, 31)
        got = tax.estimate([lot("2026-04-10", 10, 100)], 200)
        self.assertEqual((got["tax_now"], got["days_to_long_term"], got["tax_if_waited"]), (208, 11, None), "nobody knows next year's rates")
        self.assertIsNone(tax.estimate([lot("2025-06-01", 10, 100)], 200, on="2026-03-31")["tax_now"])

    def test_a_sale_on_another_day(self):
        lots = [lot("2025-12-01", 10, 100, symbol="TCS"), lot("2026-11-02", 10, 100, symbol="TCS")]
        got = tax.estimate(lots, 200, 5, "2026-10-01")
        self.assertEqual((got["short_gain"], got["tax_now"], got["days_to_long_term"]), (500, 104, 62))
        self.assertEqual(got["note"], "Keep about ₹104 aside for tax.")
        self.assertIn("You sold at a loss", tax.estimate(lots, 50, 5, "2026-10-01")["note"])
        self.assertEqual(tax.estimate(lots, 200, None, "2026-10-01")["short_gain"], 1000, "the second purchase came later")
        self.split = 2.0
        got = tax.estimate(lots, 200, 5, "2026-10-01")
        self.assertIsNone(got["tax_now"])
        self.assertIn("split after that day", got["note"])

    def test_every_answer_has_the_same_parts(self):
        parts = {"short_gain", "long_gain", "tax_now", "days_to_long_term", "tax_if_waited", "note", "as_of"}
        for got in (tax.estimate([], 200), tax.estimate([lot("2026-06-01", 0, 100)], 200), tax.estimate([lot("2026-06-01", 5, 200)], 200)):
            self.assertEqual((set(got), got["tax_now"]), (parts, 0))
        self.split = 2.0
        self.assertEqual(set(tax.estimate([lot("2026-06-01", 5, 200, symbol="TCS")], 200, 5, "2026-07-01")), parts)


if __name__ == "__main__":
    unittest.main()
