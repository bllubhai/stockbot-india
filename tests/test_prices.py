"""
Corrected prices, tested on what really happened to real stocks in 2026.
The numbers are the ones NSE printed. Nothing here touches the internet.
"""

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from unittest import mock

import pandas as pd

from core import nse_calendar, nse_daily, paths, prices, universe, yahoo
from core.net import Blocked, Unavailable

NAN = float("nan")

# date, symbol, prev_close, open, high, low, close, volume, turnover (crore), delivery
BOSCH = [("2026-12-22", "BOSCHLTD", 56600, 56600, 57540, 54735, 54735, 101565, 570.95, 53.43),
         ("2026-12-23", "BOSCHLTD", 54735, 2815, 3275, 2765, 3270, 6315862, 1921.10, 15.60),
         ("2026-12-24", "BOSCHLTD", 3270, 3075, 3135, 2890, 2900, 6163594, 1837.90, 21.31)]
SBCL = [("2026-12-22", "SBCL", 1134, 1092, 1139.2, 1055.7, 1128.7, 649071, 72.04, 53.62),
        ("2026-12-23", "SBCL", 1128.7, 1126.6, 1196.3, 1072.6, 1165.4, 319711, 36.63, 53.10),
        ("2026-12-24", "SBCL", 1165.4, 388.6, 404.5, 381.4, 385.4, 493262, 19.29, 58.47)]
VEDL = [("2026-04-29", "VEDL", 739.3, 745, 780, 732.2, 773.6, 54738724, 4178.88, 53.57),
        ("2026-04-30", "VEDL", 773.6, 289.5, 292, 268.7, 271.55, 73870853, 2045.43, 50.21)]
HEG = [("2026-09-04", "HEG", 707.45, 709, 744.9, 695.8, 728.25, 2565950, 184.82, 40.65),
       ("2026-09-07", "HEG", 728.25, 260, 273, 250, 272.2, 3615221, 96.24, NAN),
       ("2026-09-21", "HEG", 272.2, 243.85, 248.9, 240.9, 248.5, 1813114, 44.75, NAN),
       ("2026-09-22", "HEGAM", 248.5, 247, 248, 229.5, 232.9, 1096045, 26.18, 67.57)]
# Ten old shares became one while trading was halted. NSE's list of actions does not have it.
CCAVENUE = [("2026-10-12", "CCAVENUE", 14.9, 14.91, 15.03, 13.61, 13.83, 42602779, 59.77, 42.51),
            ("2026-10-19", "CCAVENUE", 138.3, 135.65, 135.65, 122.42, 130.05, 1380828, 17.96, 50.43)]
SETCO = [("2026-06-01", "SETCO", 28.06, 28.62, 28.62, 28.62, 28.62, 1076206, 3.08, NAN),
         ("2026-06-02", "SETCO", 28.62, 15.93, 15.93, 15.93, 15.93, 291240, 0.46, NAN)]
UJIN = [("2026-12-24", "UJINPHARMA", 153, 166, 175, 161.25, 166.86, 39830185, 666.30, 34.57)]


def bar(day, symbol, close, before=None, opened=None):
    """A made-up day where only the closing price matters."""
    opened = close if opened is None else opened
    return (day, symbol, before or close, opened, max(opened, close), min(opened, close), close, 1000, 1.0, 50.0)


def action(symbol, ex_date, subject, face="10"):
    return nse_daily.read_action({"symbol": symbol, "subject": subject, "faceVal": face,
                                  "exDate": date.fromisoformat(ex_date).strftime("%d-%b-%Y")})


class Prices(unittest.TestCase):
    def setUp(self):
        paths.set_data_root(tempfile.mkdtemp())
        self.renames = {}
        self.at(2026, 12, 27, 12, 0)
        for target, name, stand_in in ((paths, "now_ist", lambda: self.now),
                                       (universe, "resolve", lambda s: self.renames.get(s, s)),
                                       (universe, "former_names", lambda s: [o for o, n in self.renames.items() if n == s])):
            patcher = mock.patch.object(target, name, stand_in)
            patcher.start()
            self.addCleanup(patcher.stop)

    def at(self, *when):
        self.now = datetime(*when, tzinfo=paths.IST)

    def save(self, *rows, actions=()):
        fields = ["date", "symbol", "prev_close", "open", "high", "low", "close", "volume", "turnover", "delivery"]
        table = pd.DataFrame(rows, columns=fields).astype({f: float for f in fields[2:]})
        table["series"], table["date"] = "EQ", table["date"].map(date.fromisoformat)
        for month, part in table.groupby(table["date"].map(lambda d: f"{d:%Y-%m}")):
            part.to_parquet(paths.market("prices", f"{month}.parquet"), index=False)
        paths.write_json(paths.market("actions.json"), {"actions": [a for found in actions for a in found]})

    def closes(self, symbol):
        return prices.history(symbol)["Close"].round(2).tolist()


class Corrections(Prices):
    def test_a_bonus_and_a_split_on_the_same_day(self):
        self.save(*BOSCH, actions=[
            action("BOSCHLTD", "2026-12-23", "Bonus 3:1", "2"),
            action("BOSCHLTD", "2026-12-23", "Face Value Split (Sub-Division) - From Rs 10/- Per Share To Rs 2/- Per Share")])
        hist = prices.history("BOSCHLTD")
        self.assertEqual(self.closes("BOSCHLTD"), [2736.75, 3270, 2900])
        self.assertAlmostEqual(hist["Close"].pct_change().iloc[1] * 100, 19.5, 1)
        self.assertEqual(hist["Volume"].iloc[0], 101565 * 20)
        self.assertEqual(hist["Turnover"].iloc[0], 570.95)                  # money does not change
        self.assertEqual(prices.split_factor("BOSCHLTD", "2026-12-22"), 20)
        self.assertEqual(prices.split_factor("BOSCHLTD", "2026-12-23"), 1)  # that day's price was already the new one
        self.assertEqual(prices.jumps("BOSCHLTD"), [])

    def test_a_bonus_on_the_newest_day(self):
        self.save(*SBCL, actions=[action("SBCL", "2026-12-24", "Bonus 2:1", "2")])
        row = prices.latest().loc["SBCL"]
        self.assertAlmostEqual(row["change_pct"], -0.8, 1)                  # NSE prints 1165.40 as the close before
        self.assertAlmostEqual(row["prev_close"], 1165.4 / 3)

    def test_a_demerger_is_not_a_crash(self):
        self.save(*VEDL, actions=[action("VEDL", "2026-04-30", "Demerger", "1")])
        self.assertEqual(self.closes("VEDL"), [289.5, 271.55])
        found, = prices.actions("VEDL")
        self.assertTrue(found["estimated"])
        self.assertAlmostEqual(found["factor"], 773.6 / 289.5)
        self.assertEqual(prices.split_factor("VEDL", "2026-04-29"), 1)      # nobody got more shares
        self.assertAlmostEqual(prices.price_factor("VEDL", "2026-04-29"), 773.6 / 289.5)
        self.assertEqual(prices.history("VEDL")["Volume"].iloc[0], 54738724)
        self.assertEqual(prices.jumps("VEDL"), [])

    def test_a_split_and_a_demerger_on_the_same_day(self):
        self.save(bar("2026-08-05", "ABC", 100), bar("2026-08-06", "ABC", 33, before=100, opened=30), actions=[
            action("ABC", "2026-08-06", "Demerger"), action("ABC", "2026-08-06", "Bonus 1:1")])
        self.assertEqual(self.closes("ABC"), [30, 33])
        self.assertAlmostEqual(prices.actions("ABC")[0]["factor"], 50 / 30)     # 100 is 50 in new shares
        self.assertEqual(prices.history("ABC")["Volume"].tolist(), [2000, 1000])
        self.assertAlmostEqual(prices.latest().at["ABC", "change_pct"], 10)

    def test_a_fall_nobody_explained_is_flagged_and_left_alone(self):
        self.save(*HEG[:3])
        self.assertEqual(prices.jumps("HEG"), [{"date": "2026-09-07", "move_pct": -62.6}])
        self.assertEqual(self.closes("HEG"), [728.25, 272.2, 248.5])

    def test_the_same_fall_is_explained_once_the_new_symbol_is_known(self):
        # NSE lists HEG's demerger under HEGAM, the symbol it got two weeks later.
        self.renames = {"HEG": "HEGAM"}
        self.save(*HEG, actions=[action("HEGAM", "2026-09-07", "Demerger", "2")])
        self.assertEqual(self.closes("HEGAM"), [260, 272.2, 248.5, 232.9])
        for name in ("HEG", "HEGAM"):
            self.assertEqual(prices.jumps(name), [])
            self.assertAlmostEqual(prices.price_factor(name, "2026-09-04"), 728.25 / 260)

    def test_a_merger_of_shares_nse_never_listed(self):
        self.save(*CCAVENUE)
        self.assertEqual(self.closes("CCAVENUE"), [138.3, 130.05])
        self.assertAlmostEqual(prices.latest().at["CCAVENUE", "change_pct"], -5.97, 2)
        self.assertAlmostEqual(prices.split_factor("CCAVENUE", "2026-10-12"), 0.1)
        found, = prices.actions("CCAVENUE")
        self.assertEqual((found["ex_date"], found["text"]), ("2026-10-19", "Shares combined: every 10 shares became 1"))

    def test_a_merger_of_shares_is_not_counted_twice_when_nse_does_list_it(self):
        self.save(*CCAVENUE, actions=[action("CCAVENUE", "2026-10-13",
                                             "Consolidation Of Shares - From Re 1/- Per Share To Rs 10/- Per Share")])
        self.assertEqual(self.closes("CCAVENUE"), [138.3, 130.05])
        self.assertEqual(len(prices.actions("CCAVENUE")), 1)

    def test_an_odd_printed_close_is_not_taken_for_a_merger_of_shares(self):
        self.save(bar("2026-10-12", "CEREBRAINT", 2.61, 2.86), bar("2026-10-19", "CEREBRAINT", 2.48, 2.86),
                  bar("2026-10-12", "RELISTED", 10), bar("2026-10-19", "RELISTED", 36, before=37))
        self.assertEqual(self.closes("CEREBRAINT"), [2.61, 2.48])
        self.assertEqual(self.closes("RELISTED"), [10, 36])                 # 3.7 times: no such merger exists
        self.assertEqual(prices.actions(), [])
        self.assertEqual(prices.jumps("RELISTED"), [{"date": "2026-10-19", "move_pct": 260.0}])

    def test_a_huge_dividend_is_not_a_crash_but_a_normal_one_is_left_alone(self):
        self.save(*SETCO, actions=[action("SETCO", "2026-06-02", "Interim Dividend - Rs 13 Per Share")])
        self.assertEqual(self.closes("SETCO"), [15.62, 15.93])
        self.save(*SETCO, actions=[action("SETCO", "2026-06-02", "Interim Dividend - Re 0.50 Per Share")])
        self.assertEqual(self.closes("SETCO"), [28.62, 15.93])
        self.assertEqual(prices.actions("SETCO")[0]["factor"], 1)

    def test_a_rights_issue_at_a_low_price(self):
        rows = [bar("2026-08-05", "GENESYS", 100), bar("2026-08-06", "GENESYS", 60, before=100)]
        self.save(*rows, actions=[action("GENESYS", "2026-08-06", "Rights 1:1 @ Premium Rs 10/-", "10")])
        self.assertEqual(self.closes("GENESYS"), [60, 60])                  # one share at 100, one at 20
        self.assertEqual(prices.split_factor("GENESYS", "2026-08-05"), 1)
        self.save(*rows, actions=[action("GENESYS", "2026-08-06", "Rights 1:1 @ Premium Rs 190/-", "10")])
        self.assertEqual(self.closes("GENESYS"), [100, 60])                 # dearer than the market changes nothing

    def test_bonus_preference_shares_change_nothing(self):
        self.save(bar("2026-08-20", "SIYSIL", 500), bar("2026-08-21", "SIYSIL", 495),
                  actions=[action("SIYSIL", "2026-08-21", "Scheme Of Arrangement - Bonus Ncrps 4:1")])
        self.assertEqual(self.closes("SIYSIL"), [500, 495])

    def test_the_same_action_listed_twice_counts_once(self):
        self.save(*SBCL, actions=[action("SBCL", "2026-12-24", "Bonus 2:1"), action("SBCL", "2026-12-24", " Bonus  2:1")])
        self.assertEqual(prices.split_factor("SBCL", "2026-12-22"), 3)

    def test_an_announced_split_waits_for_its_day(self):
        self.save(*SBCL[:2], actions=[action("SBCL", "2026-12-24", "Bonus 2:1")])
        self.at(2026, 12, 23, 20, 0)
        self.assertEqual((prices.split_factor("SBCL", "2026-12-22"), prices.latest().at["SBCL", "close"]), (1, 1165.4))
        # From that morning on everything is in new shares, before the first trade too.
        self.at(2026, 12, 24, 8, 0)
        self.assertEqual(prices.split_factor("SBCL", "2026-12-22"), 3)
        self.assertAlmostEqual(prices.latest().at["SBCL", "close"], 1165.4 / 3)
        self.assertEqual(prices.live(["SBCL"])["SBCL"]["price"], 388.47)

    def test_printed_prices_are_still_there(self):
        self.save(*SBCL, actions=[action("SBCL", "2026-12-24", "Bonus 2:1")])
        self.assertEqual(prices.panel("close", adjusted=False)["SBCL"].tolist(), [1128.7, 1165.4, 385.4])

    def test_what_happened_before_a_company_came_to_nse_is_not_guessed(self):
        self.save(bar("2026-08-03", "OTHER", 5), bar("2026-08-17", "NEWCOMER", 40, before=44, opened=41),
                  actions=[action("NEWCOMER", "2026-08-10", "Demerger"), action("NEWCOMER", "2026-08-11", "Bonus 1:1")])
        self.assertIsNone(prices.price_factor("NEWCOMER", "2026-08-05"))
        self.assertAlmostEqual(prices.latest().at["NEWCOMER", "change_pct"], (40 / 44 - 1) * 100)

    def test_an_old_demerger_without_prices_is_not_guessed(self):
        self.save(*VEDL, actions=[action("VEDL", "2020-04-30", "Demerger"), action("VEDL", "2019-04-30", "Bonus 1:1")])
        self.assertEqual([a["factor"] for a in prices.actions("VEDL")], [2, None])
        self.assertEqual(self.closes("VEDL"), [773.6, 271.55])
        self.assertIsNone(prices.price_factor("VEDL", "2020-01-01"))
        self.assertEqual(prices.split_factor("VEDL", "2019-01-01"), 2)


class Tables(Prices):
    def test_a_panel_has_a_row_per_day_and_blanks_where_nothing_traded(self):
        self.save(bar("2026-12-22", "M&M", 3500), bar("2026-12-22", "GONE", 5),
                  bar("2026-12-23", "M&M", 3504), bar("2026-12-24", "M&M", 3442), bar("2026-12-24", "QUIET", 9))
        table = prices.panel("close", days=2)
        self.assertEqual(list(table.index), [pd.Timestamp("2026-12-23"), pd.Timestamp("2026-12-24")])
        self.assertEqual(sorted(table.columns), ["M&M", "QUIET"])
        self.assertTrue(pd.isna(table["QUIET"].iloc[0]))
        self.assertEqual(len(prices.history("QUIET")), 1)
        with self.assertRaisesRegex(ValueError, "choose one of"):
            prices.panel("price")

    def test_newest_day_of_a_stock_that_did_not_trade_today(self):
        self.save(bar("2026-12-22", "QUIET", 10), bar("2026-12-23", "QUIET", 11, before=10), bar("2026-12-24", "BUSY", 5))
        row = prices.latest().loc["QUIET"]
        self.assertEqual((row["date"], row["close"], prices.last_date()), ("2026-12-23", 11, "2026-12-24"))
        self.assertAlmostEqual(row["change_pct"], 10)

    def test_a_stock_on_its_first_day_is_compared_with_its_issue_price(self):
        self.save(*UJIN)
        self.assertAlmostEqual(prices.latest().at["UJINPHARMA", "change_pct"], 9.06, 2)

    def test_a_symbol_taken_over_by_another_company_is_not_mixed_up(self):
        # Suppose the company split off from HEG, now HEGRAPHITE, takes the free symbol HEG.
        self.renames = {"HEGRAPHITE": "HEG"}
        self.save(*HEG[:3], bar("2026-12-22", "HEGRAPHITE", 564), bar("2026-12-23", "HEGRAPHITE", 570),
                  bar("2026-12-24", "HEG", 574, before=570))
        self.assertEqual(self.closes("HEG"), [564, 570, 574])
        self.assertEqual(list(prices.panel("close").columns), ["HEG"])

    def test_a_symbol_given_up_long_ago_and_used_by_another_stock_now(self):
        self.renames = {"DTIL": "DHUNSERI"}
        self.save(*(bar(f"2026-12-{d}", name, price) for d in (22, 23, 24) for name, price in (("DTIL", 9), ("DHUNSERI", 300))))
        self.assertEqual(self.closes("DHUNSERI"), [300, 300, 300])
        self.assertEqual(prices.panel("close")["DTIL"].tolist(), [9, 9, 9])

    def test_tables_can_be_changed_without_harm(self):
        self.save(*BOSCH)
        for table in (prices.panel("close", adjusted=False), prices.latest(), prices.history("BOSCHLTD")):
            table.iloc[:, 0] = 0
        self.assertEqual(self.closes("BOSCHLTD"), [54735, 3270, 2900])
        self.assertEqual(prices.latest().at["BOSCHLTD", "close"], 2900)

    def test_a_new_day_shows_up_by_itself(self):
        self.save(*BOSCH[:2])
        self.assertEqual(prices.last_date(), "2026-12-23")
        self.save(*BOSCH)
        self.assertEqual(prices.last_date(), "2026-12-24")

    def test_before_the_first_download(self):
        self.assertIsNone(prices.last_date())
        self.assertTrue(prices.panel("close").empty and prices.history("SBCL").empty and prices.latest().empty)
        self.assertTrue(prices.index().empty and prices.fund().empty)
        self.assertEqual((prices.actions(), prices.jumps("SBCL"), prices.split_factor("SBCL", "2020-01-01")), ([], [], 1))

    def test_index_and_fund(self):
        pd.DataFrame({"date": [date(2026, 12, 24), date(2026, 12, 23), date(2026, 12, 24)],
                      "name": ["Nifty 500", "Nifty 500", "NIFTY500 Value 50"], "close": [23664.05, 23878.25, 1.0]}
                     ).to_parquet(paths.market("index.parquet"), index=False)
        paths.write_json(paths.market("fund.json"), {"nav": {"2026-12-24": 178.0805, "2026-12-23": 179.8114}})
        self.assertEqual(prices.index("NIFTY 500").tolist(), [23878.25, 23664.05])
        self.assertEqual(prices.fund(days=1).to_dict(), {pd.Timestamp("2026-12-24"): 178.0805})

    def test_many_threads_at_once(self):
        self.save(*BOSCH, *SBCL, actions=[action("SBCL", "2026-12-24", "Bonus 2:1")])
        with ThreadPoolExecutor(16) as pool:
            found = list(pool.map(lambda i: self.closes("SBCL") if i % 2 else prices.latest().at["BOSCHLTD", "close"], range(200)))
        self.assertEqual({str(f) for f in found}, {"[376.23, 388.47, 385.4]", "2900.0"})


class BadNumbers(Prices):
    def test_a_price_of_zero_in_nses_file_is_a_missing_price(self):
        self.save(("2026-12-23", "ABC", 100, 100, 100, 100, 100, 1000, 1, 50), ("2026-12-24", "ABC", 0, 101, 101, 101, 101, 1000, 1, 50),
                  ("2026-12-23", "XYZ", 50, 50, 50, 50, 50, 1000, 1, 50), ("2026-12-24", "XYZ", 50, 51, 51, 51, 51, 1000, 1, 50))
        newest = prices.latest()
        self.assertEqual((newest.at["ABC", "change_pct"].round(2), newest.at["XYZ", "change_pct"].round(2)), (1.0, 2.0))
        self.assertEqual(self.closes("ABC"), [100.0, 101.0])


class Live(Prices):
    """The saved files end on Thursday 24 December 2026. The 25th is a holiday."""

    def setUp(self):
        super().setUp()
        self.save(*BOSCH, *SBCL, actions=[action("SBCL", "2026-12-24", "Bonus 2:1")])
        self.yahoo, self.asked, self.refuses_from = {}, [], None
        patcher = mock.patch.object(yahoo, "quotes", self.quotes)
        patcher.start()
        self.addCleanup(patcher.stop)

    def quotes(self, symbols, stop=None, **_):
        self.asked.append(list(symbols))
        if self.refuses_from is not None and len(self.asked) > self.refuses_from:
            raise Blocked("too many requests", 429)
        return {s: self.yahoo[s] for s in symbols if s in self.yahoo}

    def quote(self, symbol, price, *when, **more):
        self.yahoo[symbol] = {"regularMarketPrice": price,
                              "regularMarketTime": datetime(*when, tzinfo=paths.IST).timestamp(), **more}

    def test_while_the_market_is_open(self):
        self.at(2026, 12, 28, 11, 0)
        self.quote("BOSCHLTD", 2958, 2026, 12, 28, 10, 59, regularMarketPreviousClose=2900)
        self.assertEqual(prices.live(["BOSCHLTD"]), {"BOSCHLTD": {
            "price": 2958, "change_pct": 2.0, "at": "2026-12-28T10:59:00+05:30", "source": "live", "stale": False}})

    def test_when_yahoo_refuses(self):
        self.at(2026, 12, 28, 11, 0)
        self.refuses_from = 0
        self.assertEqual(prices.live(["BOSCHLTD"]), {"BOSCHLTD": {
            "price": 2900, "change_pct": -11.31, "at": "2026-12-24T15:30:00+05:30", "source": "last close", "stale": True}})

    def test_on_a_day_off_the_saved_close_is_the_newest_price(self):
        self.at(2026, 12, 27, 12, 0)
        found = prices.live(["BOSCHLTD"])["BOSCHLTD"]
        self.assertEqual((found["source"], found["stale"], self.asked), ("last close", False, []))

    def test_in_the_evening_before_nse_has_published(self):
        self.at(2026, 12, 28, 16, 30)
        self.quote("BOSCHLTD", 2958, 2026, 12, 28, 15, 29, regularMarketPreviousClose=2900)
        found = prices.live(["BOSCHLTD"])["BOSCHLTD"]
        self.assertEqual((found["price"], found["source"], found["stale"]), (2958, "last close", False))

    def test_a_brand_new_listing(self):
        self.at(2026, 12, 28, 11, 0)
        self.quote("NEWCO", 120, 2026, 12, 28, 10, 59, regularMarketPreviousClose=100)
        self.quote("NEWER", 50, 2026, 12, 28, 10, 59)
        found = prices.live(["NEWCO", "NEWER", "UNKNOWN"])
        self.assertEqual((found["NEWCO"]["price"], found["NEWCO"]["change_pct"]), (120, 20))
        self.assertIsNone(found["NEWER"]["change_pct"])
        self.assertNotIn("UNKNOWN", found)

    def test_an_old_answer_from_yahoo_loses_to_a_newer_saved_close(self):
        self.at(2026, 12, 28, 11, 0)
        self.quote("BOSCHLTD", 54735, 2026, 12, 22, 15, 29, regularMarketPreviousClose=56600)
        self.assertEqual(prices.live(["BOSCHLTD"])["BOSCHLTD"]["price"], 2900)

    def test_yahoo_does_not_correct_the_close_before_a_split(self):
        self.save(*SBCL[:2], actions=[action("SBCL", "2026-12-24", "Bonus 2:1")])
        self.at(2026, 12, 24, 11, 0)
        self.quote("SBCL", 385.4, 2026, 12, 24, 10, 59, regularMarketPreviousClose=1165.4)
        self.assertEqual(prices.live(["SBCL"])["SBCL"]["change_pct"], -0.79)

    def test_the_day_of_a_demerger_is_compared_with_its_opening_price(self):
        self.save(VEDL[0], actions=[action("VEDL", "2026-04-30", "Demerger")])
        self.at(2026, 4, 30, 11, 0)
        self.quote("VEDL", 280, 2026, 4, 30, 10, 59, regularMarketPreviousClose=773.6, regularMarketOpen=289.5)
        self.assertEqual(prices.live(["VEDL"])["VEDL"]["change_pct"], -3.28)

    def test_a_renamed_stock_answers_to_the_name_it_was_asked_by(self):
        self.renames = {"BOSCH-OLD": "BOSCHLTD"}
        self.assertEqual(prices.live(["BOSCH-OLD"])["BOSCH-OLD"]["price"], 2900)

    def test_a_refusal_halfway_keeps_the_answers_before_it(self):
        self.at(2026, 12, 28, 11, 0)
        names = [f"S{i}" for i in range(150)]
        for name in names:
            self.quote(name, 10, 2026, 12, 28, 10, 59)
        self.assertEqual(list(prices.live(names)), names)
        self.asked.clear()
        self.refuses_from = 1
        self.assertEqual(list(prices.live(names)), names[:100])

    def test_a_page_does_not_wait_minutes_for_yahoo(self):
        def waits(symbols, stop=None, **_):
            if not stop.wait(5):
                self.fail("live() would have waited for as long as Yahoo asks")
            raise Unavailable("stopped")
        self.at(2026, 12, 28, 11, 0)
        with mock.patch.object(yahoo, "quotes", waits), mock.patch.object(prices, "_LIVE_PATIENCE", 0.05):
            self.assertEqual(prices.live(["BOSCHLTD"])["BOSCHLTD"]["source"], "last close")

    def test_the_market_day_decides_what_is_old(self):
        self.assertTrue(nse_calendar.is_trading_day(date(2026, 12, 28)))
        self.at(2026, 12, 28, 9, 0)                 # not open yet, so Thursday's close is still the newest
        self.assertFalse(prices.live(["BOSCHLTD"])["BOSCHLTD"]["stale"])
        self.at(2026, 12, 28, 9, 16)
        self.assertTrue(prices.live(["BOSCHLTD"])["BOSCHLTD"]["stale"])


if __name__ == "__main__":
    unittest.main()
