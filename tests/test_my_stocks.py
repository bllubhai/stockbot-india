"""What was bought, today's price and the checks of the company, joined into one answer."""

import tempfile
import types
import unittest
from unittest import mock

import pandas as pd

from core import my_stocks, paths

NOW = {"symbol": "ABC", "name": "ABC Limited", "size": "Small", "industry": "Steel", "price_date": "2026-12-24", "facts_date": "2026-12-20",
       "pillars": {"company": {"rank": 15.0}}, "above_200dma": True, "days_below_200dma": 0, "flags": [], "flags_checked": True}


def position(symbol="ABC", **more):
    return {"symbol": symbol, "name": f"{symbol} Limited", "qty": 10, "avg_price": 100.0, "avg_now_terms": 100.0, "invested": 1000.0, "price": 110.0,
            "value": 1100.0, "gain": 100.0, "gain_pct": 10.0, "index_value": 1050.0, "lots": [], "weight_pct": 50.0, "stocks_owned": 2, **more}


def calls(*rows):
    columns = ["price_date", "called_at", "rules", "todays_rule", "symbol", "verdict", "code", "careful", "rank", "company_rank", "price_rank", "trend_rank", "price"]
    return pd.DataFrame([[day, f"{day}T20:00:00+05:30", "r", True, symbol, "DON'T BUY", "WEAK", False, 10.0, company, 50.0, 50.0, 90.0]
                         for day, symbol, company in rows], columns=columns)


class MyStocks(unittest.TestCase):
    def setUp(self):
        paths.set_data_root(tempfile.mkdtemp())
        my_stocks._cache.update(mark=None, records={})
        paths.append_jsonl(paths.track("calls.jsonl"), [{"any": 1}])
        self.made = calls(("2026-12-10", "ABC", 12.0), ("2026-12-21", "ABC", 90.0), ("2026-11-20", "ABC", 95.0))
        self.owned = [position(), position("XYZ")]
        import core
        fakes = {
            "holdings": dict(lots=lambda *a: [{"symbol": p["symbol"]} for p in self.owned], positions=lambda live, stocks: [dict(p) for p in self.owned],
                             totals=lambda p: {"value": 1100.0, "gain": 100.0, "gain_pct": 10.0, "index_value": None, "vs_index": None}, saved=lambda: ["LATER"], sales=lambda: [], notice=lambda: None),
            "scan": dict(stocks=lambda: {"ABC": NOW}, latest=lambda: {"price_date": "2026-12-24", "market": {}}),
            "track": dict(calls=lambda: self.made),
            "surveillance": dict(flags=lambda s: [], checked_at=lambda: "2026-12-27"),
            "nse_calendar": dict(upcoming=lambda *a, **k: []),
            "universe": dict(added_since=lambda day: [], resolve=lambda s: {"OLDABC": "ABC"}.get(s, s), day_text=lambda d: d),
            "prices": dict(live=lambda symbols: {s: {"price": 110.0, "change_pct": 1.0, "at": "2026-12-28T11:00:00+05:30", "source": "live", "stale": False} for s in symbols}),
        }
        for name, attrs in fakes.items():
            patch = mock.patch.object(core, name, types.SimpleNamespace(**attrs), create=True)
            patch.start()
            self.addCleanup(patch.stop)

    def test_weak_in_two_checks_a_week_apart_is_a_sell(self):
        found = my_stocks.overview()
        abc = found["positions"][0]
        self.assertEqual((abc["answer"]["answer"], abc["answer"]["code"]), ("SELL", "WEAKER"))
        self.assertIn("10 December 2026", " ".join(abc["answer"]["why"]))      # not 21 December: only three days before
        self.assertEqual((abc["size"], abc["industry"]), ("Small", "Steel"))
        self.assertIn("One stock needs a decision", found["week"]["todo"])

    def test_one_weak_check_alone_is_only_a_watch(self):
        self.made = calls(("2026-12-21", "ABC", 12.0))
        self.assertEqual(my_stocks.overview()["positions"][0]["answer"]["answer"], "WATCH")

    def test_a_stock_that_was_never_checked_is_never_a_sell(self):
        answer = my_stocks.overview()["positions"][1]["answer"]
        self.assertEqual((answer["answer"], answer["code"]), ("KEEP", "NOT_CHECKED"))

    def test_prices_are_called_live_only_when_all_of_them_are(self):
        found = my_stocks.overview()
        self.assertEqual((found["live_source"], found["live_at"]), ("live", "2026-12-28T11:00:00+05:30"))
        self.assertEqual(my_stocks._when({"A": {"source": "live", "at": "2026-12-28T11:00"}, "B": {"source": "last close", "at": "2026-12-24"}}),
                         {"live_at": "2026-12-24", "live_source": "last close"})

    def test_a_stock_on_its_first_day_does_not_break_the_page(self):
        import core
        with mock.patch.object(core.scan, "stocks", lambda: {"ABC": {**NOW, "price_date": None}}):
            self.assertEqual(len(my_stocks.overview()["positions"]), 2)

    def test_one_stock_that_stopped_trading_does_not_make_all_prices_look_old(self):
        quote = lambda at, source: {"price": 1.0, "at": at, "source": source}
        old, new = quote("2026-10-29T15:30:00+05:30", "last close"), quote("2026-12-24T15:30:00+05:30", "last close")
        self.assertEqual(my_stocks._when({"A": old, "B": new}), {"live_at": new["at"], "live_source": "last close"})
        live = quote("2026-12-28T11:00:00+05:30", "live")
        self.assertEqual(my_stocks._when({"A": new, "B": live}), {"live_at": new["at"], "live_source": "last close"})
        self.assertEqual(my_stocks._when({"B": live}), {"live_at": live["at"], "live_source": "live"})

    def test_owning_nothing_is_an_ordinary_answer(self):
        self.owned = []
        found = my_stocks.overview()
        self.assertEqual((found["positions"], found["totals"], found["week"], found["saved"], found["live_at"]), ([], None, None, ["LATER"], None))

    def test_the_answer_for_one_stock_also_by_its_old_symbol(self):
        import core
        core.prices.latest = lambda: pd.DataFrame({"close": [110.0], "change_pct": [float("nan")], "date": ["2026-12-24"]}, index=["ABC"])
        self.assertEqual(my_stocks.answer("oldabc.ns")["answer"], "SELL")
        self.assertIsNone(my_stocks.answer("NOTMINE"))


if __name__ == "__main__":
    unittest.main()
