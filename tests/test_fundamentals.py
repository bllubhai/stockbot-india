"""Getting and keeping company facts: being blocked, stopped, or answered half."""

import calendar
import io
import os
import tempfile
import threading
import time
import unittest
import zipfile
from datetime import date, datetime, timedelta
from unittest import mock

from core import clean_facts, company_db, fundamentals, net, paths, screener, yahoo

START = datetime(2026, 12, 27, 20, 0, tzinfo=paths.IST)


def seconds(day: str) -> int:
    return calendar.timegm(date.fromisoformat(day).timetuple())


def answer(**changes) -> dict:
    raw = {"longName": "Plain Works Limited", "sector": "Industrials", "industry": "Tools", "financialCurrency": "INR",
           "regularMarketPrice": 50.0, "marketCap": 5000.0, "sharesOutstanding": 100.0, "trailingPE": 20.0,
           "bookValue": 12.5, "netIncomeToCommon": 250.0, "totalRevenue": 2000.0, "ebitda": 450.0, "totalDebt": 500.0,
           "totalCash": 100.0, "debtToEquity": 40.0, "currentRatio": 1.8, "revenueGrowth": 0.12, "earningsGrowth": 0.15,
           "mostRecentQuarter": seconds("2026-09-30"), "longBusinessSummary": "a long text nobody reads"}
    return {k: v for k, v in (raw | changes).items() if v is not None}


def accounts(day="2026-03-31") -> dict:
    return {"TotalRevenue": {day: 1800.0}, "NetIncome": {day: 230.0}, "OperatingCashFlow": {day: 300.0},
            "FreeCashFlow": {day: 200.0}, "currency": {day: "INR"}}


class Case(unittest.TestCase):
    """Every site is replaced by something that answers at once."""

    def setUp(self):
        paths.set_data_root(tempfile.mkdtemp())
        self.now, self.asked, self.lock = START, [], threading.Lock()
        self.facts, self.accounts, self.pages, self.gains = {}, {}, {}, {}      # symbol -> answer or exception
        self.results, self.former = {}, {}
        self.nse = net.Unavailable("NSE is down")
        for target, name, fake in (
                (paths, "now_ist", lambda: self.now), (net, "get", self.nse_file),
                (yahoo, "summary", lambda s, **_: self.reply(self.facts, s, answer())),
                (yahoo, "yearly", lambda s, kinds, **_: self.reply(self.accounts, s, accounts())),
                (screener, "page", lambda s: self.reply(self.pages, s, {})),
                (fundamentals, "_ask_gains", lambda s, *_: self.reply(self.gains, f"gains of {s}", {"2026-09-30": 0.0})),
                (fundamentals, "_actions", lambda: {})):
            self.replace(mock.patch.object(target, name, fake))
        self.replace(mock.patch("core.nse_calendar.last_results_date", lambda s: self.results.get(s)))
        self.replace(mock.patch("core.universe.former_names", lambda s: self.former.get(s, [])))

    def replace(self, patch):
        patch.start()
        self.addCleanup(patch.stop)

    def reply(self, answers, symbol, usual):
        with self.lock:
            self.asked.append(symbol)
        found = answers.get(symbol, usual)
        if callable(found):
            found = found()
        if isinstance(found, Exception):
            raise found
        return dict(found)

    def nse_file(self, url, **_):
        if isinstance(self.nse, Exception):
            raise self.nse
        return mock.Mock(status_code=200 if self.nse else 404, content=self.nse)

    def later(self, **time):
        self.now += timedelta(**time)


class Refresh(Case):
    def test_facts_are_saved_and_cleaned_when_read(self):
        out = fundamentals.refresh([" reliance.ns ", "M&M", "RELIANCE"])
        self.assertEqual((out["fetched"], out["fresh"], out["failed"], out["blocked"]), (2, 0, [], False))
        got = fundamentals.get("reliance.ns")
        self.assertEqual((got["symbol"], got["fields"]["pe"], got["fetched_at"]), ("RELIANCE", 20, "2026-12-27T20:00:00+05:30"))
        self.assertEqual(set(got["fields"]), set(clean_facts.KEYS))
        self.assertEqual(list(fundamentals.get_many(["M&M", "NEVER"])), ["M&M"])
        self.assertIsNone(fundamentals.get("NEVER"))
        self.assertNotIn("longBusinessSummary", company_db.one("yahoo", "M&M")["body"])

    def test_a_block_is_never_saved_as_no_data(self):
        names = [f"S{i:02d}" for i in range(40)]
        fundamentals.refresh(names[:3] + names[30:33])
        self.asked.clear()
        self.later(days=8)
        for n in names[10:]:
            self.facts[n] = net.Blocked("Yahoo is limiting us (too many requests)", 429)
        out = fundamentals.refresh(names)
        self.assertTrue(out["blocked"])
        self.assertEqual(out["unknown"], [])
        self.assertEqual(out["fetched"] + len(out["failed"]), 40)
        self.assertTrue(set(names[10:]) <= set(out["failed"]))
        self.assertLessEqual(len(self.asked), 10 + 2 * fundamentals._WORKERS)      # it stopped asking
        saved = company_db.load("yahoo")
        self.assertTrue(all(r["body"] for r in saved.values()))
        self.assertEqual(saved["S31"]["at"], START.isoformat())                    # old facts are untouched
        self.assertEqual(fundamentals.get("S31")["fields"]["pe"], 20)

        self.facts.clear()                                                          # Yahoo calms down
        out = fundamentals.refresh(names)
        self.assertEqual((out["failed"], out["fetched"] + out["fresh"], out["blocked"]), ([], 40, False))

    def test_stopping_keeps_what_was_read_and_goes_on_from_there(self):
        names, stop = [f"S{i:02d}" for i in range(60)], threading.Event()
        self.facts = {n: lambda: time.sleep(0.005) or answer() for n in names}
        seen = []

        def progress(done, total, text):
            seen.append((done, total))
            if done == 20:
                stop.set()

        out = fundamentals.refresh(names, progress=progress, stop=stop)
        self.assertTrue(out["stopped"])
        self.assertEqual(len(company_db.load("yahoo")), out["fetched"])
        self.assertTrue(20 <= out["fetched"] <= 20 + 2 * fundamentals._WORKERS)
        self.assertEqual(len(out["failed"]), 60 - out["fetched"])
        self.assertEqual(seen[-1], (60, 60))
        self.asked.clear()
        again = fundamentals.refresh(names)
        self.assertEqual((again["fresh"], again["fetched"]), (out["fetched"], 60 - out["fetched"]))
        self.assertEqual(sorted(self.asked), sorted(out["failed"]))

    def test_ctrl_c_stops_at_once(self):
        def progress(done, total, text):
            if done == 5:
                raise KeyboardInterrupt

        self.facts = {f"S{i}": lambda: time.sleep(0.01) or answer() for i in range(200)}
        with self.assertRaises(KeyboardInterrupt):
            fundamentals.refresh([f"S{i}" for i in range(200)], progress=progress)
        self.assertLess(len(self.asked), 30)
        self.assertGreaterEqual(len(company_db.load("yahoo")), 5)

    def test_gives_up_when_the_internet_is_gone(self):
        names = [f"S{i}" for i in range(100)]
        self.facts = {n: net.Unavailable("no network") for n in names}
        out = fundamentals.refresh(names)
        self.assertEqual((out["fetched"], len(out["failed"]), out["blocked"]), (0, 100, False))
        self.assertLess(len(self.asked), 25)
        self.assertEqual(company_db.load("yahoo"), {})

    def test_one_bad_company_does_not_stop_the_others(self):
        self.facts = {"BAD": net.Unavailable("Yahoo answered 500")}
        out = fundamentals.refresh(["A", "BAD", "B", "C"])
        self.assertEqual((out["fetched"], out["failed"]), (3, ["BAD"]))

    def test_important_companies_come_first(self):
        names = [f"S{i:03d}" for i in range(50)]
        fundamentals.refresh(names)
        for i, name in enumerate(self.asked):
            self.assertLess(abs(names.index(name) - i), 2 * fundamentals._WORKERS)

    def test_unknown_company_is_remembered_for_a_few_days(self):
        self.facts = {"NEWCO": {}}
        self.assertEqual(fundamentals.refresh(["NEWCO"])["unknown"], ["NEWCO"])
        got = fundamentals.get("NEWCO")
        self.assertEqual((got["completeness"], got["fields"]["pe"]), (0, None))
        self.later(days=1)
        self.assertEqual(fundamentals.refresh(["NEWCO"])["fresh"], 1)
        self.later(days=2, hours=1)
        self.facts = {}
        self.assertEqual(fundamentals.refresh(["NEWCO"])["unknown"], [])

    def test_company_still_known_by_its_old_symbol(self):
        self.facts, self.former = {"HEGAM": {}}, {"HEGAM": ["HEG"]}
        self.assertEqual(fundamentals.refresh(["HEGAM"])["unknown"], [])
        self.assertEqual(self.asked, ["HEGAM", "HEG"])
        self.assertEqual(fundamentals.get("HEGAM")["fields"]["pe"], 20)


class WhenFactsAreDue(Case):
    def test_they_do_not_all_expire_on_one_day(self):
        names = [f"S{i:03d}" for i in range(300)]
        fundamentals.refresh(names)
        due = []
        for day in range(1, 8):
            self.now = START + timedelta(days=day, minutes=1)
            due.append(sum(fundamentals._facts_due(n, r, 7) for n, r in company_db.load("yahoo").items()))
        self.assertEqual((due[3], due[6]), (0, 300))              # none in the first 4 days, all after 7
        self.assertTrue(50 < due[4] < 150 < due[5] < 260, due)

    def test_zero_days_means_now(self):
        fundamentals.refresh(["A", "B"])
        self.assertEqual(fundamentals.refresh(["A", "B"])["fresh"], 2)
        self.assertEqual(fundamentals.refresh(["A", "B"], max_age_days=0)["fetched"], 2)

    def test_new_results_are_read_again(self):
        fundamentals.refresh(["A", "B"])
        self.results = {"A": "2026-12-27"}                         # the board met that evening
        self.assertEqual(fundamentals.refresh(["A", "B"])["fresh"], 2)
        for fetched in (1, 1, 0):                                  # the two days after, then never again
            self.later(days=1)
            self.assertEqual(fundamentals.refresh(["A", "B"])["fetched"], fetched)

    def test_answer_that_lost_its_accounts_is_a_hiccup(self):
        fundamentals.refresh(["A"])
        self.later(days=8)
        self.facts = {"A": {"longName": "Plain Works Limited", "regularMarketPrice": 50.0}}
        out = fundamentals.refresh(["A"])
        self.assertEqual((out["fetched"], out["failed"]), (0, ["A"]))
        self.assertEqual(fundamentals.get("A")["fields"]["pe"], 20)
        self.facts = {"A": {}}
        self.assertEqual(fundamentals.refresh(["A"])["unknown"], [])
        self.later(days=40)                                        # but it can't outlive the truth for ever
        self.assertEqual(fundamentals.refresh(["A"])["unknown"], ["A"])

    def test_current_ratio_survives_results_without_a_balance_sheet(self):
        fundamentals.refresh(["A"])
        self.now = datetime(2027, 2, 10, 20, 0, tzinfo=paths.IST)
        self.facts = {"A": answer(currentRatio=None, mostRecentQuarter=seconds("2026-12-31"))}
        for _ in range(2):
            fundamentals.refresh(["A"], max_age_days=0)
            got = fundamentals.get("A")
            self.assertEqual((got["fields"]["current_ratio"], got["figures_to"]), (1.8, "2026-12-31"))
        self.now = datetime(2027, 9, 10, 20, 0, tzinfo=paths.IST)
        fundamentals.refresh(["A"], max_age_days=0)
        self.assertNotIn("currentRatio", company_db.one("yahoo", "A")["body"])


class Yearly(Case):
    def test_rows_and_cash_flow(self):
        fundamentals.refresh(["A"])
        self.assertEqual(fundamentals.get("A")["missing"], ["free_cash_flow"])
        self.assertEqual(fundamentals.years("A"), [])
        fundamentals.refresh_years(["A"])
        self.assertEqual(fundamentals.years("a.ns"), [{"year": 2026, "revenue": 1800, "profit": 230, "op_cash": 300,
                                                       "fcf": 200, "debt": None, "equity": None}])
        self.assertEqual((fundamentals.get("A")["fields"]["free_cash_flow"], fundamentals.get("A")["missing"]), (200, []))

    def test_asked_rarely_until_the_next_year_should_be_out(self):
        fundamentals.refresh_years(["A"])
        self.later(days=30)
        self.assertEqual(fundamentals.refresh_years(["A"])["fresh"], 1)
        self.now = datetime(2027, 6, 20, 20, 0, tzinfo=paths.IST)
        self.assertEqual(fundamentals.refresh_years(["A"])["fetched"], 1)
        self.later(days=8)                                         # the 2027 accounts are still not there
        self.assertEqual(fundamentals.refresh_years(["A"])["fetched"], 1)
        self.accounts = {"A": accounts("2027-03-31")}
        self.later(days=8)
        fundamentals.refresh_years(["A"])
        self.later(days=8)
        self.assertEqual(fundamentals.refresh_years(["A"])["fresh"], 1)

    def test_a_block_or_an_empty_answer_does_not_erase_them(self):
        fundamentals.refresh_years(["A"])
        self.later(days=61)
        for bad in (net.Blocked("no", 429), {}):
            self.accounts = {"A": bad}
            self.assertEqual(fundamentals.refresh_years(["A"])["failed"], ["A"])
            self.assertEqual(len(fundamentals.years("A")), 1)


class Gaps(Case):
    page = {"figures_to": "2026-09-30", "profit": 250.0, "eps": 2.5, "sales": 2000.0, "ebitda": 450.0, "op_cash": 300.0,
            "fcf": 200.0, "debt": 500.0, "equity": 1250.0, "revenue_growth": 0.1, "earnings_growth": 0.2,
            "gross_bad_loans_pct": None, "net_bad_loans_pct": None,
            "years": [{"year": 2026, "on": "2026-03-31", "revenue": 1800.0, "profit": 230.0, "op_cash": 300.0, "fcf": 200.0,
                       "debt": 480.0, "equity": 1200.0}]}

    def test_only_companies_with_gaps_are_asked_about(self):
        self.facts = {"GAPS": answer(ebitda=None, revenueGrowth=None)}
        self.accounts = {"GAPS": {}}
        for kind in (fundamentals.refresh, fundamentals.refresh_years):
            kind(["FULL", "GAPS"])
        self.asked.clear()
        self.pages = {"GAPS": self.page}
        out = fundamentals.fill_gaps(["FULL", "GAPS"])
        self.assertEqual((sorted(self.asked), out["fetched"], out["fresh"]), (["GAPS", "gains of FULL", "gains of GAPS"], 1, 1))
        got = fundamentals.get("GAPS")
        self.assertEqual((got["fields"]["ebitda"], got["fields"]["free_cash_flow"], got["missing"]), (450, 200, []))
        self.assertEqual([y["year"] for y in fundamentals.years("GAPS")], [2026])
        self.asked.clear()
        self.facts = {"GAPS": answer(currentRatio=None)}
        fundamentals.fill_gaps(["FULL", "GAPS"])
        self.assertEqual(self.asked, [])

    def test_a_refusal_is_not_saved(self):
        self.facts = {"A": answer(ebitda=None), "B": answer(ebitda=None)}
        fundamentals.refresh(["A", "B"])
        self.pages = {"A": net.Blocked("Screener is busy", 429)}
        out = fundamentals.fill_gaps(["A", "B"])
        self.assertEqual((out["failed"], out["blocked"], out["unknown"]), (["A", "B"], True, []))
        self.assertEqual(company_db.load("screener"), {})


class OneTimeGains(Case):
    """JSW Steel, 2026: 53% of the yearly profit was one gain, so its P/E of 11 looked cheap."""

    def test_they_are_taken_out_of_the_profit(self):
        fundamentals.refresh(["JSW", "PLAIN"])
        self.assertIsNone(fundamentals.get("JSW")["fields"]["one_time_gain"], "not asked yet is not the same as none")
        self.gains = {"gains of JSW": {"2025-06-30": 999.0, "2026-09-30": 150.0}}
        seen = []
        fundamentals.fill_gaps(["JSW", "PLAIN"], progress=lambda done, total, text: seen.append((done, total)))
        jsw, plain = (fundamentals.get(s)["fields"] for s in ("JSW", "PLAIN"))
        self.assertEqual((jsw["one_time_gain"], jsw["pe"], plain["one_time_gain"], plain["pe"]), (150, 50, 0, 20))
        self.assertEqual((seen[-1], sorted(d for d, _ in seen)), ((4, 4), [d for d, _ in seen]), "one bar that never goes back")

    def test_asked_once_for_each_quarter(self):
        fundamentals.refresh(["A", "LATE"])
        self.gains = {"gains of LATE": {"2026-06-30": 5.0}}         # Yahoo needs some days after the results
        fundamentals.fill_gaps(["A", "LATE"])
        self.assertIsNone(fundamentals.get("LATE")["fields"]["one_time_gain"])
        for days, asked in ((1, []), (3, ["gains of LATE"]), (90, ["gains of LATE"])):
            self.later(days=days)
            self.asked.clear()
            fundamentals.fill_gaps(["A", "LATE"])
            self.assertEqual([a for a in self.asked if a.startswith("gains")], asked, days)

    def test_a_refusal_is_told_and_not_saved(self):
        fundamentals.refresh(["A"])
        self.gains = {"gains of A": net.Blocked("Yahoo is limiting us", 429)}
        self.assertTrue(fundamentals.fill_gaps(["A"])["blocked"])
        self.assertEqual(company_db.load("gains"), {})

    def test_reading_yahoos_answer(self):
        def series(kind, **days):
            return {"meta": {"type": [kind]}, kind: [None, *({"asOfDate": d.replace("_", "-"), "reportedValue": {"raw": v}} for d, v in days.items())]}

        gains, tax = "trailingTotalUnusualItems", "trailingTaxEffectOfUnusualItems"
        for results, found in (
                ([series(gains, **{"2026_09_30": 176.0, "2026_06_30": -40.0}), series(tax, **{"2026_09_30": 25.0, "2026_06_30": -10.0})],
                 {"2026-09-30": 151.0, "2026-06-30": -30.0}),
                ([series(gains, **{"2026_09_30": 7.0}), {"meta": {"type": [tax]}}], {"2026-09-30": 7.0}),
                ([], {}), (None, {})):
            self.assertEqual(fundamentals._read_gains(mock.Mock(json=lambda: {"timeseries": {"result": results}})), found)
        with self.assertRaises(net.Unavailable):
            fundamentals._read_gains(mock.Mock(json=lambda: {"finance": {"error": "?"}}))


class Owners(Case):
    HEAD = ('<x:xbrl xmlns:x="http://www.xbrl.org/2003/instance" xmlns:d="http://xbrl.org/2006/xbrldi" xmlns:s="http://shp">')

    def filing(self, pledged: str | None) -> bytes:
        def context(name, member=None):
            about = f'<x:scenario><d:explicitMember dimension="s:Axis">s:{member}</d:explicitMember></x:scenario>' if member else ""
            return f'<x:context id="{name}"><x:period><x:instant>2026-09-30</x:instant></x:period>{about}</x:context>'

        part = "EncumberedSharesHeldAsPercentageOfTotalNumberOfShares"
        return (self.HEAD + context("M") + context("P", "ShareholdingOfPromoterAndPromoterGroupMember") + context("A", "ShareholdingPatternMember")
                + f'<s:WhetherAnySharesHeldByPromotersAreEncumberedUnderPledged contextRef="M">{str(pledged is not None).lower()}'
                  '</s:WhetherAnySharesHeldByPromotersAreEncumberedUnderPledged>'
                + '<s:NumberOfShares contextRef="A">714842000</s:NumberOfShares>'
                + (f'<s:{part} contextRef="P">{pledged}</s:{part}><s:{part} contextRef="A">0.2775</s:{part}>' if pledged else "")
                + "</x:xbrl>").encode()

    def setUp(self):
        super().setUp()
        self.rows = [self.row("30-SEP-2026", "46.53", 9), self.row("07-JUL-2026", "46.53", 8), self.row("30-JUN-2026", "50.56", 7)]
        self.nse = self.filing("0.5963")
        self.replace(mock.patch.object(net, "nse_json", self.listing))
        self.replace(mock.patch.object(fundamentals, "_refresh_share_counts", lambda stop: None))

    def listing(self, url, **_):
        self.asked.append("list")
        if isinstance(self.rows, Exception):
            raise self.rows
        return self.rows

    @staticmethod
    def row(day, owned, version):
        return {"date": day, "pr_and_prgrp": owned, "recordId": str(version), "xbrl": f"https://nsearchives.nseindia.in/SHP_{version}.xml"}

    def test_part_of_the_promoters_own_shares(self):
        self.assertIsNone(fundamentals.pledge("GMRP&UI"))
        fundamentals.refresh_pledges(["GMRP&UI"])
        self.assertEqual(fundamentals.pledge("GMRP&UI"), {
            "pledged_pct": 59.63, "promoter_pct": 46.53, "promoter_change": -4.03,     # since 30 June, not 7 July
            "as_of": "2026-09-30", "checked_at": START.isoformat()})
        fundamentals.refresh_pledges(["GMRP&UI"])
        self.assertEqual(self.asked, ["list"])

    def test_nothing_pledged_is_a_real_zero(self):
        self.nse = self.filing(None)
        fundamentals.refresh_pledges(["TCS"])
        self.assertEqual(fundamentals.pledge("TCS")["pledged_pct"], 0)

    def test_an_old_filing_says_nothing_about_today(self):
        self.nse = self.filing(None)
        self.rows = [self.row("30-JUN-2021", "39.85", 3)]
        fundamentals.refresh_pledges(["SICAGEN"])
        self.assertIsNone(fundamentals.pledge("SICAGEN"))

    def test_same_filing_is_not_downloaded_again(self):
        fundamentals.refresh_pledges(["A"])
        self.nse = net.Blocked("must not be asked", 403)
        self.later(days=11)
        self.assertEqual(fundamentals.refresh_pledges(["A"])["fetched"], 1)
        self.assertEqual(fundamentals.pledge("A")["pledged_pct"], 59.63)

    def test_refused_or_unknown_is_not_checked(self):
        self.rows = net.Blocked("no", 403)
        self.assertEqual(fundamentals.refresh_pledges(["A"])["failed"], ["A"])
        self.assertEqual(company_db.load("owners"), {})
        self.rows = []
        self.assertEqual(fundamentals.refresh_pledges(["A"])["unknown"], ["A"])
        self.assertIsNone(fundamentals.pledge("A"))

    def test_the_filings_share_count_is_used(self):
        self.facts = {"A": answer(sharesOutstanding=700_000_000.0)}
        fundamentals.refresh(["A"])
        company_db.save("nse", {"A": {"shares": 300_000_000.0, "close": 50.0, "on": "2026-12-24"}})
        fundamentals.refresh_pledges(["A"])
        self.assertEqual(fundamentals.get("A")["fields"]["shares"], 700_000_000)


class ShareCounts(Case):
    @staticmethod
    def zipped(day="24 DEC 2026", rows=1200):
        lines = ["Trade Date,Symbol,Series,Security Name,Category,Last Trade Date,Face Value(Rs.),Issue Size,"
                 "Close Price/Paid up value(Rs.),Market Cap(Rs.)              "]
        lines += [f"{day},S{i},EQ,NAME ,Listed    ,{day},  10.00,        1000,     25.00, 25000.00 " for i in range(rows)]
        lines += [f"{day},LICI,EQ,LIC ,Listed ,{day}, 10.00, 12649995402, 401.50, 5078973153903.00", f"{day},GOLDBOND,GB,X,Listed,{day},1,5,6,7"]
        box = io.BytesIO()
        with zipfile.ZipFile(box, "w") as z:
            z.writestr("mcap24122026.csv", "\n".join(lines))
        return box.getvalue()

    def test_official_count_and_price_are_used(self):
        self.nse = self.zipped()
        self.facts = {"LICI": answer(sharesOutstanding=6324997701.0, regularMarketPrice=402.0)}
        fundamentals.refresh(["LICI"])
        f = fundamentals.get("LICI")["fields"]
        self.assertEqual((f["shares"], f["price"], f["market_cap"]), (12649995402, 401.5, 12649995402 * 401.5))
        self.assertNotIn("GOLDBOND", company_db.load("nse"))

    def test_asked_once_a_day_and_never_for_a_weekend(self):
        urls = []
        self.replace(mock.patch.object(net, "get", lambda url, **_: urls.append(url[-10:-4]) or self.nse_file(url)))
        self.nse = b""                                             # nothing published yet
        fundamentals.refresh(["A"])                                # a Sunday evening
        self.assertEqual(urls, ["251226", "241226", "231226", "221226", "211226"])
        urls.clear()
        self.nse = self.zipped()
        fundamentals.refresh(["A"])
        fundamentals.refresh(["A"])
        self.assertEqual(urls, ["251226"])
        self.now = datetime(2026, 12, 28, 21, 0, tzinfo=paths.IST)
        self.nse = b""                                             # Monday's file is late
        fundamentals.refresh(["A"])
        self.assertEqual(urls, ["251226", "281226", "251226"])
        self.assertEqual(company_db.one("nse", "S1")["body"]["shares"], 1000)

    def test_a_broken_file_changes_nothing(self):
        for bad in (b"<html>maintenance</html>", self.zipped(rows=5), net.Blocked("no", 403)):
            self.nse = bad
            fundamentals.refresh(["A"], max_age_days=0)
            self.assertEqual(company_db.load("nse"), {})
            self.assertEqual(fundamentals.get("A")["fields"]["shares"], 100)


class Rates(Case):
    def test_only_asked_for_when_a_company_needs_it(self):
        sent = []

        def chart(url, params, **_):
            sent.append(url)
            closes = {"timestamp": [seconds("2026-08-31") + 82800, seconds("2026-09-30") + 82800],
                      "indicators": {"quote": [{"close": [94.7, None]}]}, "meta": {"regularMarketPrice": 92.93}}
            return mock.Mock(json=lambda: {"chart": {"result": [closes]}})

        self.replace(mock.patch.object(yahoo, "_get", chart))
        fundamentals.refresh(["A"])
        self.assertEqual(sent, [])
        self.facts = {"INFY": answer(financialCurrency="USD")}
        fundamentals.refresh(["INFY"])
        fundamentals.refresh(["INFY"], max_age_days=0)
        self.assertEqual(len(sent), 1)
        self.assertIn("USDINR=X", sent[0])
        self.assertEqual(company_db.one("rate", "USD")["body"], {"2026-09": 94.7, "now": 92.93})   # not August
        self.assertAlmostEqual(fundamentals.get("INFY")["fields"]["total_revenue"], 2000 * 92.93)


class Database(Case):
    def test_a_damaged_file_does_not_stop_stockbot(self):
        fundamentals.refresh(["A"])
        path = paths.market("company.db")
        company_db._db().close()
        company_db._local.held = None
        with open(path, "wb") as f:
            f.write(b"this is not a database " * 400)
        self.assertEqual(fundamentals.get_many(["A"]), {})
        self.assertEqual(fundamentals.refresh(["A"])["fetched"], 1)
        self.assertTrue(os.path.exists(path + ".damaged"))

    def test_many_threads(self):
        def work(n):
            for i in range(20):
                company_db.save("yahoo", {f"T{n}_{i}": {"n": i}})

        threads = [threading.Thread(target=work, args=(n,)) for n in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(company_db.load("yahoo")), 160)

    def test_missing_numbers_are_saved_as_nothing(self):
        company_db.save("yahoo", {"A": {"x": float("nan"), "y": float("inf"), "z": 1.5}})
        self.assertEqual(company_db.one("yahoo", "a.ns")["body"], {"x": None, "y": None, "z": 1.5})


if __name__ == "__main__":
    unittest.main()
