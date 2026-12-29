"""The rules that turn raw answers into figures, each tried on the kind of company that needs it."""

import calendar
import unittest
from datetime import date

from core import clean_facts

TODAY = date(2026, 12, 27)
ASKED = "2026-12-26T18:00:00+05:30"


def seconds(day: str) -> int:
    return calendar.timegm(date.fromisoformat(day).timetuple())


def yahoo(**changes) -> dict:
    """A healthy company: 100 shares of ₹50, profit 250, sales 2,000, own money 1,250, debt 500."""
    raw = {"longName": "Plain Works Limited", "sector": "Industrials", "industry": "Tools", "financialCurrency": "INR",
           "regularMarketPrice": 50.0, "marketCap": 5000.0, "sharesOutstanding": 100.0, "enterpriseValue": 5400.0,
           "trailingPE": 20.0, "forwardPE": 18.0, "pegRatio": 1.0, "trailingEps": 2.5, "bookValue": 12.5,
           "netIncomeToCommon": 250.0, "totalRevenue": 2000.0, "ebitda": 450.0, "totalDebt": 500.0, "totalCash": 100.0,
           "debtToEquity": 40.0, "currentRatio": 1.8, "grossMargins": 0.4, "revenueGrowth": 0.12,
           "earningsGrowth": 0.15, "earningsQuarterlyGrowth": 0.16, "dividendYield": 0.01,
           "targetMeanPrice": 60.0, "numberOfAnalystOpinions": 5, "fiftyTwoWeekHigh": 70.0, "fiftyTwoWeekLow": 40.0,
           "mostRecentQuarter": seconds("2026-09-30")}
    raw.update(changes)
    return {k: v for k, v in raw.items() if v is not None}


def accounts(**changes) -> list[dict]:
    row = {"year": 2026, "on": "2026-03-31", "revenue": 1800.0, "profit": 230.0, "op_cash": 300.0, "fcf": 200.0,
           "debt": 480.0, "equity": 1200.0, "current_assets": 900.0, "current_liabilities": 600.0, "gross_profit": 700.0}
    return [row | changes]


def look(raw: dict, **more) -> dict:
    more.setdefault("years", accounts())
    return clean_facts.figures(raw, ASKED, TODAY, **more)


class OrdinaryCompany(unittest.TestCase):
    def test_ratios_are_worked_out_from_amounts(self):
        got = look(yahoo())
        f = got["fields"]
        self.assertEqual(set(f), set(clean_facts.KEYS))
        self.assertEqual((f["market_cap"], f["pe"], f["pb"]), (5000, 20, 4))
        self.assertAlmostEqual(f["roe"], 0.2)
        self.assertAlmostEqual(f["profit_margin"], 0.125)
        self.assertAlmostEqual(f["ev_ebitda"], 5400 / 450)
        self.assertEqual((f["free_cash_flow"], f["operating_cash_flow"]), (200, 300))
        self.assertEqual((got["missing"], got["completeness"], got["notes"]), ([], 100, []))
        self.assertEqual(got["figures_to"], "2026-09-30")

    def test_newest_nse_price_is_used_instead_of_the_one_from_the_day_facts_were_read(self):
        f = look(yahoo(), listed={"shares": 100, "close": 25.0, "on": "2026-12-24"})["fields"]
        self.assertEqual((f["price"], f["market_cap"], f["pe"], f["forward_pe"], f["peg"]), (25, 2500, 10, 9, 0.5))

    def test_unknown_company_is_empty_not_zero(self):
        got = look({}, years=[])
        self.assertTrue(all(v is None for k, v in got["fields"].items() if k != "currency_converted"))
        self.assertEqual(got["completeness"], 0)
        self.assertIn("pe", got["missing"])

    def test_yahoos_beta_is_not_passed_on(self):
        self.assertIsNone(look(yahoo() | {"beta": 0.02})["fields"]["beta"])

    def test_no_growth_stays_zero(self):
        f = look(yahoo(revenueGrowth=-0.0, earningsGrowth=0.0, earningsQuarterlyGrowth=0.0))["fields"]
        self.assertEqual(str(f["revenue_growth"]), "0.0")
        self.assertEqual(f["earnings_growth"], 0)

    def test_zero_that_means_no_figure_is_not_a_margin(self):
        f = look(yahoo(grossMargins=0.0), years=accounts(gross_profit=None))["fields"]
        self.assertIsNone(f["gross_margin"])

    def test_company_with_hardly_any_sales_has_no_margin(self):
        got = look(yahoo(totalRevenue=10.0, netIncomeToCommon=-900.0))
        self.assertIsNone(got["fields"]["profit_margin"])
        self.assertIn("hardly any sales", " ".join(got["notes"]))

    def test_banks_are_not_asked_for_factory_figures(self):
        got = look(yahoo(sector="Financial Services", currentRatio=None, debtToEquity=None, ebitda=None, grossMargins=0.0))
        self.assertEqual((got["missing"], got["completeness"]), ([], 100))
        self.assertIsNone(got["fields"]["free_cash_flow"])


class LossIsNotAGap(unittest.TestCase):
    def test_loss_leaves_no_pe_but_nothing_missing(self):
        got = look(yahoo(netIncomeToCommon=-300.0, trailingEps=-3.0, trailingPE=None, earningsGrowth=None,
                         earningsQuarterlyGrowth=None, ebitda=-50.0))
        f = got["fields"]
        self.assertIsNone(f["pe"])
        self.assertIsNone(f["ev_ebitda"])
        self.assertEqual((f["eps"], f["ebitda"]), (-3, -50))
        self.assertEqual(got["missing"], [])

    def test_two_profits_that_do_not_agree(self):
        # Horizon Industrial Parks: a loss of ₹54 crore, and a profit of 52 paise a share.
        got = look(yahoo(netIncomeToCommon=-300.0, trailingEps=0.52, trailingPE=96.0))
        self.assertEqual((got["fields"]["pe"], got["fields"]["eps"]), (None, -3))
        self.assertIn("do not agree", " ".join(got["notes"]))
        # Shah Alloys: the total is three times too high, so its P/E was 1.2.
        self.assertEqual(look(yahoo(netIncomeToCommon=750.0))["fields"]["pe"], 20)

    def test_profit_per_share_is_broken_after_a_split(self):
        # Shankara Buildpro: Yahoo's P/E said 22.5 and the real one was 12.6.
        raw = yahoo(trailingEps=1.4, lastSplitFactor="5:1", lastSplitDate=seconds("2026-10-08"))
        self.assertEqual(look(raw)["fields"]["pe"], 20)

    def test_owing_more_than_it_owns(self):
        got = look(yahoo(bookValue=-4.0, debtToEquity=None))
        f = got["fields"]
        self.assertEqual((f["pb"], f["roe"], f["debt_equity"], f["book_value"]), (None, None, None, -4))
        self.assertEqual(got["missing"], [])

    def test_no_debt_is_zero_debt(self):
        self.assertEqual(look(yahoo(totalDebt=0.0, debtToEquity=None))["fields"]["debt_equity"], 0)


class OneTimeGain(unittest.TestCase):
    """JSW Steel, 2026: ₹15,085 crore of a profit of ₹28,439 crore came once."""

    def test_it_is_not_part_of_the_profit(self):
        f = look(yahoo(), gains={"2026-09-30": 150.0, "2025-06-30": 90.0})["fields"]
        self.assertEqual((f["one_time_gain"], f["eps"], f["pe"], f["peg"]), (150, 1, 50, 2.5))
        self.assertAlmostEqual(f["roe"], 0.08)
        self.assertAlmostEqual(f["profit_margin"], 0.05)

    def test_a_loss_that_comes_once_is_not_added_back(self):
        f = look(yahoo(), gains={"2026-09-30": -80.0})["fields"]
        self.assertEqual((f["one_time_gain"], f["pe"]), (0, 20))

    def test_without_the_gain_it_can_be_a_loss(self):
        got = look(yahoo(), gains={"2026-09-30": 400.0})           # Vodafone Idea, whose debt was forgiven
        self.assertEqual((got["fields"]["pe"], got["fields"]["eps"], got["missing"]), (None, -1.5, []))

    def test_one_of_another_quarter_says_nothing(self):
        for gains in ({"2026-06-30": 150.0}, {}, None):
            f = look(yahoo(), gains=gains)["fields"]
            self.assertEqual((f["one_time_gain"], f["pe"]), (None, 20))

    def test_dollars_and_financial_companies(self):
        raw = yahoo(financialCurrency="USD", netIncomeToCommon=2.5, trailingEps=None)
        f = look(raw, gains={"2026-09-30": 1.5}, rates={"USD": {"now": 100.0}})["fields"]
        self.assertEqual((f["one_time_gain"], f["pe"]), (150, 50))
        f = look(yahoo(sector="Financial Services"), gains={"2026-09-30": 150.0})["fields"]
        self.assertEqual((f["one_time_gain"], f["pe"]), (None, 20), "for a broker or a holding company such gains are the business")


class ShareCount(unittest.TestCase):
    listed = {"shares": 200, "close": 25.0, "on": "2026-12-24"}

    def test_yahoo_forgot_a_bonus_issue(self):
        # LIC: 1:1 bonus in May, still the old number of shares at Yahoo in December.
        got = look(yahoo(regularMarketPrice=25.0, bookValue=6.25), listed=self.listed)
        self.assertEqual((got["fields"]["shares"], got["fields"]["market_cap"], got["fields"]["pb"]), (200, 5000, 4))

    def test_higher_count_when_nothing_settles_it(self):
        got = look(yahoo(sharesOutstanding=300.0), listed=self.listed)
        self.assertEqual(got["fields"]["shares"], 300)
        self.assertIn("do not agree", " ".join(got["notes"]))

    def test_the_companys_own_filing_settles_it(self):
        own = {"shares": 201, "as_of": "2026-09-30"}
        self.assertEqual(look(yahoo(sharesOutstanding=300.0), listed=self.listed, filing=own)["fields"]["shares"], 200)

    def test_an_old_filing_settles_nothing(self):
        old = {"shares": 200, "as_of": "2021-12-31"}
        self.assertEqual(look(yahoo(sharesOutstanding=300.0), listed=self.listed, filing=old)["fields"]["shares"], 300)

    def test_new_shares_only_the_filing_knows_of(self):
        own = {"shares": 900, "as_of": "2026-12-17"}
        self.assertEqual(look(yahoo(), listed=self.listed, filing=own)["fields"]["shares"], 900)

    def test_one_of_two_classes_of_shares(self):
        # GACM Technologies DVR: a tenth of the shares, but the profit is the whole company's.
        raw = yahoo(sharesOutstanding=20.0, impliedSharesOutstanding=200.0, regularMarketPrice=25.0)
        f = look(raw, listed={"shares": 20, "close": 25.0, "on": "2026-12-24"})["fields"]
        self.assertEqual((f["shares"], f["pe"]), (200, 20))

    def test_split_after_the_facts_were_read(self):
        split = [{"kind": "split", "ex_date": "2026-12-27", "factor": 5.0}]
        f = look(yahoo(), listed={"shares": 100, "close": 50.0, "on": "2026-12-24"}, actions=split)["fields"]
        self.assertEqual((f["shares"], f["price"], f["market_cap"], f["pe"], f["pb"]), (500, 10, 5000, 20, 4))
        self.assertEqual((f["eps"], f["target_price"], f["high_52w"]), (0.5, 12, 14))

    def test_announced_split_changes_nothing_yet(self):
        split = [{"kind": "split", "ex_date": "2027-01-15", "factor": 5.0}]
        self.assertEqual(look(yahoo(), actions=split)["fields"]["shares"], 100)


class BookValue(unittest.TestCase):
    def test_not_corrected_for_a_split(self):
        # JSW Dulux: ten times too high after a 10:1 split, so it looked like half its book value.
        got = look(yahoo(bookValue=125.0, lastSplitFactor="10:1", lastSplitDate=seconds("2026-10-22")))
        self.assertAlmostEqual(got["fields"]["pb"], 5000 / 1200)
        self.assertIn("does not fit", " ".join(got["notes"]))

    def test_not_corrected_for_a_split_and_no_debt_to_check_with(self):
        raw = yahoo(bookValue=125.0, totalDebt=0.0, debtToEquity=None, lastSplitFactor="10:1", lastSplitDate=seconds("2026-10-22"))
        self.assertAlmostEqual(look(raw)["fields"]["pb"], 4)

    def test_a_tiny_rounded_debt_ratio_proves_nothing(self):
        # TD Power Systems: debt of ₹71,000 and a debt to equity ratio of "0.001".
        raw = yahoo(totalDebt=0.0071, debtToEquity=0.001)
        self.assertEqual(look(raw)["fields"]["pb"], 4)

    def test_outside_owners_of_subsidiaries_do_not_count(self):
        # Vedanta: half of the group's money belongs to outsiders.
        self.assertEqual(look(yahoo(debtToEquity=20.0))["fields"]["pb"], 4)


class SameFormulaAllYear(unittest.TestCase):
    def test_december_results_without_a_balance_sheet(self):
        """After the June and December results Yahoo has no return on equity, current ratio
        or cash flow. The old scans lost those for 9 of 10 companies every time."""
        before = look(yahoo())
        after = look(yahoo(currentRatio=None, mostRecentQuarter=seconds("2026-12-31")))
        self.assertEqual((after["completeness"], after["missing"]), (100, []))
        self.assertEqual(after["fields"]["roe"], before["fields"]["roe"])
        self.assertEqual(after["fields"]["current_ratio"], 1.5)        # from the yearly accounts

    def test_the_newer_balance_sheet_wins(self):
        kept = yahoo() | {"currentRatioOn": "2025-09-30"}
        self.assertEqual(look(kept)["fields"]["current_ratio"], 1.5)
        self.assertEqual(look(kept | {"currentRatioOn": "2026-09-30"})["fields"]["current_ratio"], 1.8)


class Dollars(unittest.TestCase):
    rates = {"USD": {"now": 100.0} | {f"2026-{m:02d}": 99.0 for m in range(1, 13)} | {f"2025-{m:02d}": 90.0 for m in range(1, 13)}}

    def raw(self):
        # Infosys: price, size and figures per share in rupees, everything else in dollars.
        return yahoo(financialCurrency="USD", netIncomeToCommon=2.5, totalRevenue=20.0, ebitda=4.5, totalDebt=5.0,
                     totalCash=1.0, enterpriseValue=5004.0, revenueGrowth=0.01, earningsGrowth=0.0, earningsQuarterlyGrowth=None)

    def test_amounts_become_rupees(self):
        got = look(self.raw(), rates=self.rates)
        f = got["fields"]
        self.assertEqual((f["pe"], f["total_revenue"], f["total_debt"], f["currency_converted"]), (20, 2000, 500, True))
        self.assertAlmostEqual(f["ev_ebitda"], 12)                     # not 900 times
        self.assertIn("US dollars", got["notes"][0])

    def test_growth_is_measured_in_rupees(self):
        f = look(self.raw(), rates=self.rates)["fields"]
        self.assertAlmostEqual(f["revenue_growth"], 1.01 * 99 / 90 - 1)
        self.assertAlmostEqual(f["earnings_growth"], 0.1)

    def test_without_a_rate_the_amounts_are_left_out(self):
        got = look(self.raw(), rates={}, years=[])
        self.assertIsNone(got["fields"]["total_revenue"])
        self.assertIsNone(got["fields"]["ev_ebitda"])
        self.assertFalse(got["fields"]["currency_converted"])

    def test_yearly_accounts_use_the_rate_of_their_own_year(self):
        body = {"TotalRevenue": {"2025-12-31": 10.0, "2026-12-31": 10.0}, "currency": {"2025-12-31": "USD", "2026-12-31": "USD"}}
        self.assertEqual([r["revenue"] for r in clean_facts.year_rows(body, self.rates)], [900, 990])


class Demerger(unittest.TestCase):
    def left(self, day, factor=None):
        return [{"kind": "demerger", "ex_date": day, "factor": factor}]

    def test_profit_of_a_business_that_left_is_not_used(self):
        # Bhagyanagar India: P/E 2.7, because the price lost the business and the profit did not.
        got = look(yahoo(), actions=self.left("2026-10-08"))
        self.assertIsNone(got["fields"]["pe"])
        self.assertIsNone(got["fields"]["pb"])
        self.assertEqual(got["fields"]["market_cap"], 5000)
        self.assertLess(got["completeness"], 60)
        self.assertIn("8 October 2026", " ".join(got["notes"]))

    def test_balance_sheet_from_after_the_split_is_fine(self):
        f = look(yahoo(), actions=self.left("2026-04-30"))["fields"]
        self.assertEqual((f["pe"], f["pb"]), (None, 4))

    def test_small_old_or_future_ones_do_not_matter(self):
        for case in (self.left("2026-10-08", 1.03), self.left("2025-09-01"), self.left("2027-01-20")):
            self.assertEqual(look(yahoo(), actions=case)["fields"]["pe"], 20)


class OldFigures(unittest.TestCase):
    def test_two_year_old_accounts_are_not_todays(self):
        got = look(yahoo(mostRecentQuarter=seconds("2024-09-30")), years=[])
        self.assertIsNone(got["fields"]["pe"])
        self.assertLess(got["completeness"], 60)
        self.assertIn("September 2024", " ".join(got["notes"]))

    def test_a_late_company_is_marked(self):
        got = look(yahoo(mostRecentQuarter=seconds("2026-03-31")))
        self.assertEqual(got["fields"]["pe"], 20)
        self.assertIn("Newer ones should be out", " ".join(got["notes"]))

    page = {"figures_to": "2026-09-30", "profit": 400.0, "eps": 5.0, "sales": 4000.0, "ebitda": 700.0, "debt": 100.0,
            "equity": 1000.0, "revenue_growth": 0.3, "earnings_growth": 0.2, "years": []}

    def test_screener_only_fills_holes(self):
        got = look(yahoo(ebitda=None, enterpriseValue=None), page=self.page)
        self.assertEqual((got["fields"]["ebitda"], got["fields"]["pe"]), (700, 20))
        self.assertIn("Screener.in", " ".join(got["notes"]))

    def test_screener_replaces_figures_that_are_behind(self):
        got = look(yahoo(mostRecentQuarter=seconds("2026-06-30")), page=self.page)
        f = got["fields"]
        self.assertEqual((f["pe"], f["pb"], f["revenue_growth"]), (5000 / 400, 5, 0.3))
        self.assertEqual(got["figures_to"], "2026-09-30")

    def test_an_old_screener_page_is_not_used(self):
        got = look(yahoo(ebitda=None), page=self.page | {"figures_to": "2010-03-31"})
        self.assertIsNone(got["fields"]["ebitda"])

    def test_outsiders_part_of_the_profit_is_not_counted(self):
        # Lloyds Enterprises: the group made ₹275 crore, of which ₹104 crore is for its owners.
        f = look(yahoo(netIncomeToCommon=None, trailingEps=None), page=self.page | {"eps": 1.0})["fields"]
        self.assertEqual(f["pe"], 50)


class Growth(unittest.TestCase):
    def test_new_shares_thin_out_the_profit(self):
        self.assertEqual(look(yahoo(earningsGrowth=0.30, earningsQuarterlyGrowth=0.78))["fields"]["earnings_growth"], 0.30)

    def test_growth_per_share_is_broken_after_a_split(self):
        raw = yahoo(earningsGrowth=0.14, earningsQuarterlyGrowth=0.57, lastSplitFactor="4:3", lastSplitDate=seconds("2026-07-10"))
        self.assertEqual(look(raw)["fields"]["earnings_growth"], 0.57)

    def test_a_bank_is_measured_by_its_own_filing(self):
        filed = {"quarter": "2026-09-30", "income_growth": 0.068, "profit_growth": 0.047}
        raw = yahoo(sector="Financial Services", revenueGrowth=0.81, earningsGrowth=0.21)
        f = look(raw, filed=filed)["fields"]
        self.assertEqual((f["revenue_growth"], f["earnings_growth"]), (0.068, 0.047))
        f = look(raw, filed=filed | {"quarter": "2026-06-30"})["fields"]        # older than what Yahoo has
        self.assertEqual(f["revenue_growth"], 0.81)


class YearRows(unittest.TestCase):
    def test_rows_are_oldest_first_and_gaps_stay_none(self):
        body = {"TotalRevenue": {"2026-03-31": 20.0, "2025-03-31": 10.0}, "NetIncome": {"2026-03-31": -2.0},
                "OperatingCashFlow": {"2026-03-31": 5.0}, "CapitalExpenditure": {"2026-03-31": -8.0},
                "TotalDebt": {"2022-03-31": 1.0}, "currency": {"2026-03-31": "INR", "2025-03-31": "INR", "2022-03-31": "INR"}}
        rows = clean_facts.year_rows(body)
        self.assertEqual([r["year"] for r in rows], [2025, 2026])
        self.assertEqual((rows[1]["profit"], rows[1]["fcf"], rows[0]["profit"], rows[1]["debt"]), (-2, -3, None, None))

    def test_no_accounts(self):
        self.assertEqual(clean_facts.year_rows({}), [])


if __name__ == "__main__":
    unittest.main()
