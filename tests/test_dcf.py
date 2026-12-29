"""The rough value of a share, and all the cases in which there should be none."""

import unittest

from core import dcf

GOOD = {"sector": "Industrials", "free_cash_flow": 5e9, "total_debt": 1e9, "total_cash": 3e9, "shares": 1e9,
        "price": 80.0, "eps": 5.0, "revenue_growth": 0.10, "earnings_growth": 0.08}


class FairValue(unittest.TestCase):
    def test_a_normal_company(self):
        got = dcf.fair_value(GOOD)
        self.assertEqual((got["growth"], got["discount_rate"]), (0.08, 0.13))   # the slower growth, a medium company
        cash = sum(5e9 * 1.08 ** n / 1.13 ** n for n in range(1, 6)) + 5e9 * 1.08 ** 5 / 1.13 ** 5 * 1.04 / 0.09
        self.assertAlmostEqual(got["fair_value"], (cash + 2e9) / 1e9, 2)

    def test_smaller_companies_must_earn_more(self):
        big = dcf.fair_value(GOOD | {"shares": 1e10, "free_cash_flow": 5e10, "total_debt": 1e10, "total_cash": 3e10})
        self.assertGreater(big["fair_value"], dcf.fair_value(GOOD)["fair_value"])

    def test_fast_growth_is_not_believed_for_ever(self):
        self.assertEqual(dcf.fair_value(GOOD | {"revenue_growth": 3.0, "earnings_growth": 0.9})["growth"], 0.12)

    def test_no_answer_when_it_cannot_be_trusted(self):
        cases = {"a bank": {"sector": "Financial Services"}, "burns cash": {"free_cash_flow": -1e9},
                 "makes a loss": {"eps": -2.0}, "no growth known": {"revenue_growth": None, "earnings_growth": None},
                 "one lucky year": {"free_cash_flow": 5e10, "eps": 5.0}, "far above the price": {"price": 5.0},
                 "far below the price": {"price": 900.0}, "owes more than it is worth": {"total_debt": 9e11}}
        for why, change in cases.items():
            with self.subTest(why):
                self.assertIsNone(dcf.fair_value(GOOD | change))

    def test_a_missing_figure_is_not_a_zero(self):
        for key in ("free_cash_flow", "total_debt", "total_cash", "shares", "price", "eps"):
            with self.subTest(key):
                self.assertIsNone(dcf.fair_value(GOOD | {key: None}))
        self.assertIsNone(dcf.fair_value({}))


if __name__ == "__main__":
    unittest.main()
