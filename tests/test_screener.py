"""Reading Screener's company pages. The pages here are made up but laid out like real ones."""

import tempfile
import unittest
from datetime import datetime
from unittest import mock

from core import net, paths, screener

NOW = datetime(2026, 12, 27, 20, 0, tzinfo=paths.IST)
CRORE = 1e7


def table(section: str, heads: list[str], rows: dict[str, list]) -> str:
    head = "".join(f"<th>{h}</th>" for h in ["", *heads])
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in [name, *cells]) + "</tr>" for name, cells in rows.items())
    return f'<section id="{section}"><table class="data-table"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></section>'


def company(quarters=("Sep 2025", "Dec 2025", "Mar 2026", "Jun 2026", "Sep 2026"), years=("Mar 2025", "Mar 2026"),
            ttm=True, mark="", **quarter_rows) -> str:
    q = {"Sales +": [100, 110, 130, 115, 120], "Sales growth": ["1%"] * 5, "Net Profit +": [10, 11, 13, 12, 15],
         "EPS in Rs": ["1.0", "1.1", "1.3", "1.2", "1.5"], "Operating Profit": [20, 21, 25, 22, 26]} | quarter_rows
    y = {"Sales +": ["1,000", "1,460"], "Net Profit +": [90, 140], "EPS in Rs": [9, 14], "Operating Profit": [180, 250]}
    more = ["TTM"] if ttm else []
    extra = {"Sales +": ["1,475"], "Net Profit +": [51], "EPS in Rs": ["5.1"], "Operating Profit": [94]} if ttm else {}
    marked = [f"{d}{mark}" for d in years]
    return ('<ul id="top-ratios"><li><span class="name">Current Price</span> <span class="number">999</span></li></ul>'
            + table("quarters", [f"{d}{mark}" for d in quarters], q)
            + table("profit-loss", marked + more, {k: v[:len(years)] + extra.get(k, []) for k, v in y.items()})
            + table("balance-sheet", marked + [f"Sep 2026{mark}"], {"Equity Capital": [10, 10, 10], "Reserves": [200, 250, 290],
                                                                     "Borrowings +": [50, 40, 30]})
            + table("cash-flow", marked, {"Cash from Operating Activity +": [80, 120], "Free Cash Flow": [30, "-60"]}))


OLD = company(quarters=(), years=("Mar 2009", "Mar 2010"), ttm=False)


class Answer:
    def __init__(self, text="", status=200):
        self.text, self.status_code = text, status


class ReadingAPage(unittest.TestCase):
    def test_amounts_in_rupees(self):
        got = screener.read(company())
        self.assertEqual(got["figures_to"], "2026-09-30")
        self.assertEqual((got["profit"], got["sales"], got["ebitda"], got["eps"]), (51 * CRORE, 1475 * CRORE, 94 * CRORE, 5.1))
        self.assertEqual((got["debt"], got["equity"]), (30 * CRORE, 300 * CRORE))
        self.assertEqual((got["op_cash"], got["fcf"]), (120 * CRORE, -60 * CRORE))

    def test_growth_compares_the_same_quarter_a_year_apart(self):
        # The old reader compared the last 12 months with the last year, which overlap by half.
        got = screener.read(company())
        self.assertAlmostEqual(got["revenue_growth"], 0.20)
        self.assertAlmostEqual(got["earnings_growth"], 0.50)

    def test_growth_needs_that_very_quarter(self):
        got = screener.read(company(quarters=("Jun 2025", "Dec 2025", "Mar 2026", "Jun 2026", "Sep 2026")))
        self.assertIsNone(got["revenue_growth"])

    def test_no_growth_from_a_loss(self):
        self.assertIsNone(screener.read(company(**{"Net Profit +": [-5, 11, 13, 12, 15]}))["earnings_growth"])

    def test_twelve_months_from_quarters_when_the_page_has_no_such_column(self):
        got = screener.read(company(ttm=False, mark=" (S)"))
        self.assertEqual(got["profit"], 51 * CRORE)
        self.assertEqual(got["figures_to"], "2026-09-30")

    def test_quarters_with_a_hole_give_no_twelve_months(self):
        got = screener.read(company(quarters=("Sep 2025", "Oct 2025", "Mar 2026", "Jun 2026", "Sep 2026"), ttm=False))
        self.assertIsNone(got["profit"])

    def test_yearly_accounts(self):
        got = screener.read(company())["years"]
        self.assertEqual([y["year"] for y in got], [2025, 2026])
        self.assertEqual((got[1]["revenue"], got[1]["equity"], got[1]["fcf"]), (1460 * CRORE, 260 * CRORE, -60 * CRORE))

    def test_a_year_of_fifteen_months_is_left_out(self):
        self.assertEqual([y["year"] for y in screener.read(company(years=("Mar 2025 15m", "Mar 2026")))["years"]], [2026])

    def test_empty_newest_cell_is_not_filled_with_an_older_one(self):
        self.assertIsNone(screener.read(company(**{"Gross NPA %": ["1.2%", "1.1%", "1.0%", "0.9%", ""]}))["gross_bad_loans_pct"])

    def test_something_else_than_a_company_page_is_a_refusal(self):
        with self.assertRaises(net.Blocked):
            screener.read("<html><title>Verify you are human</title></html>")


class ChoosingAPage(unittest.TestCase):
    def setUp(self):
        paths.set_data_root(tempfile.mkdtemp())
        self.asked = []
        for patch in (mock.patch.object(paths, "now_ist", lambda: NOW), mock.patch.object(net, "get", self.get)):
            patch.start()
            self.addCleanup(patch.stop)

    def get(self, url, **_):
        self.asked.append(url)
        answer = self.pages["consolidated" if url.endswith("/consolidated/") else "alone"]
        if isinstance(answer, Exception):
            raise answer
        return Answer(status=answer) if isinstance(answer, int) else Answer(answer)

    def test_group_page_is_enough_when_it_is_new(self):
        self.pages = {"consolidated": company(), "alone": 500}
        self.assertEqual(screener.page("reliance.ns")["sales"], 1475 * CRORE)
        self.assertEqual(self.asked, ["https://www.screener.in/company/RELIANCE/consolidated/"])

    def test_group_page_that_ended_years_ago(self):
        # Colgate: its group page stops in 2010, and was used as if it were today's.
        self.pages = {"consolidated": OLD, "alone": company()}
        self.assertEqual(screener.page("COLPAL")["figures_to"], "2026-09-30")

    def test_both_old_gives_the_newer_one_with_its_date(self):
        self.pages = {"consolidated": OLD, "alone": 404}
        self.assertEqual(screener.page("X")["figures_to"], "2010-03-31")

    def test_unknown_company(self):
        self.pages = {"consolidated": 404, "alone": 404}
        self.assertEqual(screener.page("NOSUCH"), {})

    def test_being_refused_is_never_an_empty_answer(self):
        for refusal in (net.Blocked("busy", 429), net.Unavailable("down"), 503):
            self.pages = {"consolidated": refusal, "alone": company()}
            with self.assertRaises(net.Unavailable):
                screener.page("ACC")

    def test_symbols_with_an_ampersand(self):
        self.pages = {"consolidated": company(), "alone": 404}
        screener.page("M&M")
        self.assertIn("/M%26M/", self.asked[0])

    def test_lenders_report_bad_loans_for_the_company_alone(self):
        npa = {"Gross NPA %": ["1.2%", "1.1%", "1.0%", "0.9%", "3.87%"], "Net NPA %": ["1%"] * 4 + ["3.41%"]}
        self.pages = {"consolidated": company(), "alone": company(**npa)}
        got = screener.bad_loans("MUTHOOTFIN")
        self.assertEqual((got["gross_bad_loans_pct"], got["net_bad_loans_pct"]), (3.87, 3.41))
        self.assertEqual(len(self.asked), 1)


if __name__ == "__main__":
    unittest.main()
