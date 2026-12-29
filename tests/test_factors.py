"""The seven checks: missing is never good or bad, and none of the old scoring bugs is back."""

import re
import unittest

import numpy as np
import pandas as pd

from core import factors
from core.technical_analysis import rsi

GOOD = {
    "name": "Good Machines Limited", "sector": "Industrials", "industry": "Specialty Industrial Machinery",
    "revenue_growth": 0.24, "earnings_growth": 0.31, "profit_margin": 0.21, "free_cash_flow": 1.8e9, "total_revenue": 1e10,
    "debt_equity": 12.0, "current_ratio": 2.4, "roe": 0.19, "pe": 14.0, "peg": 0.8, "pb": 1.6, "ev_ebitda": 7.0, "ebitda": 3.2e9,
    "eps": 20.0, "price": 280.0, "book_value": 175.0, "shares": 1e8, "market_cap": 2.8e10, "gross_margin": 0.55,
    "target_price": 330.0, "analysts": 6, "total_debt": 5e8,
}


def with_facts(**changes):
    return GOOD | changes


def card(name, fields, hist=None, bank=None):
    return factors.score_all(fields, hist, bank)[name]


def texts(result):
    return " | ".join(r["text"] for r in result["reasons"])


def points(result, words):
    return next(r["points"] for r in result["reasons"] if re.search(words, r["text"]))


def prices(close, volume=None, start="2026-01-01"):
    close = np.asarray(close, dtype=float)
    volume = np.full(len(close), 1000.0) if volume is None else np.asarray(volume, dtype=float)
    return pd.DataFrame({"Open": close, "High": close * 1.01, "Low": close * 0.99, "Close": close, "Volume": volume},
                        index=pd.bdate_range(start, periods=len(close)))


class Shape(unittest.TestCase):
    def test_seven_checks_three_of_them_decide(self):
        result = factors.score_all(GOOD)
        self.assertEqual(list(result), ["Fundamentals", "Competitive", "Macro", "Sentiment/Tech", "Financial Health", "Valuation", "Future Potential"])
        self.assertEqual({n for n, c in result.items() if c["used"]}, {"Fundamentals", "Financial Health", "Valuation"})
        for c in result.values():
            self.assertTrue(c["score"] is None or 0 <= c["score"] <= 100)
            self.assertEqual(c["have"] + len(c["missing"]), c["total"])

    def test_a_perfect_company_gets_full_marks(self):
        perfect = with_facts(earnings_growth=0.4, free_cash_flow=2e9, roe=0.3)
        self.assertEqual([card(n, perfect)["score"] for n in ("Fundamentals", "Financial Health", "Valuation")], [100.0, 100.0, 100.0])

    def test_nothing_known(self):
        for fields in ({}, None):
            self.assertTrue(all(c["score"] is None for c in factors.score_all(fields).values()))

    def test_the_texts_are_plain(self):
        result = factors.score_all(GOOD, prices(np.linspace(100, 200, 260)))
        words = " | ".join(texts(c) for c in result.values())
        self.assertIn("Earns ₹19 a year for every ₹100 of owners' money", words)
        self.assertIn("You pay ₹14 for each ₹1 of yearly profit", words)
        self.assertNotRegex(words, r"\b(?:ROE|P/E|PEG|EBITDA|FCF|D/E|RSI|DMA|beta)\b|nan|None")
        self.assertFalse([r for c in result.values() for r in c["reasons"] if r["text"].endswith(".")])


class MissingFacts(unittest.TestCase):
    def test_a_gap_costs_nothing(self):
        full = card("Fundamentals", with_facts(free_cash_flow=2e9))
        gap = card("Fundamentals", with_facts(free_cash_flow=None))
        self.assertEqual((full["score"], gap["score"]), (100.0, 100.0))
        self.assertEqual((gap["have"], gap["total"], gap["missing"]), (3, 4, ["Spare cash after all spending"]))

    def test_a_gap_earns_nothing(self):
        poor = dict(revenue_growth=-0.1, earnings_growth=-0.2, profit_margin=0.05)
        self.assertEqual(card("Fundamentals", with_facts(**poor, free_cash_flow=None))["score"], 0.0)

    def test_half_of_the_facts_is_the_least(self):
        two = with_facts(profit_margin=None, eps=None, free_cash_flow=None)
        self.assertIsNotNone(card("Fundamentals", two)["score"])
        self.assertIsNone(card("Fundamentals", two | {"earnings_growth": None})["score"])

    def test_values_that_are_not_numbers_are_missing(self):
        for odd in (float("nan"), float("inf"), "Infinity", "n/a", None, True, pd.NA, np.nan):
            c = card("Valuation", with_facts(pe=odd, eps=None, profit_margin=0.2))
            self.assertIn("Price compared with profit", c["missing"], odd)

    def test_an_exact_zero_that_means_no_figure(self):
        c = card("Fundamentals", with_facts(profit_margin=0.0, eps=None, free_cash_flow=0.0))
        self.assertEqual(c["missing"], ["Profit margin", "Spare cash after all spending"])
        c = card("Fundamentals", with_facts(profit_margin=0.0, eps=-9.0, ebitda=None))
        self.assertEqual(points(c, "losing money"), -10)

    def test_facts_that_follow_from_others(self):
        self.assertIn("Earns ₹11 a year", texts(card("Financial Health", with_facts(roe=None))))
        self.assertIn("You pay ₹14", texts(card("Valuation", with_facts(pe=None))))
        self.assertEqual(points(card("Financial Health", with_facts(debt_equity=None, total_debt=0)), "It has no debt"), 20)
        self.assertIn("Debt", card("Financial Health", with_facts(debt_equity=None, total_debt=None))["missing"])


class OldBugs(unittest.TestCase):
    def test_no_growth_is_not_a_decline(self):
        for flat in (0.0, -0.0, 0.004, -0.004):
            c = card("Fundamentals", with_facts(revenue_growth=flat, earnings_growth=flat))
            self.assertEqual((points(c, "sales were about the same as"), points(c, "profit was about the same as")), (0, 0))
        c = card("Fundamentals", with_facts(revenue_growth=-0.06, earnings_growth=-0.12))
        self.assertEqual((points(c, "sales were 6% lower"), points(c, "profit was 12% lower")), (-10, -15))

    def test_below_book_value_is_only_said_when_true(self):
        for pb, less in ((0.8, True), (1.0, False), (1.8, False)):
            c = card("Valuation", with_facts(pb=pb))
            self.assertEqual("less than its value in the books" in texts(c), less, pb)
            self.assertEqual(points(c, "it owns after debts"), 15)

    def test_a_loss_is_a_bad_price_not_a_missing_one(self):
        c = card("Valuation", with_facts(pe=None, peg=None, eps=-7.5, profit_margin=-0.1))
        self.assertEqual(points(c, "makes no profit"), -5)
        self.assertEqual(c["missing"], [], "price-to-growth can't exist without a profit")
        self.assertLess(c["score"], card("Valuation", with_facts(pe=None, peg=None, eps=None, profit_margin=0.1))["score"])

    def test_more_debts_than_assets_is_not_low_debt(self):
        for facts in ({"book_value": -40.0, "debt_equity": None}, {"debt_equity": -250.0}):
            health, price = (card(n, with_facts(**facts, pb=None)) for n in ("Financial Health", "Valuation"))
            self.assertEqual(points(health, "owes more than everything it owns"), -10)
            self.assertNotIn("Very little debt", texts(health))
            self.assertEqual(points(price, "owes more than it owns"), -5)

    def test_a_cash_pile_is_cheap_and_an_operating_loss_is_left_out(self):
        rich = card("Valuation", with_facts(ev_ebitda=-1.0, ebitda=3e9, profit_margin=0.1))
        self.assertEqual(points(rich, "holds more cash than the whole company costs"), 20)
        loss = card("Valuation", with_facts(ev_ebitda=-99.0, ebitda=-5e8, eps=-3.0, pe=None, peg=None))
        self.assertEqual((loss["have"], loss["total"]), (2, 2))
        self.assertNotIn("operating profit", texts(loss))

    def test_profit_that_did_not_come_from_the_business_is_not_scored(self):
        """Vodafone Idea, 2026: a debt was forgiven, so its P/E of 3 looked like a bargain."""
        lucky = with_facts(profit_margin=0.80, total_revenue=4.6e11, ebitda=1.3e11, pe=3.2, eps=3.4, roe=0.9)
        self.assertTrue(factors.side_profit(lucky))
        result = factors.score_all(lucky)
        self.assertNotIn("₹3.2", texts(result["Valuation"]))
        self.assertIn("Price compared with profit", result["Valuation"]["missing"])
        self.assertIn("Profit margin", result["Fundamentals"]["missing"])
        self.assertIn("Yearly profit on the owners' money", result["Financial Health"]["missing"])
        self.assertIn("one-time gain", texts(result["Fundamentals"]))
        self.assertFalse(factors.side_profit(GOOD))
        self.assertFalse(factors.side_profit(with_facts(ebitda=None)))

    def test_a_poor_profit_counts_even_when_part_of_it_is_other_income(self):
        """Star Paper earned 2% on its owners' money, most of it interest. Left out as "not
        scored", that gave it 100 for financial health."""
        idle = with_facts(profit_margin=0.04, total_revenue=4e9, ebitda=5e7, roe=0.022, earnings_growth=-1.17, pe=30.0, peg=2.5)
        self.assertTrue(factors.side_profit(idle))
        result = factors.score_all(idle)
        self.assertEqual((points(result["Financial Health"], "Earns only ₹2.2"), result["Financial Health"]["score"]), (0, 70.0))
        self.assertEqual((points(result["Fundamentals"], "profit was zero or less"), points(result["Fundamentals"], "Keeps only ₹4")), (-15, 3))
        self.assertEqual((points(result["Valuation"], "You pay ₹30"), points(result["Valuation"], "price is high for")), (8, 0))
        lucky = idle | {"roe": 0.3, "earnings_growth": 4.0, "profit_margin": 0.3, "pe": 5.0, "peg": 0.1}
        for name, card_ in factors.score_all(lucky).items():
            self.assertNotRegex(texts(card_), "Earns ₹30|5 times|Keeps ₹30|You pay ₹5 |price is low", name)

    def test_a_one_time_gain_is_told_and_no_growth_is_built_on_it(self):
        gain = with_facts(one_time_gain=1.5e9, earnings_growth=2.25)                   # its profit without it is 2e9
        c = card("Fundamentals", gain)
        self.assertIn("₹150 crore of its profit did not come from its business", texts(c))
        self.assertEqual(c["missing"], ["Profit growth"])
        self.assertEqual(points(card("Fundamentals", gain | {"earnings_growth": -0.3}), "30% lower"), -15)
        for small in (1e8, 0.0, None):
            self.assertNotIn("did not come", texts(card("Fundamentals", with_facts(one_time_gain=small))))

    def test_growth_is_about_one_quarter_and_says_so(self):
        """Uttam Sugar's profit of the year fell while that of its smallest quarter was 4.5 times as high."""
        for growth, words in ((3.52, "Last quarter's profit was 4.5 times what it was a year before"), (76.3, "was 77 times what it"), (0.41, "was 41% higher than a year before. That is fast"),
                              (0.03, "was only 3% higher"), (-0.997, "was 99% lower"), (-1.4, "was zero or less, and a year before it was not")):
            self.assertIn(words, texts(card("Fundamentals", with_facts(earnings_growth=growth))))
        self.assertIn("Last quarter's sales were 2 times what they were a year before", texts(card("Fundamentals", with_facts(revenue_growth=1.0))))

    def test_software_infrastructure_builds_no_roads(self):
        code = card("Future Potential", with_facts(sector="Technology", industry="Software - Infrastructure"))
        roads = card("Future Potential", with_facts(sector="Industrials", industry="Infrastructure Operations"))
        self.assertEqual((code["reasons"][0]["points"], roads["reasons"][0]["points"]), (45, 20))

    def test_opinions_are_called_opinions(self):
        for name in ("Macro", "Future Potential"):
            self.assertIn("fixed opinion, not something measured", texts(card(name, GOOD)))

    def test_yahoos_beta_is_not_used(self):
        self.assertEqual(factors.score_all(with_facts(beta=0.02)), factors.score_all(with_facts(beta=1.4)))

    def test_a_target_below_the_price_is_never_called_upside(self):
        c = card("Future Potential", with_facts(target_price=266.0))
        self.assertEqual(points(c, "5% below today's price"), -10)
        self.assertIn("What experts expect", card("Future Potential", with_facts(analysts=0))["missing"])


class Kinds(unittest.TestCase):
    def test_what_yahoo_calls_them(self):
        for industry, kind in (("Banks - Regional", "bank"), ("Banks - Diversified", "bank"), ("Credit Services", "lender"), ("Mortgage Finance", "lender"),
                               ("Insurance - Life", "insurer"), ("Insurance - Property & Casualty", "insurer"), ("Insurance Brokers", "finance"),
                               ("Asset Management", "finance"), ("Capital Markets", "finance"), ("Financial Data & Stock Exchanges", "finance")):
            self.assertEqual(factors.kind({"sector": "Financial Services", "industry": industry, "name": "ABC Limited"}), kind, industry)
        self.assertEqual(factors.kind(GOOD), "company")

    def test_a_group_that_borrows_like_a_lender_is_one(self):
        group = {"sector": "Financial Services", "industry": "Financial Conglomerates", "name": "Bajaj Finserv Ltd."}
        self.assertEqual(factors.kind(group | {"debt_equity": 282.0}), "lender")
        self.assertEqual(factors.kind(group | {"debt_equity": 60.0}), "finance")
        self.assertEqual(factors.kind(GOOD | {"debt_equity": 900.0}), "company", "a factory with much debt is still a factory")

    def test_a_trader_is_not_a_broker(self):
        """Ausom trades gold and keeps 0.5% of its sales. As a "broker" it escaped the check on its cash."""
        trader = {"sector": "Financial Services", "industry": "Capital Markets", "name": "Ausom Enterprise Limited", "debt_equity": 14.0}
        for margin, kind in ((0.005, "company"), (0.06, "finance"), (-0.01, "finance"), (None, "finance")):
            self.assertEqual(factors.kind(trader | {"profit_margin": margin}), kind, margin)
        self.assertEqual(factors.kind(trader | {"profit_margin": 0.005, "debt_equity": 400.0}), "lender")

    def test_the_name_helps_when_yahoo_says_little(self):
        self.assertEqual([factors.kind({"name": n}) for n in ("Some Bank Limited", "Star Insurance Company", "Muthoot Finance Limited", "Good Machines", None)],
                         ["bank", "insurer", "lender", "company", "company"])
        self.assertEqual(factors.kind({"sector": "Healthcare", "industry": "Medical Care", "name": "Blood Bank Limited"}), "company")
        self.assertEqual(factors.kind(None), "company")


class Lenders(unittest.TestCase):
    BANK = {"name": "Any Bank", "sector": "Financial Services", "industry": "Banks - Regional", "revenue_growth": 0.12, "earnings_growth": 0.15,
            "profit_margin": 0.25, "roe": 0.15, "pe": 9.0, "pb": 1.1, "peg": 0.6, "eps": 40.0, "debt_equity": 800.0, "ev_ebitda": 99.0}
    FILING = {"gross_bad_loans_pct": 1.6, "net_bad_loans_pct": 0.4, "capital_pct": 17.5, "return_on_assets_pct": 1.6}

    def test_debt_and_cash_flow_are_not_held_against_a_bank(self):
        result = factors.score_all(self.BANK)
        self.assertNotRegex(" ".join(texts(c) for c in result.values()), "borrowed|operating profit|cash")
        self.assertEqual((result["Fundamentals"]["total"], result["Valuation"]["total"]), (3, 3))

    def test_without_its_filing_only_the_profit_is_scored(self):
        c = card("Financial Health", self.BANK)
        self.assertEqual((c["have"], c["total"], c["missing"]), (1, 1, ["Loans that are not paid back"]))
        self.assertEqual(c["score"], card("Financial Health", self.BANK, bank={"capital_pct": 17.0})["score"])

    def test_bad_loans_count(self):
        good, bad = (card("Financial Health", self.BANK, bank=self.FILING | more) for more in ({}, {"gross_bad_loans_pct": 7.2, "net_bad_loans_pct": 2.6}))
        self.assertGreater(good["score"], 80)
        self.assertLess(bad["score"], 40)
        self.assertIn("₹7.2 of every ₹100 it lent is not being paid back", texts(bad))
        partly = card("Financial Health", self.BANK, bank={"gross_bad_loans_pct": 1.6})
        self.assertEqual((partly["have"], partly["total"], partly["score"]), (2, 5, None))

    def test_the_cushion_is_compared_with_the_right_minimum(self):
        """Banks file their best capital (CET1). Of that they need 8%, and 11.5% of all capital together."""
        for own, earned in ((12.8, 3), (8.0, 3), (7.9, -10)):
            c = card("Financial Health", self.BANK, bank=self.FILING | {"capital_pct": own})
            self.assertEqual(points(c, "Banks need at least ₹8$"), earned, own)

    def test_a_bank_has_income_not_sales(self):
        c = card("Fundamentals", self.BANK)
        self.assertIn("Last quarter's income was 12% higher than a year before", texts(c))
        self.assertNotIn("sales", texts(c))

    def test_brokers_are_judged_without_debt_and_cash(self):
        broker = GOOD | {"sector": "Financial Services", "industry": "Capital Markets", "debt_equity": 114.0, "free_cash_flow": -5e9, "profit_margin": 0.4}
        result = factors.score_all(broker)
        self.assertEqual((result["Fundamentals"]["total"], result["Financial Health"]["total"], result["Valuation"]["total"]), (3, 1, 3))


class PriceMoves(unittest.TestCase):
    """The old "Sentiment/Tech" check. It no longer decides anything, but it must not mislead."""

    def test_one_blank_price_changes_nothing(self):
        close = np.linspace(100, 160, 260) + np.sin(np.arange(260)) * 3
        whole = prices(close)
        dirty = pd.concat([whole.iloc[:-6], whole.iloc[-6:-5] * np.nan, whole.iloc[-6:]])
        self.assertEqual(card("Sentiment/Tech", GOOD, dirty), card("Sentiment/Tech", GOOD, whole))
        blank_end = pd.concat([whole, whole.iloc[-1:] * np.nan])
        self.assertEqual(card("Sentiment/Tech", GOOD, blank_end), card("Sentiment/Tech", GOOD, whole))

    def test_a_short_history_is_missing_not_neutral(self):
        c = card("Sentiment/Tech", GOOD, prices([100, 101, 102]))
        self.assertEqual((c["score"], c["have"], c["total"]), (None, 0, 4))

    def test_the_more_it_falls_the_better_is_over(self):
        crashed = np.concatenate([np.linspace(100, 200, 240), np.linspace(196, 90, 20)])
        c = card("Sentiment/Tech", GOOD, prices(crashed))
        self.assertEqual(c["score"], 0.0)
        self.assertEqual(points(c, "Sold heavily"), 0)
        dip = np.concatenate([np.linspace(100, 300, 245), np.linspace(297, 262, 15)])
        self.assertEqual(points(card("Sentiment/Tech", GOOD, prices(dip)), "longer trend is still up"), 25)

    def test_heavy_selling_is_not_interest(self):
        close = [100 + i * 0.1 for i in range(80)]
        volume = [1000.0] * 79 + [5000.0]
        up, down, flat = (card("Sentiment/Tech", GOOD, prices([*close[:-1], last], volume)) for last in (112.0, 102.0, close[-2]))
        self.assertEqual((points(up, "price rose"), points(down, "price fell"), points(flat, "Nothing unusual")), (10, -10, 0))
        self.assertIn("5.0 times the usual trading", texts(up))

    def test_strength_is_the_one_charts_show(self):
        close = pd.Series(100 + np.cumsum(np.random.default_rng(5).normal(0, 1, 120)))
        shown = int(re.search(r"strength (\d+) of 100", texts(card("Sentiment/Tech", GOOD, prices(close))))[1])
        self.assertEqual(shown, round(rsi(close).iloc[-1]))

    def test_calm_and_wild_prices(self):
        rng = np.random.default_rng(2)
        for swing, word in ((0.008, "calm"), (0.03, "normal"), (0.05, "jumpy")):
            close = 100 * np.exp(np.cumsum(rng.normal(0, swing, 250)))
            self.assertIn(f"That is {word}", texts(card("Competitive", GOOD, prices(close))))


class Amounts(unittest.TestCase):
    def test_indian_grouping(self):
        self.assertEqual([factors.grouped(v) for v in (0, 999, 1000, 129041, 1234567, 123456789, -52000)],
                         ["0", "999", "1,000", "1,29,041", "12,34,567", "12,34,56,789", "-52,000"])

    def test_only_as_exact_as_needed(self):
        self.assertEqual([factors.rupees(v) for v in (0.8, 1.6, 8.54, 8.0, 24.3, 129041)], ["₹0.80", "₹1.60", "₹8.5", "₹8", "₹24", "₹1,29,041"])
        self.assertEqual([factors.crore(v) for v in (0.001, 0.12, 2.4, 9.0, 5200, 1720000)],
                         ["less than ₹1 lakh", "₹12 lakh", "₹2.4 crore", "₹9 crore", "₹5,200 crore", "₹17.2 lakh crore"])
        self.assertEqual([factors.percent(v) for v in (0.4, -0.94, 1.0, -23.6)], ["0.4%", "0.9%", "1%", "24%"])


if __name__ == "__main__":
    unittest.main()
