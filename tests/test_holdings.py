"""
What the owner bought and sold. Everything here uses the real price, calendar and stock-list
modules on small files, because the mistakes that matter happen between them: a split that is
counted twice, a renamed stock that disappears, a purchase that is lost.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest import mock

import pandas as pd

from core import holdings, nse_daily, paths, prices

MONDAY = "2026-12-28"


class Case(unittest.TestCase):
    """An empty StockBot on Monday 28 December 2026 at 8 pm. NSE's newest day is that same Monday."""

    def setUp(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        self.addCleanup(paths.set_data_root, paths.data())
        paths.set_data_root(folder)
        os.makedirs(paths.private())
        self.now = datetime(2026, 12, 28, 20, 0, tzinfo=paths.IST)
        patch = mock.patch.object(paths, "now_ist", lambda: self.now)
        patch.start()
        self.addCleanup(patch.stop)
        self.closes, self.actions, self.stocks, self.renames = {}, [], {}, []
        self.fund = {"2026-01-05": 100.0, "2026-06-01": 110.0, "2026-12-24": 119.0, MONDAY: 120.0}
        for symbol in ("TCS", "GOOD"):
            self.listed(symbol)
        self.trades("TCS", {"2026-01-05": 1000, "2026-06-01": 500, "2026-12-24": 590, MONDAY: 600})

    # ── the market ──
    def listed(self, symbol, listed_on="2010-01-04", active=True, **more):
        self.stocks[symbol] = {"symbol": symbol, "name": f"{symbol.title()} Limited", "series": "EQ", "isin": None, "listed_on": listed_on,
                               "first_seen": "2026-01-01", "last_seen": MONDAY, "active": active, "nifty500": False, "industry": None,
                               "joined_on": None, **more}
        self.save_market()

    def trades(self, symbol, closes):
        """Closing prices as NSE printed them. Each day moved 1% up and down around its close."""
        self.closes[symbol] = closes
        self.save_market()

    def happened(self, symbol, ex_date, subject, face="10"):
        """A company action, in NSE's own words."""
        self.actions += nse_daily.read_action({"symbol": symbol, "subject": subject, "faceVal": face,
                                               "exDate": f"{date.fromisoformat(ex_date):%d-%b-%Y}"})
        self.save_market()

    def renamed(self, old, new, day):
        self.renames.append([old, new, day])
        self.stocks.pop(old, None)
        self.listed(new)

    def save_market(self):
        rows = []
        for symbol, closes in self.closes.items():
            before = None
            for day, close in sorted(closes.items()):
                rows.append((date.fromisoformat(day), symbol, "EQ", before or close, close, close * 1.01, close * 0.99, close, 1000.0, 1.0, 50.0))
                before = close
        fields = ["date", "symbol", "series", "prev_close", "open", "high", "low", "close", "volume", "turnover", "delivery"]
        table = pd.DataFrame(rows, columns=fields).astype({f: float for f in fields[3:]})
        for month, part in table.groupby(table["date"].map(lambda d: f"{d:%Y-%m}")):
            part.to_parquet(paths.market("prices", f"{month}.parquet"), index=False)
        paths.write_json(paths.market("actions.json"), {"actions": self.actions})
        paths.write_json(paths.market("fund.json"), {"nav": self.fund})
        paths.write_json(paths.data("universe.json"), {"stocks": self.stocks, "renames": self.renames})

    # ── the owner ──
    def owned(self, symbol="TCS"):
        """Shares, average price and what was paid, for one stock."""
        p = self.position(symbol)
        return p["qty"], round(p["avg_price"], 2), round(p["invested"], 2)

    def position(self, symbol="TCS", live=None):
        return next(p for p in holdings.positions(live or {}, {}) if p["symbol"] == symbol)

    def refused(self, work, *args, **kw):
        """The sentence the owner reads. Nothing may have changed."""
        before = self.files()
        with self.assertRaises((ValueError, LookupError)) as caught:
            work(*args, **kw)
        self.assertEqual(self.files(), before)
        return str(caught.exception)

    def files(self):
        return {file.name: file.read_text(encoding="utf-8") for file in sorted(Path(paths.private()).iterdir())}

    def log(self):
        return paths.read_jsonl(paths.private("log.jsonl"))


class Splits(Case):
    def test_the_owners_example(self):
        """10 shares at 1,000, a 1:1 bonus, now 20 shares at 500."""
        holdings.buy("TCS", 10, 1000, "2026-01-05")
        self.assertEqual(self.owned(), (10, 1000, 10000))
        self.happened("TCS", "2026-06-01", "Bonus 1:1")
        self.assertEqual(self.owned(), (20, 500, 10000))
        p = self.position()
        self.assertEqual((p["price"], p["value"], p["gain"], p["gain_pct"]), (600, 12000, 2000, 20))
        [lot] = holdings.lots("TCS")
        # What was typed stays as it was typed, so that it can be corrected.
        self.assertEqual((lot["qty"], lot["qty_bought"], lot["price"], lot["price_now_terms"], lot["on"]), (20, 10, 1000, 500, "2026-01-05"))
        self.assertIn("Bonus: 1 free share for every 1 held, on 1 June 2026", p["notes"][0]["text"])

    def test_a_purchase_on_the_day_of_the_split_already_has_the_new_price(self):
        self.happened("TCS", "2026-06-01", "Bonus 1:1")
        holdings.buy("TCS", 10, 500, "2026-06-01")
        self.assertEqual(self.owned(), (10, 500, 5000))

    def test_a_split_counts_from_the_morning_of_its_day(self):
        holdings.buy("TCS", 10, 600, "2026-12-24")
        self.happened("TCS", "2026-12-29", "Face Value Split (Sub-Division) - From Rs 10/- Per Share To Re 1/- Per Share")
        self.assertEqual(self.owned(), (10, 600, 6000))
        self.now = datetime(2026, 12, 29, 8, 0, tzinfo=paths.IST)
        self.assertEqual(self.owned(), (100, 60, 6000))
        self.assertEqual(self.position()["value"], 6000, "yesterday's price of 600 is 60 now")

    def test_a_split_and_a_bonus_on_one_day(self):
        holdings.buy("TCS", 3, 40000, "2026-01-05")
        self.happened("TCS", "2026-06-01", "Face Value Split (Sub-Division) - From Rs 10 To Rs 2")
        self.happened("TCS", "2026-06-01", "Bonus 3:1")
        self.assertEqual(self.owned(), (60, 2000, 120000))

    def test_several_purchases_and_sales_around_a_split(self):
        """The oldest shares are sold first, and every price is in the shares of its own day."""
        holdings.buy("TCS", 10, 1000, "2026-01-05")
        holdings.buy("TCS", 5, 520, "2026-06-01")
        self.happened("TCS", "2026-06-01", "Bonus 1:1")
        [early] = holdings.sell("TCS", 4, 1100, "2026-03-02")                 # before the bonus: 4 of the 10
        self.assertEqual((early["qty"], early["buy_price"], early["gain"]), (4, 1000, 400))
        self.assertEqual(self.owned(), (17, round((6000 + 2600) / 17, 2), 8600))
        rows = holdings.sell("TCS", 14, 590, "2026-12-24")                    # the 12 that are left of the first, and 2 more
        self.assertEqual([(r["qty"], r["buy_price"], r["bought_on"], r["gain"]) for r in rows],
                         [(12, 500, "2026-01-05", 1080), (2, 520, "2026-06-01", 140)])
        self.assertEqual(self.owned(), (3, 520, 1560))
        self.assertEqual([lot["qty"] for lot in holdings.lots("TCS", open_only=False)], [0, 3])
        self.assertEqual([(r["on"], r["qty"]) for r in holdings.sales()], [("2026-12-24", 12), ("2026-12-24", 2), ("2026-03-02", 4)])

    def test_only_whole_shares_exist(self):
        """1 free share for every 2 held: 5 and 4 shares are 13 in all, and selling 13 leaves nothing."""
        holdings.buy("TCS", 5, 900, "2026-01-05")
        holdings.buy("TCS", 4, 900, "2026-01-06")
        self.happened("TCS", "2026-06-01", "Bonus 1:2")
        self.assertEqual(self.owned(), (13, round(8100 / 13, 2), 8100))
        self.assertIn("so you can't sell 14", self.refused(holdings.sell, "TCS", 14, 600, MONDAY))
        self.assertEqual(sum(row["qty"] for row in holdings.sell("TCS", 13, 600, MONDAY)), 13)
        self.assertEqual((holdings.lots("TCS"), holdings.positions({}, {})), ([], []))

    def test_ten_shares_become_one(self):
        holdings.buy("TCS", 25, 100, "2026-01-05")
        self.happened("TCS", "2026-06-01", "Consolidation Of Shares From Re 1 To Rs 10")
        self.assertEqual(self.owned()[0], 2)
        self.assertEqual(holdings.lots("TCS")[0]["price_now_terms"], 1000)

    def test_the_tax_office_sees_bonus_shares_as_new_and_free(self):
        holdings.buy("TCS", 10, 1000, "2026-01-05", charges=20)
        self.happened("TCS", "2026-06-01", "Bonus 1:1")
        parts = lambda: [(s["qty"], round(s["cost"], 2), s["since"]) for s in holdings.lots("TCS")[0]["shares"]]
        self.assertEqual(parts(), [(10, 10020, "2026-01-05"), (10, 0, "2026-06-01")])
        holdings.sell("TCS", 4, 590, "2026-12-24")
        self.assertEqual(parts(), [(6, 6012, "2026-01-05"), (10, 0, "2026-06-01")])
        self.happened("TCS", "2026-12-28", "Face Value Split (Sub-Division) - From Rs 10 To Rs 2")
        self.assertEqual(parts(), [(30, 6012, "2026-01-05"), (50, 0, "2026-06-01")])
        self.assertEqual(self.owned(), (80, 100, 8016))

    def test_a_split_nse_lists_late_changes_nothing_that_was_saved(self):
        holdings.buy("TCS", 10, 1000, "2026-01-05")
        holdings.sell("TCS", 4, 1100, "2026-03-02")
        before = self.files()
        self.happened("TCS", "2026-06-01", "Bonus 1:1")
        self.assertEqual(self.owned(), (12, 500, 6000))
        self.assertEqual(self.files(), before)

    def test_after_the_market_data_was_deleted_everything_still_opens(self):
        """It may be deleted, it downloads again. Until then the bonus is unknown, and the update
        itself asks what the owner has, so nothing here may fail."""
        holdings.buy("TCS", 10, 1000, "2026-01-05")
        holdings.buy("GOOD", 5, 200, "2026-01-05")
        self.happened("TCS", "2026-06-01", "Bonus 1:1")
        holdings.sell("TCS", 15, 600, MONDAY)
        shutil.rmtree(paths.market())
        self.assertEqual([lot["symbol"] for lot in holdings.lots()], ["GOOD"])
        self.assertEqual(self.position("GOOD")["value"], None)
        self.assertEqual(len(holdings.sales()), 1)
        holdings.buy("GOOD", 1, 210, MONDAY)
        self.save_market()
        self.assertEqual(self.owned(), (5, 500, 2500))


class ValueThatLeftTheCompany(Case):
    """The price falls, but the owner has the difference in another form."""

    def test_a_demerger_is_not_a_loss(self):
        self.trades("VEDL", {"2026-04-29": 773.6, "2026-04-30": 270.0, MONDAY: 270.0})
        self.listed("VEDL")
        holdings.buy("VEDL", 10, 773.6, "2026-04-29")
        self.happened("VEDL", "2026-04-30", "Demerger")
        p = self.position("VEDL")
        self.assertEqual((p["qty"], round(p["avg_price"], 2), round(p["gain_pct"], 2)), (10, 270.0, 0.0))
        self.assertIn("you got shares of it", p["notes"][0]["text"])
        self.assertEqual(holdings.lots("VEDL")[0]["price"], 773.6)

    def test_a_demerger_from_before_the_saved_prices_cannot_be_compared(self):
        self.happened("TCS", "2023-07-20", "Demerger")
        holdings.buy("TCS", 10, 1000, "2021-05-03")
        p = self.position()
        self.assertIsNone(p["avg_now_terms"], "nobody may call this a loss of 40%")
        self.assertEqual((p["invested"], p["value"]), (10000, 6000))
        self.assertIn("better than it looks", p["notes"][0]["text"])
        holdings.buy("GOOD", 1, 10, MONDAY)
        self.assertEqual(self.position("GOOD")["avg_now_terms"], 10)

    def test_a_very_large_dividend_is_money_back(self):
        self.trades("SETCO", {"2026-06-01": 28.62, "2026-06-02": 15.93, MONDAY: 15.93})
        self.listed("SETCO")
        holdings.buy("SETCO", 100, 28.62, "2026-06-01")
        self.assertAlmostEqual(self.position("SETCO")["gain_pct"], -44.34, 2)
        self.happened("SETCO", "2026-06-02", "Special Dividend - Rs 13 Per Share")
        p = self.position("SETCO")
        self.assertAlmostEqual(p["gain_pct"], 1.98, 1)
        self.assertIn("₹13 a share", p["notes"][0]["text"])

    def test_a_rights_issue_lowers_the_price_but_not_what_was_paid(self):
        self.trades("RIGHTS", {"2026-02-17": 9.0, "2026-02-18": 2.0, MONDAY: 2.0})
        self.listed("RIGHTS")
        holdings.buy("RIGHTS", 100, 9, "2026-02-17")
        self.happened("RIGHTS", "2026-02-18", "Rights 7:1 @ Premium Rs 0", face="1")      # worth (9 + 7 x 1) / 8 = 2 afterwards
        p = self.position("RIGHTS")
        self.assertEqual((p["avg_price"], round(p["avg_now_terms"], 2), p["invested"]), (9, 2.0, 900))
        self.assertIn("add them as a purchase", p["notes"][0]["text"])


class Selling(Case):
    def setUp(self):
        super().setUp()
        holdings.buy("TCS", 10, 1000, "2026-01-05", charges=20)

    def test_more_than_owned(self):
        self.assertEqual(self.refused(holdings.sell, "TCS", 11, 600, MONDAY), "You own 10 shares of TCS, so you can't sell 11.")
        self.assertEqual(self.refused(holdings.sell, "GOOD", 1, 600, MONDAY), "You have no shares of GOOD in My stocks.")

    def test_more_than_owned_on_that_day(self):
        holdings.buy("TCS", 10, 590, "2026-12-24")
        self.assertEqual(self.refused(holdings.sell, "TCS", 15, 600, "2026-06-01"),
                         "On 1 June 2026 you owned 10 shares of TCS, so you can't have sold 15.")
        self.assertIn("On 2 January 2026 you owned 0 shares", self.refused(holdings.sell, "TCS", 1, 600, "2026-01-02"))

    def test_shares_that_were_sold_later_cannot_be_sold_twice(self):
        holdings.sell("TCS", 8, 600, "2026-12-24")
        said = self.refused(holdings.sell, "TCS", 5, 600, "2026-06-01")
        self.assertIn("You already wrote down that you sold 8 shares of TCS on 24 December 2026", said)
        self.assertEqual(len(holdings.sell("TCS", 2, 600, "2026-06-01")), 1)

    def test_charges_make_the_gain_smaller(self):
        [row] = holdings.sell("TCS", 5, 1200, "2026-06-01", charges=30, reason=" Needed the money ")
        self.assertEqual((row["gain"], row["buy_price"], row["reason"]), (5 * 200 - 10 - 30, 1000, "Needed the money"))
        self.assertAlmostEqual(row["gain_pct"], 100 * 960 / 5010)
        self.assertEqual(self.owned(), (5, 1000, 5010))

    def test_what_the_index_fund_did_meanwhile(self):
        holdings.sell("TCS", 5, 1200, "2026-06-01")
        [row] = holdings.sales()
        self.assertAlmostEqual(row["index_pct"], 10)
        self.assertEqual((row["name"], row["symbol"], row["days_held"]), ("Tcs Limited", "TCS", 147))
        self.fund = {}
        self.save_market()
        self.assertIsNone(holdings.sales()[0]["index_pct"], "not known is not 0%")

    def test_bought_and_sold_on_one_day(self):
        holdings.buy("GOOD", 3, 100, MONDAY)
        [row] = holdings.sell("GOOD", 3, 101, MONDAY)
        self.assertEqual((row["gain"], row["days_held"], row["index_pct"]), (3, 0, 0))


class Correcting(Case):
    def setUp(self):
        super().setUp()
        self.lot = holdings.buy("TCS", 10, 1000, "2026-01-05", note="first", snapshot={"verdict": "BUY", "rank": 97.0})["id"]

    def test_a_typing_mistake(self):
        lot = holdings.edit(self.lot, qty=12, price=990.5, on="2026-06-01")
        self.assertEqual((lot["qty"], lot["price"], lot["on"], lot["note"], lot["snapshot"]["verdict"]), (12, 990.5, "2026-06-01", "first", "BUY"))
        self.assertEqual(self.owned(), (12, 990.5, 11886))

    def test_what_cannot_be_is_refused(self):
        for changes in ({"qty": 0}, {"qty": 2.5}, {"price": -1}, {"on": "2027-01-01"}, {"charges": "x"}, {"symbol": "GOOD"}, {}):
            with self.subTest(changes=changes):
                self.refused(holdings.edit, self.lot, **changes)
        self.assertIn("no longer in My stocks", self.refused(holdings.edit, "lot-nope", qty=5))
        self.assertIn("no longer in My stocks", self.refused(holdings.delete, "lot-nope"))

    def test_a_correction_must_fit_what_was_sold(self):
        [sale] = holdings.sell("TCS", 8, 600, "2026-12-24")
        for work in (lambda: holdings.edit(self.lot, qty=5), lambda: holdings.edit(self.lot, on=MONDAY), lambda: holdings.delete(self.lot)):
            self.assertIn("On 24 December 2026 you sold 8 shares of TCS", self.refused(work))
        self.assertEqual(holdings.edit(self.lot, qty=8)["qty"], 0)
        # A sale can be typed wrongly as well. Removing it gives the shares back.
        holdings.delete(sale["id"])
        self.assertEqual((self.owned()[0], holdings.sales()), (8, []))
        holdings.delete(self.lot)
        self.assertEqual(holdings.positions({}, {}), [])

    def test_nothing_is_forgotten(self):
        holdings.edit(self.lot, qty=12)
        holdings.delete(self.lot)
        self.assertEqual([(line["n"], line["did"], (line["before"] or {}).get("qty")) for line in self.log()],
                         [(1, "buy", None), (2, "edit", 10), (3, "delete", 12)])


class WhatWasTyped(Case):
    def test_what_cannot_be_a_purchase(self):
        good = {"symbol": "TCS", "qty": 5, "price": 600, "on": MONDAY}
        wrong = [("qty", v) for v in (0, -5, 2.5, None, "five", True, float("nan"), float("inf"))]
        wrong += [("price", v) for v in (0, -1, None, "x", float("nan"))] + [("charges", v) for v in (-1, "x", float("nan"))]
        wrong += [("on", v) for v in ("2026-12-29", "0026-12-24", "24-12-2026", "", None)] + [("symbol", v) for v in ("", " ", None, 7)]
        for key, value in wrong:
            with self.subTest(key=key, value=value):
                said = self.refused(holdings.buy, **{**good, key: value})
                self.assertTrue(said.endswith((".", "?")), said)
        self.assertEqual(self.refused(holdings.buy, **{**good, "on": "2026-12-29"}), "That day hasn't happened yet.")

    def test_a_normal_purchase_raises_no_questions(self):
        lot = holdings.buy("tcs.ns", 5, 605, MONDAY, note=" I like it ", charges=None)
        self.assertEqual((lot["symbol"], lot["warnings"], lot["note"], lot["charges"]), ("TCS", [], "I like it", 0))

    def test_a_day_nse_was_closed_is_questioned_but_saved(self):
        for day, written in (("2026-12-26", "26 December 2026"), ("2026-12-25", "25 December 2026")):
            self.assertEqual(holdings.buy("TCS", 1, 590, day)["warnings"], [f"NSE was closed on {written}. Is the day right?"])
        self.assertEqual(self.owned()[0], 2)

    def test_a_price_far_from_the_real_one_is_questioned_but_saved(self):
        lot = holdings.buy("TCS", 5, 60, MONDAY)
        self.assertEqual(lot["warnings"], ["You wrote ₹60 for one share, but on 28 December 2026 it traded between ₹594 and ₹606."])
        self.assertEqual(self.owned(), (5, 60, 300))
        self.assertEqual(holdings.edit(lot["id"], price=600)["warnings"], [])
        [row] = holdings.sell("TCS", 1, 6000.5, MONDAY)
        self.assertIn("You wrote ₹6,000.50 for one share", row["warnings"][0])

    def test_today_before_nse_has_published(self):
        """A share may move 20% a day, so only a very different price is questioned."""
        self.now = datetime(2026, 12, 29, 11, 0, tzinfo=paths.IST)
        self.assertEqual(holdings.buy("TCS", 1, 700, "2026-12-29")["warnings"], [])
        self.assertIn("on 28 December 2026 it traded", holdings.buy("TCS", 1, 900, "2026-12-29")["warnings"][0])

    def test_numbers_copied_from_the_broker_after_a_split(self):
        """The broker's app shows 20 shares at 500 for 10 bought at 1,000. Together with the old
        date that would be split a second time."""
        self.happened("TCS", "2026-06-01", "Bonus 1:1")
        [said] = holdings.buy("TCS", 20, 500, "2026-01-05")["warnings"]
        self.assertIn("₹500 is the price after a split or bonus. On 5 January 2026 one share cost between ₹990 and ₹1,010.", said)
        [said] = holdings.buy("TCS", 10, 1000, "2026-01-05")["warnings"]
        self.assertEqual(said, "There was a split or bonus since then: your 10 shares became 20, at ₹500 each. Your broker app should show "
                               "the same number.")

    def test_shares_from_an_ipo_arrive_before_the_first_day(self):
        self.listed("FRESH", listed_on="2026-12-24")
        self.assertEqual(holdings.buy("FRESH", 10, 100, "2026-12-19")["warnings"], [])
        self.assertIn("joined NSE on 24 December 2026", holdings.buy("FRESH", 10, 100, "2026-06-01")["warnings"][0])

    def test_a_symbol_nse_does_not_know_is_questioned(self):
        self.assertEqual(holdings.buy("TSC", 5, 600, MONDAY)["warnings"], ["NSE has no stock called TSC. Is the symbol right?"])
        os.remove(paths.data("universe.json"))
        self.assertEqual(holdings.buy("TSC", 5, 600, MONDAY)["warnings"], [], "without NSE's list nobody can say")

    def test_long_ago_there_is_nothing_to_compare_with(self):
        self.assertEqual(holdings.buy("TCS", 5, 3, "2015-03-02")["warnings"], [])
        self.assertEqual(holdings.buy("GOOD", 5, 3, "2026-03-02")["warnings"], [])

    def test_a_broken_price_file_cannot_stop_a_purchase(self):
        with mock.patch.object(prices, "history", side_effect=RuntimeError("damaged")):
            self.assertEqual(holdings.buy("TCS", 5, 600, MONDAY)["warnings"], [])
        self.assertEqual(self.owned()[0], 5)


class RenamedAndGone(Case):
    def test_a_renamed_stock_stays_one_stock(self):
        self.listed("HEG")
        self.trades("HEG", {"2026-09-21": 248.5})
        holdings.buy("HEG", 10, 250, "2026-09-21")
        holdings.save("HEG")
        self.closes["HEGAM"] = {"2026-09-22": 233.0, MONDAY: 260.0}
        self.renamed("HEG", "HEGAM", "2026-09-22")
        holdings.buy("HEGAM", 5, 260, MONDAY)
        for name in ("HEG", "HEGAM", "hegam.ns"):
            self.assertEqual([(lot["symbol"], lot["qty"]) for lot in holdings.lots(name)], [("HEGAM", 10), ("HEGAM", 5)])
        [p] = holdings.positions({}, {})
        self.assertEqual((p["symbol"], p["qty"], p["value"], p["name"]), ("HEGAM", 15, 3900, "Hegam Limited"))
        self.assertEqual(p["notes"][0]["text"], "Its symbol was HEG when you bought it.")
        self.assertEqual(sum(row["qty"] for row in holdings.sell("HEG", 12, 260, MONDAY)), 12)
        self.assertEqual({row["symbol"] for row in holdings.sales()}, {"HEGAM"})
        self.assertEqual(holdings.saved(), ["HEGAM"])
        holdings.unsave("HEGAM")
        self.assertEqual(holdings.saved(), [])

    def test_a_stock_that_left_nse_keeps_its_last_price(self):
        self.trades("GOOD", {"2026-06-01": 50.0, "2026-10-01": 40.0})
        holdings.buy("GOOD", 10, 50, "2026-06-01")
        self.assertIsNone(self.position("GOOD")["left_nse"])
        self.listed("GOOD", active=False, last_seen="2026-10-05")
        p = self.position("GOOD")
        self.assertEqual((p["left_nse"], p["value"], p["price_date"], p["price_is_old"], p["days_without_trade"]),
                         ("2026-10-05", 400, "2026-10-01", True, 88))

    def test_saving_for_later(self):
        for symbol in ("GOOD", "tcs.ns", "GOOD"):
            holdings.save(symbol)
        self.assertEqual(holdings.saved(), ["GOOD", "TCS"])
        self.assertEqual(len(self.log()), 2, "saving the same stock again changes nothing")
        holdings.unsave("GOOD")
        holdings.unsave("GOOD")
        self.assertEqual(holdings.saved(), ["TCS"])


class NothingIsLost(Case):
    def fill(self):
        lot = holdings.buy("TCS", 10, 1000, "2026-01-05", snapshot={"verdict": "BUY"})
        holdings.buy("GOOD", 5, 200, "2026-06-01")
        holdings.sell("TCS", 4, 600, "2026-12-24")
        holdings.edit(lot["id"], price=1001)
        holdings.save("GOOD")

    def everything(self):
        return holdings.lots(open_only=False), holdings.sales(), holdings.saved()

    def damage(self, text):
        with open(paths.private("holdings.json"), "w", encoding="utf-8") as f:
            f.write(text)

    def aside(self):
        return [name for name in os.listdir(paths.private()) if name.startswith("holdings.damaged")]

    def test_a_damaged_list_is_moved_aside_and_built_again(self):
        self.fill()
        before, good = self.everything(), self.files()["holdings.json"]
        self.assertIsNone(holdings.notice())
        kinds = {"half a file": good[:200], "empty": "", "a list": "[]", "nothing in it": "{}", "no price": good.replace('"price": 1001', '"price": null'),
                 "a word for a number": good.replace('"qty": 10', '"qty": "ten"'), "not text": "\x00\x01"}
        for number, (name, text) in enumerate(kinds.items(), 1):
            with self.subTest(name):
                self.damage(text)
                self.assertEqual(self.everything(), before)
                self.assertEqual(len(self.aside()), number)
                self.assertIn(text, [self.files()[aside] for aside in self.aside()], "the damaged file is kept as it was")
                self.assertIn("damaged on 28 December 2026. StockBot built it again from its log", holdings.notice())
        holdings.buy("GOOD", 1, 200, MONDAY)
        self.assertEqual(len(holdings.lots()), 3)
        self.now = datetime(2027, 1, 20, 8, 0, tzinfo=paths.IST)
        self.assertIsNone(holdings.notice(), "after two weeks it is old news")

    @unittest.skipIf(os.name == "nt", "Windows has no such permissions")
    def test_nobody_else_on_this_computer_can_read_it(self):
        self.fill()
        for file in Path(paths.private()).iterdir():
            self.assertEqual(file.stat().st_mode & 0o077, 0, file.name)

    def test_a_deleted_list_is_built_again(self):
        self.fill()
        before = self.everything()
        os.remove(paths.private("holdings.json"))
        self.assertEqual(self.everything(), before)
        self.assertIn("was gone", holdings.notice())

    def test_without_a_log_the_damaged_list_is_kept_and_the_owner_is_told(self):
        """StockBot must go on working: the market update asks what is owned, and so does every purchase."""
        for log in (None, "nonsense\n[1]\n"):
            for first in (holdings.lots, holdings.notice, lambda: holdings.buy("TCS", 1, 600, MONDAY)):
                with self.subTest(log=log):
                    self.fill()
                    self.damage("{broken")
                    os.remove(paths.private("log.jsonl"))
                    if log:
                        Path(paths.private("log.jsonl")).write_text(log, encoding="utf-8")
                    first()
                    self.assertIn("There was no log to repair it from, so only what you write down from now on is here.", holdings.notice())
                    self.assertIn("{broken", [self.files()[name] for name in self.aside()])
                    holdings.buy("GOOD", 2, 200, MONDAY)
                    kept = holdings.lots()
                    self.damage("")
                    self.assertEqual(holdings.lots(), kept, "the new list has a log of its own")
                    for name in os.listdir(paths.private()):
                        os.remove(paths.private(name))

    def test_a_log_that_was_deleted_or_cut_off_heals_itself(self):
        self.fill()
        whole = self.files()["log.jsonl"]
        for text in ("", whole[:-40], "nonsense\n", whole + '{"n": 6, "did": "b'):
            with self.subTest(text=text[-20:]):
                with open(paths.private("log.jsonl"), "w", encoding="utf-8") as f:
                    f.write(text)
                holdings.buy("GOOD", 1, 200, MONDAY)
                before = self.everything()
                self.damage("")
                self.assertEqual(self.everything(), before)
                self.assertNotIn("part of the log was damaged", holdings.notice())

    def test_a_gap_in_the_log_is_told(self):
        self.fill()
        lines = self.files()["log.jsonl"].splitlines()
        with open(paths.private("log.jsonl"), "w", encoding="utf-8") as f:
            f.write("\n".join([lines[0], *lines[2:]]) + "\n")
        self.damage("")
        self.assertEqual({lot["symbol"] for lot in holdings.lots()}, {"TCS"})
        self.assertIn("a part of the log was damaged too", holdings.notice())

    def test_when_saving_fails_nothing_has_changed(self):
        self.fill()
        before = self.files()
        for broken in ("write_json", "append_jsonl"):
            full = OSError(28, "No space left on device")
            with self.subTest(broken), mock.patch.object(paths, broken, side_effect=full), self.assertRaises(OSError):
                holdings.buy("TCS", 1, 600, MONDAY)
            self.assertEqual(json.loads(self.files()["holdings.json"]), json.loads(before["holdings.json"]))
            self.assertEqual(self.files()["log.jsonl"], before["log.jsonl"])
        self.assertEqual(holdings.buy("TCS", 1, 600, MONDAY)["qty"], 1)

    def test_a_disk_that_cannot_be_read_is_not_an_empty_list(self):
        self.fill()
        with mock.patch("builtins.open", side_effect=PermissionError(13, "not allowed")), self.assertRaises(PermissionError):
            holdings.lots()
        self.assertEqual(self.aside(), [])

    def test_a_damaged_list_is_repaired_once(self):
        """The page asks for several things at the same moment."""
        self.fill()
        before = holdings.lots()
        self.damage("")
        found = []
        threads = [threading.Thread(target=lambda: found.append(holdings.lots())) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual((found, len(self.aside())), ([before] * 8, 1))

    def test_threads_that_save_at_once(self):
        """Every purchase of every thread is there, in the list and in the log."""
        failed = []

        def work(number):
            try:
                for i in range(5):
                    holdings.buy("TCS" if i % 2 else "GOOD", 1 + number, 600, MONDAY)
                    holdings.lots()
            except Exception as e:
                failed.append(e)

        threads = [threading.Thread(target=work, args=(n,)) for n in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(failed, [])
        self.assertEqual(sorted(lot["qty"] for lot in holdings.lots()), sorted((1 + n) for n in range(8) for _ in range(5)))
        self.assertEqual([line["n"] for line in self.log()], list(range(1, 41)))

    def test_two_threads_cannot_sell_the_same_shares(self):
        holdings.buy("TCS", 10, 600, "2026-12-24")
        results = []

        def work():
            try:
                results.append(len(holdings.sell("TCS", 7, 600, MONDAY)))
            except ValueError as e:
                results.append(str(e))

        threads = [threading.Thread(target=work) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(sorted(map(str, results)), ["1"] + ["You own 3 shares of TCS, so you can't sell 7."] * 3)
        self.assertEqual(self.owned()[0], 3)

    def test_the_page_and_a_terminal_window_save_at_once(self):
        """Two more programs, like ``stockbot --buy`` next to the running page."""
        program = ("import sys; from core import holdings, paths\n"
                   "for i in range(6): holdings.buy('GOOD', int(sys.argv[1]), 100, '2026-12-24')")
        others = [subprocess.Popen([sys.executable, "-c", program, str(n)], cwd=paths.ROOT, env={**os.environ, "STOCKBOT_DATA": paths.data()})
                  for n in (2, 3)]
        for _ in range(6):
            holdings.buy("GOOD", 1, 100, "2026-12-24")
        self.assertEqual([p.wait(timeout=60) for p in others], [0, 0])
        self.assertEqual(sorted(lot["qty"] for lot in holdings.lots()), [1] * 6 + [2] * 6 + [3] * 6)
        self.assertEqual([line["n"] for line in self.log()], list(range(1, 19)))


class WhatItIsWorth(Case):
    def live(self, price, change=1.0, at=MONDAY + "T19:00:00+05:30", stale=False):
        return {"price": price, "change_pct": change, "at": at, "source": "live", "stale": stale}

    def test_several_stocks_together(self):
        holdings.buy("TCS", 10, 1000, "2026-01-05")
        holdings.buy("GOOD", 10, 200, "2026-06-01", charges=10)
        got = holdings.positions({"TCS": self.live(660, 10.0), "GOOD": self.live(340, 0.0)}, {"GOOD": {"name": "The Good Company"}})
        tcs, good = got
        self.assertEqual((tcs["symbol"], tcs["value"], tcs["gain"], tcs["gain_pct"]), ("TCS", 6600, -3400, -34))
        self.assertEqual((good["name"], good["invested"], good["gain"], good["avg_price"]), ("The Good Company", 2010, 1390, 200))
        self.assertEqual((round(tcs["weight_pct"], 1), round(good["weight_pct"], 1), tcs["stocks_owned"]), (66.0, 34.0, 2))
        # The same money in the fund: 100 -> 120, and 110 -> 120.
        self.assertAlmostEqual(tcs["index_value"], 12000)
        total = holdings.totals(got)
        self.assertEqual((total["invested"], total["value"], total["gain"]), (12010, 10000, -2010))
        self.assertAlmostEqual(total["vs_index"], 10000 - 12000 - 2010 * 120 / 110)
        self.assertAlmostEqual(total["today"], 600)
        self.assertAlmostEqual(total["gain_pct"], -100 * 2010 / 12010)

    def test_a_price_nobody_knows_is_never_zero(self):
        holdings.buy("TCS", 10, 600, "2026-12-24")
        holdings.buy("GOOD", 10, 200, "2026-06-01")                       # no price was ever saved for it
        got = holdings.positions({}, {})
        good = next(p for p in got if p["symbol"] == "GOOD")
        self.assertEqual([good[k] for k in ("price", "value", "gain", "gain_pct", "weight_pct", "yearly_pct", "gain_today")], [None] * 7)
        self.assertFalse(good["price_is_old"])
        self.assertEqual((good["qty"], good["invested"], round(got[0]["weight_pct"])), (10, 2000, 75))
        total = holdings.totals(got)
        self.assertEqual((total["invested"], total["value"], total["gain"], total["gain_pct"], total["vs_index"]), (8000, None, None, None, None))

    def test_a_quote_without_a_price_is_replaced_by_the_last_close(self):
        holdings.buy("TCS", 10, 600, "2026-12-24")
        for quote in ({"price": None, "at": None}, {"price": float("nan"), "at": MONDAY}):
            p = self.position(live={"TCS": quote})
            self.assertEqual((p["price"], p["price_date"]), (600, MONDAY))

    def test_nothing_owned(self):
        self.assertEqual((holdings.positions({}, {}), holdings.lots(), holdings.sales(), holdings.saved()), ([], [], [], []))
        total = holdings.totals([])
        self.assertEqual((total["invested"], total["value"], total["gain"], total["gain_pct"], total["today"]), (0, 0, 0, None, None))
        self.assertEqual(os.listdir(paths.private()), [], "looking creates no files")

    def test_an_old_price_is_called_old(self):
        self.trades("GOOD", {"2026-12-01": 100.0, "2026-12-24": 110.0})
        holdings.buy("GOOD", 10, 100, "2026-12-01")
        p = self.position("GOOD")
        self.assertEqual((p["price"], p["price_is_old"], p["days_without_trade"], p["day_change_pct"], p["gain_today"]), (110, True, 4, None, None))
        p = self.position("GOOD", {"GOOD": self.live(111)})
        self.assertEqual((p["price"], p["price_is_old"], p["days_without_trade"], p["day_change_pct"]), (111, False, 0, 1.0))

    def test_what_changed_today(self):
        """Shares bought today only count from what was paid for them."""
        holdings.buy("TCS", 10, 1000, "2026-01-05")
        holdings.buy("TCS", 10, 630, MONDAY)
        self.assertAlmostEqual(self.position(live={"TCS": self.live(660, 10.0)})["gain_today"], 10 * 60 + 10 * 30)
        self.now = datetime(2026, 12, 29, 8, 0, tzinfo=paths.IST)
        self.assertIsNone(self.position()["gain_today"], "yesterday's change is not today's")
        self.assertIsNone(holdings.totals(holdings.positions({}, {}))["today"])

    def test_the_yearly_return_needs_a_year(self):
        holdings.buy("TCS", 10, 500, "2025-12-29")
        self.assertIsNone(self.position()["yearly_pct"])
        self.now = datetime(2026, 12, 29, 20, 0, tzinfo=paths.IST)
        self.assertAlmostEqual(self.position()["yearly_pct"], 20, 4)
        holdings.buy("TCS", 10, 600, "2026-12-28")                         # one day old: it must not dilute the first
        self.assertAlmostEqual(self.position()["yearly_pct"], 20, delta=0.1)

    def test_the_index_fund(self):
        holdings.buy("TCS", 1, 1000, "2026-05-30")                         # a Saturday: the fund's price of Monday counts
        self.assertAlmostEqual(self.position()["index_value"], 1000 * 120 / 110)
        self.fund = {"2026-05-29": 109.0, "2026-06-01": 110.0, "2026-12-10": 130.0}
        self.save_market()
        self.assertIsNone(self.position()["index_value"], "a fund price from 18 days ago says nothing about today")
        self.fund = {"2026-06-02": 110.0, MONDAY: 130.0}
        self.save_market()
        self.assertIsNone(self.position()["index_value"], "the fund did not exist yet")

    def test_why_a_loss_may_not_be_real(self):
        self.trades("GOOD", {"2026-09-23": 1000.0, "2026-09-24": 640.0, MONDAY: 600.0})
        holdings.buy("GOOD", 1, 1000, "2026-09-23")
        holdings.buy("TCS", 1, 6000, MONDAY)
        self.assertEqual((self.position("GOOD")["falls"], self.position("GOOD")["doubts"]), ([{"date": "2026-09-24", "move_pct": -36.0}], []))
        tcs = self.position("TCS")
        self.assertIn("You wrote ₹6,000", tcs["doubts"][0])
        self.assertEqual((tcs["avg_now_terms"], round(tcs["avg_at_most"], 2)), (6000, round(606 * 1.1, 2)))
        self.assertEqual(self.position("GOOD")["avg_at_most"], 1000)

    def test_what_a_share_can_have_cost_follows_a_split(self):
        holdings.buy("TCS", 10, 3000, "2026-01-05")                        # it traded at 1,000
        self.happened("TCS", "2026-06-01", "Bonus 1:1")
        p = self.position()
        self.assertEqual((p["avg_now_terms"], round(p["avg_at_most"], 2)), (1500, round(505 * 1.1, 2)))
        self.assertIn("between ₹990 and ₹1,010", p["doubts"][0])


if __name__ == "__main__":
    unittest.main()
