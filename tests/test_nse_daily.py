"""
NSE's daily files, tested against a pretend NSE that behaves like the real one:
a day without trading gets the previous session's prices, answered as if nothing
were wrong, and tomorrow's file does not exist yet.
"""

import re
import sys
import tempfile
import threading
import types
import unittest
from datetime import date, datetime, time
from unittest import mock

import core
from core import net, nse_daily, paths

HEADER = ("SYMBOL, SERIES, DATE1, PREV_CLOSE, OPEN_PRICE, HIGH_PRICE, LOW_PRICE, LAST_PRICE, "
          "CLOSE_PRICE, AVG_PRICE, TTL_TRD_QNTY, TURNOVER_LACS, NO_OF_TRADES, DELIV_QTY, DELIV_PER")


class Answer:
    def __init__(self, status, text="", body=None):
        self.status_code, self.text, self._body = status, text, body

    def json(self):
        return self._body


class PretendNSE:
    """``closes`` maps each session to {symbol: closing price}."""

    def __init__(self, closes: dict[date, dict[str, float]]):
        self.closes = closes
        self.published_until = max(closes)
        self.fails: dict[date, Exception] = {}
        self.actions: list[dict] = []
        self.asked: list[date] = []
        self.action_calls: list[tuple[str, str]] = []

    def price_text(self, day: date) -> str:
        days = sorted(self.closes)
        before = days[days.index(day) - 1] if day != days[0] else None
        lines = [HEADER]
        for symbol, close in self.closes[day].items():
            last = self.closes[before].get(symbol, close) if before else close
            lines.append(f"{symbol}, EQ, {day:%d-%b-%Y}, {last:.2f}, {close:.2f}, {close:.2f}, {close:.2f}, "
                         f"{close:.2f}, {close:.2f}, {close:.2f}, 1000, 12.50, 10, 400, 40.00")
        return "\n".join(lines) + "\n"

    def get(self, url, **_):
        if "mfapi" in url:
            return Answer(200, body={"meta": {"scheme_code": nse_daily.FUND_CODE},
                                     "data": [{"date": f"{max(self.closes):%d-%m-%Y}", "nav": "178.08"}]})
        kind, text = re.search(r"(bhavdata|ind_close).*_(\d{8})\.csv", url).groups()
        day = datetime.strptime(text, "%d%m%Y").date()
        if kind == "ind_close":
            if day not in self.closes:
                return Answer(404)
            return Answer(200, "Index Name,Index Date,Closing Index Value\n"
                               f"Nifty 500,{day:%d-%m-%Y},23664.05\n")
        self.asked.append(day)
        if day in self.fails:
            raise self.fails[day]
        if day > self.published_until or day < min(self.closes):
            return Answer(404)
        return Answer(200, self.price_text(max(d for d in self.closes if d <= day)))

    def nse_json(self, url, params=None, **_):
        self.action_calls.append((params["from_date"], params["to_date"]))
        lo, hi = (datetime.strptime(params[k], "%d-%m-%Y") for k in ("from_date", "to_date"))
        return [a for a in self.actions if lo <= datetime.strptime(a["exDate"], "%d-%b-%Y") <= hi]


def action(symbol, ex_date, subject, face="10"):
    return {"symbol": symbol, "series": "EQ", "exDate": ex_date, "subject": subject, "faceVal": face}


class CatchUp(unittest.TestCase):
    """Today is Tuesday 10 November 2026. Sunday the 8th was a Diwali session, and
    Monday the 9th is a holiday that nobody told the calendar about."""

    TODAY = date(2026, 11, 10)

    def setUp(self):
        paths.set_data_root(tempfile.mkdtemp())
        sessions = [date(2026, 11, d) for d in (2, 3, 4, 5, 6, 8, 10)]
        self.nse = PretendNSE({d: {"AAA": 100.0 + i, "BBB": 50.0 + 3 * i, "CCC": 7.0 + i}
                               for i, d in enumerate(sessions)})
        calendar = types.ModuleType("core.nse_calendar")
        calendar.last_session = lambda now=None: self.TODAY
        calendar.is_trading_day = lambda d: d.weekday() < 5
        for target in (mock.patch.dict(sys.modules, {"core.nse_calendar": calendar}),
                       mock.patch.object(core, "nse_calendar", calendar, create=True),
                       mock.patch.object(net, "get", self.nse.get),
                       mock.patch.object(net, "nse_json", self.nse.nse_json),
                       mock.patch.object(nse_daily, "MIN_STOCKS", 1),
                       mock.patch.object(paths, "now_ist", lambda: datetime.combine(
                           self.TODAY, time(20, 0), paths.IST))):
            target.start()
            self.addCleanup(target.stop)

    def run_it(self, **kw):
        self.nse.asked.clear()
        return nse_daily.catch_up(8, **kw)

    def test_everything_arrives_newest_first(self):
        steps = []
        result = self.run_it(progress=lambda *a: steps.append(a))
        self.assertEqual(result, {"added": 7, "last": "2026-11-10", "missing": [], "ok": True, "note": None})
        self.assertEqual(self.nse.asked[0], self.TODAY)
        self.assertEqual(steps[0][2], "Prices for 10 Nov 2026")
        self.assertEqual(steps[-1][0], steps[-1][1])

    def test_a_holiday_is_not_saved_as_a_copy_of_the_day_before(self):
        self.run_it()
        self.assertNotIn(date(2026, 11, 9), nse_daily.saved_days())

    def test_a_sunday_session_is_found_because_prices_do_not_follow_on(self):
        self.run_it()
        self.assertIn(date(2026, 11, 8), nse_daily.saved_days())

    def test_a_normal_weekend_costs_no_download(self):
        self.nse.closes.pop(date(2026, 11, 8))
        self.run_it()
        self.assertFalse({date(2026, 11, 7), date(2026, 11, 8)} & set(self.nse.asked))

    def test_nothing_is_asked_for_twice(self):
        self.run_it()
        self.assertEqual(self.run_it()["added"], 0)
        self.assertEqual(self.nse.asked, [])

    def test_a_holiday_at_the_far_end_is_not_downloaded_every_day(self):
        self.nse.closes[date(2026, 10, 30)] = self.nse.closes.pop(date(2026, 11, 2))
        self.run_it()
        self.assertIn(date(2026, 11, 2), self.nse.asked)
        self.assertEqual(self.run_it()["missing"], [])
        self.assertEqual(self.nse.asked, [])

    def test_todays_file_that_is_not_out_yet_is_asked_for_again(self):
        core.nse_calendar.is_trading_day = lambda d: d.weekday() < 5 and d.day != 9
        today = self.nse.closes[self.TODAY]
        for not_out in ("no such file", "still yesterday's"):
            with self.subTest(not_out):
                paths.set_data_root(tempfile.mkdtemp())
                self.nse.closes.pop(self.TODAY, None)
                self.nse.published_until = date(2026, 11, 9) if not_out == "no such file" else self.TODAY
                early = self.run_it()
                self.assertEqual((early["missing"], early["ok"]), (["2026-11-10"], False))
                self.assertIn("not published today's prices yet", early["note"])
                self.nse.closes[self.TODAY] = today
                self.nse.published_until = self.TODAY
                late = self.run_it()
                self.assertEqual((late["last"], late["missing"], late["ok"]), ("2026-11-10", [], True))

    def test_a_file_that_is_a_day_late_is_not_taken_for_a_holiday(self):
        today = self.nse.closes.pop(self.TODAY)
        self.TODAY = date(2026, 11, 11)                     # after midnight, still the old copy for the 10th
        with mock.patch.object(core.nse_calendar, "last_session", lambda now=None: date(2026, 11, 10)):
            self.nse.published_until = self.TODAY
            self.assertEqual(self.run_it()["missing"], ["2026-11-09", "2026-11-10"])
            self.nse.closes[date(2026, 11, 10)] = today
            self.assertEqual(self.run_it()["missing"], [])
        self.assertIn(date(2026, 11, 10), nse_daily.saved_days())

    def test_stopping_keeps_what_came_in_and_the_next_run_goes_on(self):
        stop = threading.Event()
        first = self.run_it(progress=lambda done, *_: done == 2 and stop.set(), stop=stop)
        self.assertEqual((first["added"], first["ok"]), (3, False))
        self.assertEqual(nse_daily.saved_days(), [date(2026, 11, d) for d in (6, 8, 10)])
        self.assertEqual(self.run_it(stop=threading.Event())["missing"], [])
        self.assertEqual(len(nse_daily.saved_days()), 7)

    def test_no_internet_is_reported_and_costs_nothing(self):
        self.run_it()
        self.TODAY = date(2026, 11, 11)
        self.nse.fails[self.TODAY] = net.Unavailable("could not be reached")
        result = self.run_it()
        self.assertEqual((result["last"], result["ok"]), ("2026-11-10", False))
        self.assertIn("could not be reached. Prices are from 10 Nov 2026", result["note"])
        self.assertEqual(len(nse_daily.saved_days()), 7)

    def test_one_refused_day_does_not_lose_the_others(self):
        self.nse.fails[date(2026, 11, 5)] = net.Blocked("busy", 503)
        result = self.run_it()
        self.assertEqual((result["added"], result["missing"], result["ok"]), (6, ["2026-11-05"], False))
        self.nse.fails.clear()
        self.assertEqual(self.run_it()["added"], 1)

    def test_refusals_now_and_then_do_not_stop_the_rest(self):
        for d in (3, 5):
            self.nse.fails[date(2026, 11, d)] = net.Blocked("busy", 503)
        self.assertEqual(self.run_it()["missing"], ["2026-11-03", "2026-11-05"])

    def test_a_site_that_keeps_refusing_is_left_alone(self):
        for d in (4, 5, 6):
            self.nse.fails[date(2026, 11, d)] = net.Blocked("busy", 503)
        result = self.run_it()
        self.assertNotIn(date(2026, 11, 4), self.nse.asked)
        self.assertEqual(result["missing"], [f"2026-11-0{d}" for d in range(2, 7)])

    def test_a_failed_index_file_costs_no_prices_and_is_fetched_later(self):
        def get(url, **kw):
            if "ind_close" in url:
                raise net.Blocked("busy", 503)
            return self.nse.get(url, **kw)
        with mock.patch.object(net, "get", get):
            self.assertEqual(self.run_it()["added"], 7)
        self.assertIsNone(nse_daily.read_table(paths.market("index.parquet")))
        self.assertEqual(self.run_it()["added"], 0)
        self.assertEqual(len(nse_daily.read_table(paths.market("index.parquet"))), 7)

    def test_a_short_or_unreadable_file_is_not_saved(self):
        with mock.patch.object(nse_daily, "MIN_STOCKS", 4):
            self.assertEqual(self.run_it()["added"], 0)
        with mock.patch.object(self.nse, "price_text", lambda d: "<html>Resource not found</html>"):
            self.assertEqual(self.run_it()["added"], 0)
        self.assertEqual(nse_daily.saved_days(), [])

    def test_one_changed_byte_anywhere_in_a_saved_file_is_noticed(self):
        """Without the check, a damaged file gave wrong prices, or hid its month for good."""
        import pandas as pd
        n = 3000
        rows = pd.DataFrame({"date": [date(2026, 12, 1 + i % 20) for i in range(n)], "symbol": [f"S{i}" for i in range(n)], "series": "EQ",
                             **{f: [100.0 + i * 0.37 for i in range(n)] for f in nse_daily._FIELDS.values()}})
        path = paths.market("prices", "2026-12.parquet")
        nse_daily._merge(path, rows, nse_daily._PRICE_SCHEMA)
        good = open(path, "rb").read()
        self.assertEqual(len(nse_daily.saved_days()), 20)
        for part in range(1, 9):
            at = len(good) * part // 10
            with open(path, "wb") as f:
                f.write(good[:at] + bytes([good[at] ^ 255]) + good[at + 1:])
            self.assertEqual(nse_daily.saved_days(), [], f"byte {at} of {len(good)}")

    def test_a_damaged_saved_file_is_downloaded_again(self):
        self.run_it()
        with open(paths.market("prices", "2026-11.parquet"), "wb") as f:
            f.write(b"half a file")
        self.assertEqual(self.run_it()["added"], 7)

    def test_two_at_once(self):
        with paths.only_one("prices"):
            result = self.run_it()
        self.assertFalse(result["ok"])
        self.assertIn("already being updated", result["note"])

    # splits and bonuses
    def actions(self):
        return [(a["symbol"], a["ex_date"], a["factor"])
                for a in paths.read_json(paths.market("actions.json"))["actions"]]

    def test_a_split_that_moved_or_was_cancelled_does_not_linger(self):
        self.nse.actions = [action("AAA", "20-Nov-2026", "Bonus 1:1"), action("BBB", "23-Nov-2026", "Bonus 1:1"),
                            action("CCC", "12-Mar-2020", "Bonus 1:1")]
        self.run_it()
        self.nse.actions[:2] = [action("AAA", "27-Nov-2026", "Bonus 1:1")]
        self.TODAY = date(2026, 11, 11)                     # a new price day, so the list is read again
        self.nse.closes[self.TODAY] = {"AAA": 107.0, "BBB": 71.0, "CCC": 14.0}
        self.nse.published_until = self.TODAY
        self.run_it()
        self.assertEqual(self.actions(), [("CCC", "2020-03-12", 2.0), ("AAA", "2026-11-27", 2.0)])

    def test_old_dividends_are_not_kept_but_old_bonuses_are(self):
        self.nse.actions = [action("AAA", "12-Mar-2020", "Dividend - Rs 5 Per Share"),
                            action("AAA", "13-Mar-2020", "Bonus 2:1"),
                            action("AAA", "04-Nov-2026", "Dividend - Rs 5 Per Share")]
        self.run_it()
        self.assertEqual(self.actions(), [("AAA", "2020-03-13", 3.0), ("AAA", "2026-11-04", 1.0)])

    def test_an_empty_answer_never_wipes_the_list(self):
        self.nse.actions = [action("AAA", "20-Nov-2026", "Bonus 1:1")]
        self.run_it()
        self.nse.actions = []
        self.TODAY = date(2026, 11, 11)
        self.nse.closes[self.TODAY] = {"AAA": 107.0, "BBB": 71.0, "CCC": 14.0}
        self.nse.published_until = self.TODAY
        result = self.run_it()
        self.assertEqual(self.actions(), [("AAA", "2026-11-20", 2.0)])
        self.assertFalse(result["ok"])
        self.assertIn("splits and bonuses could not be checked", result["note"])

    def test_older_years_that_fail_are_read_another_time(self):
        self.nse.actions = [action("AAA", "13-Mar-2020", "Bonus 2:1"), action("AAA", "04-Nov-2026", "Bonus 1:1")]
        def only_new(url, params=None, **_):
            if params["to_date"].endswith("2027"):
                return self.nse.nse_json(url, params)
            raise net.Blocked("busy", 503)
        with mock.patch.object(net, "nse_json", only_new):
            result = self.run_it()
        self.assertEqual((result["ok"], self.actions()), (True, [("AAA", "2026-11-04", 2.0)]))
        self.run_it()
        self.assertEqual(self.actions(), [("AAA", "2020-03-13", 3.0), ("AAA", "2026-11-04", 2.0)])

    # the index fund
    def test_the_official_site_steps_in_for_the_fund(self):
        def get(url, **kw):
            if "mfapi" in url:
                raise net.Unavailable("down")
            if "amfi" in url:
                return Answer(200, "Scheme Code;Scheme Name\n"
                                   "120715;Another Fund;Direct Plan;Growth;INF1;;99.1;10-Nov-2026\n"
                                   "120716;UTI Nifty 50 Index Fund;Direct Plan;Growth;INF2;;178.0805;10-Nov-2026\n")
            return self.nse.get(url, **kw)
        with mock.patch.object(net, "get", get):
            self.run_it()
        self.assertEqual(paths.read_json(paths.market("fund.json"))["nav"], {"2026-11-10": 178.0805})


class ReadingFiles(unittest.TestCase):
    def test_prices(self):
        text = HEADER + """
BOTHWAYS, BE, 24-Dec-2026, 10.00, 11.00, 12.00, 9.00, 10.50, 10.40, 10.30, 50, 0.01, 3, -, -
BOTHWAYS, EQ, 24-Dec-2026, 10.00, 11.00, 12.00, 9.00, 10.50, 10.45, 10.30, 5000, 125.00, 30, 2500, 50.00
M&M, EQ, 24-Dec-2026, 3504.60, 3481.00, 3510.30, 3434.00, 3442.00, 3442.00, 3466.21, 1581139, 54805.66, 74330, 834925, 52.81
SMALLCO, SM, 24-Dec-2026, 5.00, 5.00, 5.00, 5.00, 5.00, 5.00, 5.00, 100, 0.01, 1, 100, 100.00
21STCENMGM, BE, 24-Dec-2026, 50.64, 52.90, 52.95, 48.96, 50.99, 50.96, 50.75, 6830, 3.47, 26, -, -
"""
        day, rows = nse_daily.read_prices(text)
        rows = rows.set_index("symbol")
        self.assertEqual(day, date(2026, 12, 24))
        self.assertEqual(sorted(rows.index), ["21STCENMGM", "BOTHWAYS", "M&M"])
        self.assertEqual(rows.loc["BOTHWAYS", ["series", "close"]].tolist(), ["EQ", 10.45])
        self.assertAlmostEqual(rows.at["M&M", "turnover"], 548.0566)
        self.assertNotEqual(rows.at["21STCENMGM", "delivery"], rows.at["21STCENMGM", "delivery"])   # NaN


class ReadingActions(unittest.TestCase):
    def read(self, subject, face="10"):
        return [(a["kind"], a["factor"]) for a in
                nse_daily.read_action(action("ABC", "24-Dec-2026", subject, face))]

    def test_wordings_nse_really_uses(self):
        for subject, expected in {
            " Bonus 1:1": [("bonus", 2.0)],
            "Bonus 3:1": [("bonus", 4.0)],
            "Bonus 2:5": [("bonus", 1.4)],
            "Face Value Split (Sub-Division) - From Rs 10/- Per Share To Rs 2/- Per Share": [("split", 5.0)],
            "Face Value Split (Sub-Division) - From Rs 5 /- Per Share To Re 1/- Per Share": [("split", 5.0)],
            "Face Value Split (Sub-Division) - From Rs 5/- Per Share To Rs 2/- Per Share": [("split", 2.5)],
            "Fv Splt Frm Rs 10 To Re 1": [("split", 10.0)],
            "Consolidation Of Shares - From Re 1/- Per Share To Rs 10/- Per Share": [("split", 0.1)],
            "Bonus 1:1 And Face Value Split From Rs.10/- To Rs.2/-": [("bonus", 2.0), ("split", 5.0)],
            "Dividend Rs 2 Per Share / Bonus 1:1": [("bonus", 2.0), ("dividend", 1.0)],
            "Demerger": [("demerger", None)],
            "Scheme Of Arrangement In The Nature Of Demerger": [("demerger", None)],
            "Rights 2:21 @ Premium Rs 748/-": [("rights", None)],
            "Buy Back": [("buyback", 1.0)],
            "Annual General Meeting": [],
            "Interest Payment": [],
        }.items():
            with self.subTest(subject):
                self.assertEqual(self.read(subject), expected)

    def test_things_that_only_look_like_more_shares(self):
        for subject in ("Scheme Of Arrangement - Bonus Ncrps 4:1", "Scheme Of Arrangement - Bonus Debentures 6:1",
                        "Scheme Of Arangement- Bonus - 1 Debenture For 1 Equity Share Held",
                        "Capital Reduction - From Rs 10/- To Rs 4/- Per Share"):
            with self.subTest(subject):
                self.assertEqual(self.read(subject), [("other", 1.0)])

    def test_words_a_person_can_read(self):
        def text(subject, face="10"):
            return nse_daily.read_action(action("ABC", "24-Dec-2026", subject, face))[0]["text"]
        self.assertEqual(text("Bonus 3:1"), "Bonus: 3 free shares for every 1 held")
        self.assertEqual(text("Face Value Split - From Rs 5/- To Rs 2/-"), "Share split: every 2 shares became 5")
        self.assertEqual(text("Rights 2:21 @ Premium Rs 748/-", "2"),
                         "Rights issue: owners could buy 2 new shares for every 21 held, at ₹750 each")
        self.assertEqual(text("Interim Dividend - Rs 3 Per Share & Special Dividend Rs 2.50 Per Share"),
                         "Dividend: ₹5.5 a share")
        self.assertEqual(text("Scheme Of Arrangement - Bonus Ncrps 4:1"),
                         "Owners were given bonus preference shares or debentures, not ordinary shares")

    def test_a_line_without_a_date_is_skipped(self):
        self.assertEqual(nse_daily.read_action(action("ABC", "-", "Bonus 1:1")), [])


if __name__ == "__main__":
    unittest.main()
