"""Holidays, the newest price file, coming dates, and results days."""

import shutil
import tempfile
import unittest
from datetime import date, datetime
from unittest import mock

from core import net, nse_calendar, paths


def notice(symbol, day, about, at, purpose="Financial Results"):
    """What a company told NSE in its own words."""
    return {"bm_symbol": symbol, "bm_date": day, "bm_purpose": purpose, "bm_desc": about, "bm_timestamp": at}


def machine_copy(symbol, day, about, at):
    """NSE lists the same meeting a second time, and here the purpose says nothing."""
    return notice(symbol, day, f"{symbol} LIMITED has informed the Exchange about Board Meeting to be held on "
                               f"{day} {about}", at, "Board Meeting Intimation")


def event(symbol, day, subject, series="EQ"):
    return {"symbol": symbol, "exDate": day, "subject": subject, "series": series}


RESULTS = "To consider and approve the financial results for the period ended September 30, 2026"
COPY_OF_RESULTS = "to inter-alia consider and approve the Unaudited Financial results of the Company"


class CalendarTest(unittest.TestCase):
    def setUp(self):
        self.addCleanup(paths.set_data_root, paths.data())
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder)
        paths.set_data_root(folder)
        stocks = {s: {"symbol": s, "active": s != "GONE", "series": "EQ", "name": s} for s in
                  ("TITAGARH", "GRSE", "KOTAKBANK", "HEGAM", "BOSCHLTD", "TCS", "IOC", "GONE")}
        paths.write_json(paths.data("universe.json"), {"stocks": stocks, "renames": [["HEG", "HEGAM", "2026-09-22"]]})
        self.nse = {"holiday-master": {}, "corporate-board-meetings": [notice("TCS", "08-Jan-2027", RESULTS, "20-Dec-2026 10:00:00")],
                    "corporates-corporateActions": []}
        self.asked = []
        self.now = datetime(2026, 12, 27, 20, 0, tzinfo=paths.IST)
        for target, fake in (("core.net.nse_json", self.answer), ("core.paths.now_ist", lambda: self.now)):
            patch = mock.patch(target, fake)
            patch.start()
            self.addCleanup(patch.stop)

    def answer(self, url, params=None, **_):
        what = url.rsplit("/", 1)[1]
        self.asked.append((what, params))
        value = self.nse[what]
        if isinstance(value, Exception):
            raise value
        if what == "holiday-master":
            return {"CM": value.get(params["year"], [{"tradingDate": f"25-Dec-{params['year']}", "description": "Christmas"}])}
        return value

    def load(self, when="2026-12-27T20:00", meetings=None, actions=None, force=True):
        self.now = datetime.fromisoformat(when).replace(tzinfo=paths.IST)
        if meetings is not None:
            self.nse["corporate-board-meetings"] = meetings
        if actions is not None:
            self.nse["corporates-corporateActions"] = actions
        return nse_calendar.refresh(force)


def at(text):
    return datetime.fromisoformat(text)


class TradingDays(CalendarTest):
    def test_holidays_are_known_before_anything_was_downloaded(self):
        closed = ["2026-12-25", "2026-01-26", "2026-11-24", "2027-03-22", "2025-11-05", "2026-12-26", "2026-12-27"]
        opened = ["2026-12-24", "2026-12-28", "2027-01-01", "2025-12-26"]
        self.assertEqual([d for d in closed if nse_calendar.is_trading_day(date.fromisoformat(d))], [])
        self.assertEqual([d for d in opened if not nse_calendar.is_trading_day(date.fromisoformat(d))], [])

    def test_the_sessions_nse_held_on_odd_days(self):
        # Budget on a Sunday, Diwali on a Sunday and Diwali on a Tuesday: NSE has a price file for each.
        for day in ("2026-02-01", "2026-11-08", "2025-10-21"):
            self.assertTrue(nse_calendar.is_trading_day(date.fromisoformat(day)), day)
        self.assertTrue(nse_calendar.is_trading_day(datetime(2026, 11, 8, 18, 0)))

    def test_the_newest_price_file_comes_out_in_the_evening(self):
        for now, newest in (("2026-12-24T18:59", "2026-12-23"), ("2026-12-24T19:00", "2026-12-24"),
                            ("2026-12-25T21:00", "2026-12-24"), ("2026-12-27T12:00", "2026-12-24"),
                            ("2026-12-28T10:00", "2026-12-24"), ("2026-12-28T19:30", "2026-12-28"),
                            ("2026-12-28T04:00+00:00", "2026-12-24"), ("2026-12-28T14:00+00:00", "2026-12-28")):
            self.assertEqual(nse_calendar.last_session(at(now)).isoformat(), newest, now)

    def test_the_market_is_not_open_on_christmas(self):
        for now, is_open, words in (
                ("2026-12-24T09:14", False, "opens today at 9:15 am"),
                ("2026-12-24T09:15", True, "open until 3:30 pm"),
                ("2026-12-24T15:30", False, "closed for today. It opens again on Monday, 28 December at 9:15 am"),
                ("2026-12-25T11:00", False, "closed today: Christmas. It opens again on Monday, 28 December"),
                ("2026-12-27T11:00", False, "weekend. It opens again tomorrow"),
                ("2026-11-06T16:00", False, "It opens again on Monday, 9 November"),       # not on Diwali Sunday
                ("2026-11-08T18:30", False, "one short special session")):
            status = nse_calendar.market_status(at(now))
            self.assertEqual(status["open"], is_open, now)
            self.assertIn(words, status["label"])

    def test_nses_newest_list_replaces_the_built_in_one(self):
        self.nse["holiday-master"] = {
            2026: [{"tradingDate": "25-Dec-2026", "description": "Christmas"},
                   {"tradingDate": "30-Dec-2026", "description": "Election day*"}],
            2027: [{"tradingDate": "26-Jan-2027", "description": "Republic Day"}]}
        self.load()
        self.assertFalse(nse_calendar.is_trading_day(date(2026, 12, 30)))
        self.assertIn("Election day.", nse_calendar.market_status(at("2026-12-30T10:00"))["label"])
        self.assertTrue(nse_calendar.is_trading_day(date(2027, 3, 22)))        # no longer a holiday
        self.assertFalse(nse_calendar.is_trading_day(date(2025, 12, 25)))      # other years keep the built-in list


class ComingUp(CalendarTest):
    def test_results_are_recognised_and_listed_once(self):
        self.load(meetings=[
            notice("KOTAKBANK", "23-Jan-2027", RESULTS, "24-Dec-2026 17:30:25"),
            machine_copy("KOTAKBANK", "23-Jan-2027", COPY_OF_RESULTS, "24-Dec-2026 17:45:37"),
            machine_copy("GRSE", "20-Jan-2027", COPY_OF_RESULTS, "24-Dec-2026 17:45:37"),
            notice("IOC", "28-Dec-2026", "consideration of Interim Dividend", "20-Dec-2026 10:00:00", "Dividend"),
            notice("TCS", "28-Dec-2026", "To consider other business matters", "20-Dec-2026 10:00:00", "Other business matters")])
        self.assertEqual([(e["date"], e["symbol"], e["kind"], e["text"]) for e in nse_calendar.upcoming()], [
            ("2026-12-28", "IOC", "dividend", "The board will discuss paying a dividend."),
            ("2027-01-20", "GRSE", "results", "Quarterly results are due."),
            ("2027-01-23", "KOTAKBANK", "results", "Quarterly results are due.")])

    def test_one_meeting_about_many_things_is_one_line(self):
        self.load(meetings=[notice("BOSCHLTD", "06-Jan-2027", RESULTS, "24-Dec-2026 17:30:25", "Financial Results/Dividend"),
                            machine_copy("BOSCHLTD", "06-Jan-2027", "to consider and approve Stock split/Bonus.", "24-Dec-2026 18:00:00")])
        [line] = nse_calendar.upcoming()
        self.assertEqual((line["kind"], line["text"]), (
            "results", "Quarterly results are due, and the board will discuss giving free bonus shares, "
                       "splitting each share into smaller ones and paying a dividend."))

    def test_a_meeting_that_moved_keeps_only_its_new_date(self):
        # GRSE, November 2026: NSE's list has both dates, and only the notice says it moved.
        self.load("2026-11-02T12:00", meetings=[
            notice("GRSE", "04-Nov-2026", RESULTS, "23-Oct-2026 18:49:31"),
            machine_copy("GRSE", "04-Nov-2026", COPY_OF_RESULTS, "23-Oct-2026 18:56:17"),
            notice("GRSE", "11-Nov-2026", "Unaudited Financial Results ... has been rescheduled", "02-Nov-2026 10:49:46"),
            machine_copy("GRSE", "11-Nov-2026", COPY_OF_RESULTS, "02-Nov-2026 10:53:53")])
        self.assertEqual([e["date"] for e in nse_calendar.upcoming(["GRSE"])], ["2026-11-11"])
        self.now = at("2026-11-08T12:00").replace(tzinfo=paths.IST)
        self.assertIsNone(nse_calendar.last_results_date("GRSE"))              # 4 November never happened

    def test_a_meeting_moved_to_an_earlier_day(self):
        self.load("2026-11-12T18:00", meetings=[
            notice("GRSE", "12-Nov-2026", RESULTS, "05-Nov-2026 13:00:31"),
            notice("GRSE", "14-Nov-2026", RESULTS, "12-Nov-2026 12:54:33"),
            notice("GRSE", "13-Nov-2026", RESULTS, "12-Nov-2026 17:49:36")])
        self.assertEqual([e["date"] for e in nse_calendar.upcoming()], ["2026-11-13"])

    def test_a_cancelled_meeting_stays_cancelled(self):
        # TITAGARH, October 2026: machine-made copies kept arriving after it was called off.
        rows = [notice("TITAGARH", "29-Oct-2026", RESULTS, "23-Oct-2026 12:00:42"),
                notice("TITAGARH", "29-Oct-2026", f"{RESULTS} has been cancelled/postponed", "26-Oct-2026 16:39:54",
                       "Board meeting Rescheduled"),
                machine_copy("TITAGARH", "29-Oct-2026", COPY_OF_RESULTS, "26-Oct-2026 16:50:46")]
        self.load("2026-10-27T12:00", meetings=rows)
        self.assertEqual(nse_calendar.upcoming(["TITAGARH"]), [])
        self.load("2026-10-28T12:00", meetings=[*rows, notice("TITAGARH", "29-Oct-2026", RESULTS, "27-Oct-2026 20:00:00")])
        self.assertEqual([e["date"] for e in nse_calendar.upcoming(["TITAGARH"])], ["2026-10-29"])

    def test_dividends_splits_and_bonuses_in_plain_words(self):
        same_worth = "The price changes to match, so what you own is worth the same."
        for subject, kind, start in (
                ("Interim Dividend - Rs 8.50 Per Share", "dividend", "Dividend of ₹8.50 a share. You get it if you own"),
                ("Interim Dividend Rs 11 Per Share/ Special Dividend Rs 46 Per Share", "dividend", "Dividend of ₹57 a share."),
                ("Dividend - Rs 10 Per Share/Special Dividend - 5 Per Share", "dividend", "Dividend of ₹15 a share."),
                ("Dividend - Re 0.375 Per Sh", "dividend", "Dividend of ₹0.375 a share."),
                ("Face Value Split (Sub-Division) - From Rs 5/- Per Share To Re 1/- Per Share", "split",
                 f"Share split: each share becomes 5. {same_worth}"),
                ("Consolidation Of Shares - From Re 1/- Per Share To Rs 10/- Per Share", "split",
                 f"Shares are merged: every 10 become 1. {same_worth}"),
                ("Bonus 3:1", "bonus", f"Bonus shares: 3 free for every 1 you own. {same_worth}"),
                ("Scheme Of Arrangement - Bonus Ncrps 4:1", "other", "Company event: Scheme Of Arrangement"),
                ("Rights 51:290 @ Premium Rs 73/-", "rights", "Rights issue: owners can buy 51 new shares for every 290 they own"),
                ("Buy Back", "other", "Buyback:"), ("Demerger", "other", "Part of the business becomes a separate company")):
            self.load(actions=[event("IOC", "30-Dec-2026", subject)])
            [line] = nse_calendar.upcoming(["IOC"])
            self.assertEqual((line["kind"], line["date"]), (kind, "2026-12-30"), subject)
            self.assertTrue(line["text"].startswith(start), line["text"])

    def test_a_bonus_and_a_split_on_one_day_are_two_lines(self):
        self.load(actions=[event("BOSCHLTD", "30-Dec-2026", "Bonus 3:1"), event("BOSCHLTD", "30-Dec-2026", "Bonus 3:1"),
                           event("BOSCHLTD", "30-Dec-2026", "Face Value Split - From Rs 10/- Per Share To Rs 2/- Per Share")])
        self.assertEqual([e["kind"] for e in nse_calendar.upcoming(["BOSCHLTD"])], ["bonus", "split"])

    def test_only_stocks_on_the_list_in_time_and_soonest_first(self):
        self.load(meetings=[notice("KOTAKBANK", "23-Jan-2027", RESULTS, "24-Dec-2026 17:30:25"),
                            notice("SMALLSME", "28-Dec-2026", RESULTS, "24-Dec-2026 17:30:25"),
                            notice("GONE", "28-Dec-2026", RESULTS, "24-Dec-2026 17:30:25"),
                            notice("GRSE", "20-Feb-2027", RESULTS, "24-Dec-2026 17:30:25")],
                  actions=[event("IOC", "27-Dec-2026", "Dividend - Rs 3 Per Share"),
                           event("HEG", "29-Dec-2026", "Dividend - Rs 2 Per Share"),
                           event("883GS2041", "28-Dec-2026", "Interest Payment", "GS")])
        self.assertEqual([(e["symbol"], e["date"]) for e in nse_calendar.upcoming()],
                         [("IOC", "2026-12-27"), ("HEGAM", "2026-12-29"), ("KOTAKBANK", "2027-01-23")])
        self.assertEqual([e["symbol"] for e in nse_calendar.upcoming(["heg.ns", "KOTAKBANK"], days=10)], ["HEGAM"])
        self.assertEqual(nse_calendar.upcoming([]), [])
        self.now = at("2026-12-30T12:00").replace(tzinfo=paths.IST)           # days pass without a refresh
        self.assertEqual([e["symbol"] for e in nse_calendar.upcoming()], ["KOTAKBANK"])


    def test_bonds_stay_out_even_before_the_stock_list_is_loaded(self):
        paths.write_json(paths.data("universe.json"), {})
        self.load(actions=[event("883GS2041", "28-Dec-2026", "Interest Payment", "GS"),
                           event("IOC", "30-Dec-2026", "Dividend - Rs 3 Per Share")])
        self.assertEqual([e["symbol"] for e in nse_calendar.upcoming()], ["IOC", "TCS"])


class LastResults(CalendarTest):
    def test_only_days_before_today_count(self):
        self.load("2026-11-12T12:00", meetings=[notice("KOTAKBANK", "12-Nov-2026", RESULTS, "01-Nov-2026 10:00:00"),
                                                notice("HEG", "03-Nov-2026", RESULTS, "20-Oct-2026 10:00:00")])
        self.assertIsNone(nse_calendar.last_results_date("KOTAKBANK"))          # the numbers come out tonight
        self.assertEqual(nse_calendar.last_results_date("HEGAM"), "2026-11-03")  # announced under its old symbol
        self.assertIsNone(nse_calendar.last_results_date("NOSUCH"))
        self.now = at("2026-11-13T09:00").replace(tzinfo=paths.IST)
        self.assertEqual(nse_calendar.last_results_date("KOTAKBANK"), "2026-11-12")

    def test_older_results_days_stay_known(self):
        self.load("2026-11-20T12:00", meetings=[notice("KOTAKBANK", "24-Oct-2026", RESULTS, "01-Oct-2026 10:00:00")])
        self.assertEqual(self.asked[-2][1]["from_date"], "23-07-2026")          # the first look goes far back
        self.load("2026-12-27T12:00", meetings=[notice("KOTAKBANK", "23-Jan-2027", RESULTS, "24-Dec-2026 17:30:25")])
        self.assertEqual(self.asked[-2][1]["from_date"], "13-11-2026")          # later ones only a little
        self.assertEqual(nse_calendar.last_results_date("KOTAKBANK"), "2026-10-24")
        self.now = at("2027-01-24T09:00").replace(tzinfo=paths.IST)
        self.assertEqual(nse_calendar.last_results_date("KOTAKBANK"), "2027-01-23")


class WhenNseIsAway(CalendarTest):
    def test_a_part_that_fails_keeps_what_it_had(self):
        self.load("2026-12-20T12:00", actions=[event("IOC", "30-Dec-2026", "Dividend - Rs 3 Per Share")])
        self.nse["corporates-corporateActions"] = self.nse["holiday-master"] = net.Blocked("no", 403)
        got = self.load(meetings=[notice("KOTAKBANK", "23-Jan-2027", RESULTS, "24-Dec-2026 17:30:25")])
        self.assertEqual((got["stale"], got["note"]), (
            True, "Could not load the holidays and the coming dividends and splits from NSE this time."))
        self.assertEqual([e["symbol"] for e in nse_calendar.upcoming()], ["IOC", "KOTAKBANK"])

    def test_strange_answers_are_not_saved(self):
        self.load("2026-12-20T12:00")
        for strange in ({"error": "x"}, [], "<html>", None):
            self.nse["corporate-board-meetings"] = strange
            self.assertTrue(self.load()["stale"])
            self.assertEqual([e["symbol"] for e in nse_calendar.upcoming()], ["TCS"])

    def test_nothing_at_all_still_gives_the_right_trading_days(self):
        self.nse = {name: net.Unavailable("down") for name in self.nse}
        got = self.load(force=False)
        self.assertEqual((got["checked_at"], got["stale"]), (None, True))
        self.assertFalse(nse_calendar.is_trading_day(date(2026, 12, 25)))
        self.assertEqual((nse_calendar.upcoming(), nse_calendar.last_results_date("TCS")), ([], None))

    def test_nse_is_asked_every_12_hours(self):
        self.load("2026-12-20T08:00", force=False)
        first = len(self.asked)
        self.load("2026-12-20T19:59", force=False)
        self.assertEqual(len(self.asked), first)
        self.load("2026-12-20T20:01", force=False)
        self.assertEqual(len(self.asked), 2 * first)
        self.nse = {name: net.Unavailable("down") for name in self.nse}
        for minute in ("02", "03"):
            self.load(f"2026-12-21T09:{minute}", force=False)
        self.assertEqual(len(self.asked), 2 * first + 1)      # without internet one try is enough, and not every minute


if __name__ == "__main__":
    unittest.main()
