"""Bank results as filed with NSE. The filings here are tiny but built like real ones."""

import tempfile
import unittest
from datetime import datetime, timedelta
from unittest import mock

from core import bank_quality, company_db, net, paths, screener

HEAD = ('<?xml version="1.0"?><xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance" '
        'xmlns:xbrldi="http://xbrl.org/2006/xbrldi" xmlns:in="http://www.sebi.gov.in/xbrl/in-capmkt">')

# HDFC Bank, September 2026 quarter, in crore
HDFC = {"GrossNonPerformingAssets": 35809.7, "NonPerformingAssets": 11850.86, "PercentageOfGrossNpa": 0.0111,
        "PercentageOfNpa": 0.0037, "CET1Ratio": 0.1887, "AdditionalTier1Ratio": 0, "ReturnOnAssets": 0.0045,
        "Income": 97257.62, "ProfitLossForThePeriod": 19509.96}
HDFC_HELD = {"Advances": 3195566.06, "Assets": 4577759.77}


def filing(told=HDFC, held=HDFC_HELD, day="2026-09-30", start="2026-07-01", extra="") -> bytes:
    def period(inside):
        return f"<xbrli:entity/><xbrli:period>{inside}</xbrli:period>"

    text = (HEAD + f'<xbrli:context id="Q">{period(f"<xbrli:startDate>{start}</xbrli:startDate><xbrli:endDate>{day}</xbrli:endDate>")}</xbrli:context>'
            + f'<xbrli:context id="D">{period(f"<xbrli:instant>{day}</xbrli:instant>")}</xbrli:context>'
            + f'<xbrli:context id="S">{period(f"<xbrli:instant>{day}</xbrli:instant>")}<xbrli:scenario>'
              '<xbrldi:explicitMember dimension="in:Part">in:RetailMember</xbrldi:explicitMember></xbrli:scenario></xbrli:context>'
            + '<in:Advances contextRef="S">1</in:Advances>'
            + "".join(f'<in:{k} contextRef="Q">{v}</in:{k}>' for k, v in told.items())
            + "".join(f'<in:{k} contextRef="D">{v}</in:{k}>' for k, v in held.items()) + extra + "</xbrli:xbrl>")
    return text.encode()


class ReadingAFiling(unittest.TestCase):
    def read(self, **changes):
        return bank_quality.read_results(filing(HDFC | changes), "2026-09-30")

    def test_hdfc_bank(self):
        got = self.read()
        self.assertEqual((got["gross"], got["net"], got["capital"]), (1.11, 0.37, 18.87))
        self.assertEqual(got["on_assets"], 1.8)          # 0.45% in three months

    def test_return_that_is_yearly_already(self):
        self.assertEqual(self.read(ReturnOnAssets=0.0172)["on_assets"], 1.72)

    def test_return_that_fits_neither_is_worked_out(self):
        self.assertAlmostEqual(self.read(ReturnOnAssets=0.09)["on_assets"], 100 * 4 * 19509.96 / 4577759.77, 2)

    def test_wrong_percentage_is_replaced_by_the_amounts(self):
        got = self.read(PercentageOfGrossNpa=1.11, PercentageOfNpa=0.37)      # percent instead of a fraction
        self.assertEqual((got["gross"], got["net"]), (1.11, 0.37))
        self.assertEqual(self.read(PercentageOfGrossNpa=0.05)["gross"], 1.11)

    def test_left_empty_is_not_a_perfect_bank(self):
        got = self.read(GrossNonPerformingAssets=0, NonPerformingAssets=0, PercentageOfGrossNpa=0, PercentageOfNpa=0)
        self.assertEqual((got["gross"], got["net"]), (None, None))

    def test_a_bank_that_does_not_lend_has_no_bad_loans(self):
        none = {"GrossNonPerformingAssets": 0, "NonPerformingAssets": 0, "PercentageOfGrossNpa": 0, "PercentageOfNpa": 0}
        got = bank_quality.read_results(filing(HDFC | none, {"Advances": 0.04, "Assets": 5893.87}), "2026-09-30")
        self.assertEqual((got["gross"], got["net"]), (0, 0))

    def test_only_the_half_year_is_given(self):
        # Jammu & Kashmir Bank's corrected filing leaves the quarter out.
        content = filing(HDFC | {"ReturnOnAssets": 0.0091, "ProfitLossForThePeriod": 38569.68}, start="2026-04-01")
        got = bank_quality.read_results(content, "2026-09-30")
        self.assertEqual((got["on_assets"], list(got["profit"])), (1.82, ["6"]))

    def test_unreadable_files_are_refusals(self):
        for content in (b"<html>busy</html", b"", b'<!DOCTYPE x [<!ENTITY a "b">]><x/>', filing(day="2026-06-30")):
            with self.subTest(content[:20]), self.assertRaises(net.Unavailable):
                bank_quality.read_results(content, "2026-09-30")


def row(symbol="HDFCBANK", day="30-SEP-2026", kind="Standalone", version=10, form="BANKING"):
    return {"symbol": symbol, "qe_Date": day, "consolidated": kind, "seq_Id": str(version), "ixbrl": f"https://page/{version}",
            "xbrl": f"https://nsearchives.nseindia.in/corporate/xbrl/INTEGRATED_FILING_{form}_{version}_WEB.xml"}


class Refreshing(unittest.TestCase):
    def setUp(self):
        paths.set_data_root(tempfile.mkdtemp())
        self.now = datetime(2026, 12, 27, 20, 0, tzinfo=paths.IST)
        self.rows, self.files, self.asked, self.listed = [], {}, [], []
        for patch in (mock.patch.object(paths, "now_ist", lambda: self.now), mock.patch.object(net, "get", self.get),
                      mock.patch.object(net, "nse_json", self.nse_json),
                      mock.patch.object(screener, "bad_loans", lambda s: self.lenders.get(s, {}))):
            patch.start()
            self.addCleanup(patch.stop)
        self.lenders = {}

    def nse_json(self, url, **_):
        self.listed.append(url)
        if isinstance(self.rows, Exception):
            raise self.rows
        return {"data": self.rows}

    def get(self, url, **_):
        self.asked.append(url)
        content = self.files[int(url.rsplit("_", 2)[1])]
        if isinstance(content, Exception):
            raise content
        return mock.Mock(status_code=200, content=content)

    def test_growth_against_the_same_quarter_a_year_before(self):
        self.rows = [row(version=10), row(day="30-SEP-2025", version=5), row(day="30-JUN-2026", version=8),
                     row(kind="Consolidated", version=11)]
        self.files = {10: filing(), 5: filing(HDFC | {"Income": 91040.74, "ProfitLossForThePeriod": 18641.0},
                                              day="2025-09-30", start="2025-07-01")}
        self.assertEqual(bank_quality.refresh(["hdfcbank.ns"])["fetched"], 1)
        got = bank_quality.get("HDFCBANK")
        self.assertEqual((got["gross_bad_loans_pct"], got["quarter"], got["url"]), (1.11, "2026-09-30", "https://page/10"))
        self.assertAlmostEqual(got["income_growth"], 0.0683, 4)
        self.assertAlmostEqual(got["profit_growth"], 0.0466, 4)
        self.assertTrue(all("nsearchives.nseindia.com" in url for url in self.asked))

    def test_a_correction_replaces_the_first_filing(self):
        self.rows = [row(version=10), row(version=12)]
        self.files = {12: filing(HDFC | {"GrossNonPerformingAssets": 71619.4, "PercentageOfGrossNpa": 0.0219})}
        bank_quality.refresh(["HDFCBANK"])
        self.assertEqual(bank_quality.get("HDFCBANK")["gross_bad_loans_pct"], 2.19)

    def test_asks_again_only_when_new_results_can_be_out(self):
        self.rows, self.files = [row()], {10: filing()}
        bank_quality.refresh(["HDFCBANK"])
        self.now += timedelta(days=3)
        self.assertEqual(bank_quality.refresh(["HDFCBANK"])["fresh"], 1)
        self.assertEqual(len(self.listed), 1)
        self.now = datetime(2027, 1, 14, 20, 0, tzinfo=paths.IST)        # December results season
        bank_quality.refresh(["HDFCBANK"])
        self.assertEqual((len(self.listed), len(self.asked)), (2, 1))    # the known file is not downloaded again

    def test_a_refusal_keeps_the_old_answer(self):
        self.rows, self.files = [row()], {10: filing()}
        bank_quality.refresh(["HDFCBANK"])
        self.now += timedelta(days=40)
        for refusal in ("list", "file"):
            if refusal == "list":
                self.rows = net.Blocked("no", 403)
            else:
                self.rows, self.files = [row(version=11)], {11: net.Blocked("no", 403)}
            out = bank_quality.refresh(["HDFCBANK"])
            self.assertEqual((out["failed"], out["blocked"], out["unknown"]), (["HDFCBANK"], True, []))
            self.assertEqual(bank_quality.get("HDFCBANK")["gross_bad_loans_pct"], 1.11)

    def test_lenders_that_are_not_banks(self):
        self.rows = [row("BAJFINANCE", form="NBFC_INDAS")]
        self.lenders = {"BAJFINANCE": {"figures_to": "2026-09-30", "gross_bad_loans_pct": 1.33, "net_bad_loans_pct": 0.53},
                        "OLD": {"figures_to": "2019-03-31", "gross_bad_loans_pct": 2.0, "net_bad_loans_pct": 1.0}}
        out = bank_quality.refresh(["BAJFINANCE", "OLD", "RECLTD"])
        self.assertEqual(sorted(out["unknown"]), ["OLD", "RECLTD"])
        got = bank_quality.get("BAJFINANCE")
        self.assertEqual((got["gross_bad_loans_pct"], got["capital_pct"], got["source"]), (1.33, None, "Screener.in"))
        self.assertIsNone(bank_quality.get("RECLTD"))
        self.assertIsNone(bank_quality.get("NEVERASKED"))

    def test_one_list_serves_many_banks(self):
        names = [f"BANK{i}" for i in range(6)]
        self.rows = [row(n, version=i) for i, n in enumerate(names)]
        self.files = {i: filing() for i in range(6)}
        stop = mock.Mock(is_set=mock.Mock(side_effect=[False] * 4 + [True] * 9))
        out = bank_quality.refresh(names, stop=stop)
        self.assertEqual((out["fetched"], len(out["failed"]), len(self.listed)), (4, 2, 2))
        self.assertEqual(len(company_db.load("bank")), 4)                # stopping keeps what was read


if __name__ == "__main__":
    unittest.main()
