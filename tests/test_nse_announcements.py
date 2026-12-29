"""Filings: trouble that is over is not trouble, one word proves nothing, a refusal is not "no filings"."""

import itertools
import os
import tempfile
import unittest
from datetime import timedelta
from unittest.mock import patch

from core import net, nse_announcements as filings, paths

_ids = itertools.count(1)


def row(subject, said="", summary=None, symbol="ABC", company="ABC Limited", days_ago=1, **more):
    """One filing as NSE sends it."""
    at = paths.now_ist() - timedelta(days=days_ago)
    return {"symbol": symbol, "sm_name": company, "desc": subject, "attchmntText": said or f"{company} has informed the Exchange about {subject}",
            "voiceSummary": summary, "sort_date": f"{at:%Y-%m-%d %H:%M:%S}", "an_dt": f"{at:%d-%b-%Y %H:%M:%S}", "seq_id": str(next(_ids)),
            "attchmntFile": "https://nsearchives.nseindia.com/corporate/ABC_1.pdf"} | more


def kind(subject, said="", summary=None, **more):
    found = filings.read_filing(row(subject, said, summary, **more))
    return found and found["kind"]


CASE, CIRP = "Action(s) taken or orders passed", "Corporate Insolvency Resolution Process"


class ReadingOne(unittest.TestCase):
    def test_a_tax_commissioner_is_not_a_commission(self):
        text = "ABC Limited received an order from the Deputy Commissioner of State Tax. It imposes a tax demand of Rs. 2,99,39,158 and a penalty."
        self.assertEqual((kind(CASE, summary=text), kind("General Updates", summary=text)), ("TAX", "TAX"))
        self.assertEqual(kind("General Updates", summary="ABC Limited has commissioned its new plant in Pune."), "STARTED")

    def test_a_court_that_approves_a_merger_is_not_insolvency(self):
        for subject in ("Amalgamation/Merger", "Scheme of Arrangement", "General Updates"):
            self.assertEqual(kind(subject, summary="The National Company Law Tribunal sanctioned the Scheme of Amalgamation of XYZ with ABC Limited."), "MERGER")

    def test_a_penalty_that_was_cancelled_is_good_news(self):
        for text in ("The Tribunal set aside the penalty of Rs. 3 crore levied by the Commissioner.", "The authority has dropped the GST demand raised in the show cause notice.",
                     "The adjudication order reflects a Nil Demand under GST."):
            found = filings.read_filing(row(CASE, summary=text))
            self.assertEqual((found["kind"], found["mood"]), ("CASE_WON", "good"), text)
        self.assertEqual(kind(CASE, summary="A penalty of Rs. 40,000 was imposed. The company has asked the exchange for a waiver of the fine."), "FINED")
        self.assertEqual(kind(CASE, summary="The High Court heard the matter. No compensation or penalty was paid."), "CASE")

    def test_no_default_is_not_a_default(self):
        self.assertIsNone(kind("Defaults on Payment of Interest/Principal", "The Company has not defaulted on any loan."))
        self.assertEqual(kind("Defaults on Payment of Interest/Principal", "Disclosure of default on payment of interest on loans from banks"), "DEFAULT")

    def test_a_bank_reporting_a_borrower_is_not_a_fraud_at_the_bank(self):
        self.assertEqual(kind("Fraud/Default/Arrest", company="Bank Of India"), "FRAUD_BANK")
        self.assertEqual(kind("Fraud/Default/Arrest"), "FRAUD")

    def test_raids_and_rumours_of_raids(self):
        self.assertEqual(kind("Press Release", summary="ABC Limited disclosed that the Directorate of Enforcement conducted a search at its office."), "RAID")
        self.assertEqual(kind("Rumour Verification - Regulation 30(11)", summary="These rumors falsely linked the Company to raids by the Enforcement Directorate."), "RUMOUR")

    def test_ratings_have_a_direction(self):
        for text, expected in (("CRISIL has upgraded its rating to CRISIL AA-/Stable from CRISIL A+/Stable.", "RATED_UP"),
                               ("India Ratings revised the long-term rating from IND AA to IND AA- with a Negative Outlook.", "RATED_DOWN"),
                               ("The rating was downgraded to CARE BB.", "RATED_DOWN"), ("CARE Ratings reaffirmed the rating of CARE A+ with a Stable outlook.", "RATED"),
                               ("The rated amount was reduced to Rs. 78 crore from Rs. 91 crore.", "RATED"), ("ABC Limited disclosed an ESG rating of 67.", None)):
            self.assertEqual(kind("Credit Rating", summary=text), expected, text)

    def test_who_leaves(self):
        self.assertEqual(kind("Resignation", "ABC Limited has informed the Exchange regarding Resignation of Mr. A as Chief Financial Officer of the company"), "BOSS_LEFT")
        self.assertEqual(kind("Resignation", "ABC Limited has informed the Exchange regarding Resignation of Mr. A as Independent Director of the company"), "LEFT")
        self.assertEqual(kind("Cessation", "She will cease to be Chairperson of the Audit Committee."), "LEFT")
        self.assertIsNone(kind("Resignation", "Intimation of withdrawal of resignation of Mr. A, Managing Director"))

    def test_auditors(self):
        self.assertEqual(kind("Resignation of Statutory Auditor"), "AUDITOR")
        self.assertEqual(kind("Resignation of Statutory Auditor", summary="The auditors resigned on completion of their term of five years."), "AUDITOR_CHANGE")
        self.assertEqual(filings.read_filing(row("Change in Auditors"))["mood"], "neutral")

    def test_trading_stops_for_different_reasons(self):
        members = "Members of the Exchange are hereby informed that the trading in "
        self.assertIsNone(kind("Suspension of Trading", members + "Non-Convertible Debentures of ABC Limited shall be suspended on account of Maturity."))
        self.assertEqual(kind("Suspension of Trading", members + "equity shares of ABC Limited shall be suspended on account of Consolidation of equity shares."), "PAUSE")
        self.assertEqual(kind("Suspension of Trading", members + "equity shares of ABC Limited shall be suspended on account of non-payment of listing fees."), "HALTED")

    def test_orders_won_and_orders_given(self):
        self.assertEqual(kind("Bagging/Receiving of orders/contracts"), "WON")
        self.assertEqual(kind("Press Release", summary="ABC Limited secured a contract worth approximately 234 crore rupees from IRCON."), "WON")
        self.assertEqual(kind("Awarding of order(s)/contract(s)", summary="ABC Limited placed a purchase order with XYZ for 140 units."), "GAVE_ORDER")

    def test_routine_paper_is_left_out(self):
        for subject in ("Trading Window", "Copy of Newspaper Publication", "Shareholders meeting", "ESOP/ESOS/ESPS", "Something new NSE invented", None):
            self.assertIsNone(kind(subject, "ABC Limited has informed the Exchange about default, fraud and insolvency"), subject)
        self.assertIsNone(kind("Updates", "Pursuant to Regulation 57 we certify that our Company has made timely payment of interest"))
        self.assertIsNone(kind("Updates", "Disclosure under Regulation 7(2) of SEBI (Prohibition Of Insider Trading) Regulations: acquisition of shares"))

    def test_a_small_tax_demand_does_not_matter_much(self):
        small, big = (filings.read_filing(row(CASE, summary=f"The order imposes a GST demand of {amount} on the company.")) for amount in ("Rs. 86,15,524", "Rs. 9,292 crore"))
        self.assertEqual((small["material"], big["material"]), (False, True))

    def test_amounts(self):
        for text, crore in (("Rs. 2,99,39,158", 2.99), ("₹11.44 crore", 11.44), ("INR 18.50 lakh", 0.185), ("INR 14.03 Million", 1.403), ("5,000 million rupees", 500), ("no money", 0)):
            self.assertAlmostEqual(filings._biggest_amount(text), crore, places=2, msg=text)

    def test_the_title_says_what_happened(self):
        summary = ("ABC Limited intimated the order of Mr. Rao. ABC Limited received a Letter of Award from Bengaluru Transport for 700 buses. "
                   "Call 98765 43210 or write to boss@abc.com.")
        self.assertEqual(filings.read_filing(row("Bagging/Receiving of orders/contracts", summary=summary))["title"],
                         "Won an order: It received a Letter of Award from Bengaluru Transport for 700 buses")
        self.assertEqual(filings.read_filing(row("Resignation", summary="ABC Limited intimates the resignation of Mr. Suyash Bhise, Senior Manager. He leaves soon."))["title"],
                         "A director or manager is leaving: It intimates the resignation of Mr. Suyash Bhise, Senior Manager")
        self.assertEqual(filings.read_filing(row("Buyback"))["title"], "Buying back its own shares")
        long = filings.read_filing(row("Acquisition", summary="ABC Limited " + "bought many companies " * 40))["title"]
        self.assertLess(len(long), 240)
        self.assertTrue(long.endswith("…"))

    def test_private_details_and_strange_links_are_dropped(self):
        found = filings.read_filing(row("Agreements", "ABC Limited has informed the Exchange about signing papers with a.b@c.com phone +91 98765 43210",
                                        attchmntFile="javascript:alert(1)"))
        self.assertNotRegex(found["title"], r"@|98765")
        self.assertIsNone(found["url"])

    def test_a_filing_without_a_date_or_symbol_is_ignored(self):
        self.assertIsNone(filings.read_filing(row("Buyback", sort_date=None, an_dt="?")))
        self.assertIsNone(filings.read_filing(row("Buyback", symbol="")))


class Store(unittest.TestCase):
    def setUp(self):
        paths.set_data_root(tempfile.mkdtemp())
        self.asked = []

    def nse(self, rows, fail_from=None):
        """Stands in for NSE: honours dates and subject, and can start refusing."""
        def answer(url, *, params, **_):
            self.asked.append(params)
            if fail_from is not None and len(self.asked) > fail_from:
                raise net.Blocked("NSE refused")
            day = lambda text: "-".join(reversed(text.split("-")))
            start, end = day(params["from_date"]), day(params["to_date"])
            return [r for r in rows if start <= r["sort_date"][:10] <= end and params.get("subject") in (None, r["desc"])]
        return patch("core.net.nse_json", side_effect=answer)

    def load(self, *rows, **more):
        with self.nse(rows, **more):
            return filings.refresh(force=True)


class Serious(Store):
    RUNNING = "ABC Limited has informed the Exchange about the 5th meeting of the Committee of Creditors"

    def test_real_trouble_is_named_with_its_date(self):
        self.load(row(CIRP, self.RUNNING, days_ago=60), row("Defaults on Payment of Interest/Principal", "Disclosure of default on payment of interest", symbol="DEF", days_ago=40),
                  row("Fraud/Default/Arrest", symbol="FRA", days_ago=80), row("Resignation of Statutory Auditor", symbol="AUD", days_ago=3),
                  row("Initiation of Forensic Audit", symbol="FOR", days_ago=20), row("Bagging/Receiving of orders/contracts", symbol="FINE"))
        for symbol, words in (("ABC", "in insolvency"), ("DEF", "did not pay a loan"), ("FRA", "fraud"), ("AUD", "resigned before its time"), ("FOR", "forensic audit")):
            said = filings.serious(symbol)
            self.assertEqual(len(said), 1, symbol)
            self.assertRegex(said[0], words)
            self.assertRegex(said[0], r"\d{1,2} \w{3} \d{4}.*\.$")
        self.assertEqual((filings.serious("FINE"), filings.serious("UNKNOWN")), ([], []))

    def test_a_case_a_court_cancelled_is_over(self):
        """Polycab, October 2026: admitted on the 8th, set aside by the appeal court on the 30th."""
        self.load(row(CIRP, days_ago=25), row(CIRP, "ABC Limited has informed the Exchange about the order passed by NCLAT setting aside the order of NCLT", days_ago=5))
        self.assertEqual(filings.serious("ABC"), [])

    def test_the_last_word_counts(self):
        over = "ABC Limited has informed the Exchange that the insolvency petition against it was withdrawn"
        self.load(row(CIRP, over, days_ago=30), row(CIRP, self.RUNNING, days_ago=4))
        self.assertRegex(filings.serious("ABC")[0], "in insolvency")

    def test_a_dismissed_appeal_does_not_end_an_insolvency(self):
        self.assertEqual(kind(CIRP, "The appellate tribunal dismissed the appeal of the former director"), "INSOLVENCY")
        self.assertEqual(kind(CIRP, "ABC received an application from Indian Bank. The bank had agreed to a settlement framework."), "INSOLVENCY")

    def test_one_vague_old_filing_is_not_held_against_a_company(self):
        self.load(row(CIRP, days_ago=60), row(CIRP, symbol="NEW", days_ago=6))
        self.assertEqual(filings.serious("ABC"), [])
        self.assertRegex(filings.serious("NEW")[0], "Read the filing")

    def test_the_worst_comes_first_and_each_kind_once(self):
        self.load(row("Resignation of Statutory Auditor", days_ago=2), *[row("Defaults on Payment of Interest/Principal", "default on interest", days_ago=d) for d in (5, 9, 30)],
                  row(CIRP, self.RUNNING, days_ago=10))
        said = filings.serious("ABC")
        self.assertEqual([w for s in said for w in ("in insolvency", "did not pay", "resigned") if w in s], ["in insolvency", "did not pay", "resigned"])

    def test_after_90_days_it_is_dropped(self):
        self.load(row("Fraud/Default/Arrest", days_ago=88))
        self.assertTrue(filings.serious("ABC"))
        with patch("core.paths.today_ist", return_value=paths.today_ist() + timedelta(days=4)):
            self.assertEqual(filings.serious("ABC"), [])


class Loading(Store):
    def test_the_list_for_a_page(self):
        self.load(row("Buyback", days_ago=5), row("Trading Window", days_ago=1), row("Dividend", "The Board declared Interim Dividend of Rs. 2 per equity share.", days_ago=2))
        found = filings.filings("abc.ns")
        self.assertEqual([f["title"].split(":")[0] for f in found], ["Paying a dividend, cash for shareholders", "Buying back its own shares"])
        self.assertEqual(set(found[0]), {"title", "date", "mood", "material", "url"})
        self.assertEqual(len(filings.filings("ABC", days=3)), 1)

    def test_the_same_event_filed_twice_is_shown_once(self):
        self.load(row("Resignation of Director/KMP/SMP"), row("Resignation"))
        self.assertEqual(len(filings.filings("ABC")), 1)

    def test_nse_is_asked_little(self):
        self.load(row("Buyback"))
        first = len(self.asked)
        self.assertLess(first, 12)
        with self.nse([]):
            filings.refresh()
        self.assertEqual(len(self.asked), first, "within six hours nothing is asked")
        with self.nse([row("Bonus", days_ago=0)]):
            self.assertEqual(filings.refresh(force=True)["new"], 1)
        self.assertEqual(len(self.asked), first + 1, "later only the days since the last time")
        self.assertEqual(len(filings.filings("ABC")), 2)

    def test_after_a_long_break_the_serious_ones_are_not_missed(self):
        self.load(row("Buyback"))
        with patch("core.paths.today_ist", return_value=paths.today_ist() + timedelta(days=40)):
            self.asked.clear()
            with self.nse([]):
                filings.refresh(force=True)
        self.assertIn("Defaults on Payment of Interest/Principal", [p.get("subject") for p in self.asked])

    def test_a_refusal_is_raised_and_what_arrived_is_kept(self):
        rows = [row("Fraud/Default/Arrest", days_ago=50), row("Buyback", days_ago=1)]
        with self.assertRaises(net.Unavailable):
            self.load(*rows, fail_from=5)
        self.assertIsNone(filings.checked_at(), "it was not checked completely")
        self.assertTrue(filings.serious("ABC"))
        self.load(*rows)
        self.assertEqual(len(filings.filings("ABC")), 1)
        self.assertTrue(filings.checked_at())

    def test_a_refusal_never_wipes_the_saved_filings(self):
        self.load(row("Buyback"))
        with self.assertRaises(net.Unavailable):
            self.load(fail_from=len(self.asked))
        self.assertEqual(len(filings.filings("ABC")), 1)

    def test_an_answer_in_another_form_is_not_no_filings(self):
        with patch("core.net.nse_json", return_value={"message": "try later"}), self.assertRaises(net.Unavailable):
            filings.refresh(force=True)

    def test_before_the_first_load(self):
        self.assertEqual((filings.filings("ABC"), filings.serious("ABC"), filings.checked_at()), ([], [], None))
        self.assertFalse(os.path.exists(paths.market("filings.json")))

    def test_filings_from_before_a_rename_are_found(self):
        self.load(row("Fraud/Default/Arrest", symbol="OLDNAME", days_ago=30))
        with patch("core.universe.former_names", return_value=["OLDNAME"]):
            self.assertEqual(len(filings.serious("NEWNAME")), 1)

    def test_old_ordinary_filings_are_forgotten(self):
        self.load(row("Buyback", days_ago=10), row("Fraud/Default/Arrest", days_ago=10))
        with patch("core.paths.today_ist", return_value=paths.today_ist() + timedelta(days=25)), self.nse([]):
            filings.refresh(force=True)
        kinds = [f["kind"] for f in paths.read_json(paths.market("filings.json"))["filings"]["ABC"]]
        self.assertEqual(kinds, ["FRAUD"])


if __name__ == "__main__":
    unittest.main()
