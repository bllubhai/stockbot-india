"""The chart in plain words: each test is a way the old version misread a chart."""

import re
import unittest

import numpy as np
import pandas as pd

from core import technical_analysis as ta


def bars(close, volume=1000.0, spread=0.01, start="2025-12-01", **columns):
    close = np.asarray(close, dtype=float)
    frame = pd.DataFrame({"Open": np.r_[close[0], close[:-1]], "High": 0.0, "Low": 0.0, "Close": close, "Volume": volume},
                         index=pd.bdate_range(start, periods=len(close)))
    frame["High"] = frame[["Open", "Close"]].max(axis=1) * (1 + spread / 2)
    frame["Low"] = frame[["Open", "Close"]].min(axis=1) * (1 - spread / 2)
    for name, values in columns.items():
        frame[name] = values
    return frame


def replace_last(frame, *candles):
    """The last bars as (open, high, low, close)."""
    frame = frame.copy()
    frame.iloc[-len(candles):, :4] = np.array(candles, dtype=float)
    return frame


def noisy(length=300, drift=0.001, swing=0.01, seed=4):
    return 100 * np.exp(np.cumsum(np.random.default_rng(seed).normal(drift, swing, length)))


def read(frame):
    return {s["name"]: s for s in ta.analyze_chart(frame)["signals"]}


class Basics(unittest.TestCase):
    def test_shape(self):
        result = ta.analyze_chart(bars(noisy()))
        self.assertEqual(set(result), {"signals", "summary"})
        for s in result["signals"]:
            self.assertEqual(set(s), {"name", "verdict", "message"})
            self.assertIn(s["verdict"], ("bullish", "bearish", "caution", "neutral"))
            self.assertRegex(s["message"], r"^[A-Z].*\.$")
            self.assertNotRegex(s["message"], "nan|None")
        self.assertIn("does not change the answer", result["summary"])

    def test_warnings_come_first(self):
        """A page that shows only some lines must not hide the bad ones."""
        order = ["bearish", "caution", "bullish", "neutral"]
        for seed in range(8):
            found = [order.index(s["verdict"]) for s in ta.analyze_chart(bars(noisy(seed=seed, drift=0)))["signals"]]
            self.assertEqual(found, sorted(found))

    def test_little_or_nothing_to_read(self):
        for frame in (None, pd.DataFrame(), bars([100, 101, 102]), pd.DataFrame({"Close": [1, 2, 3]})):
            result = ta.analyze_chart(frame)
            self.assertEqual(result["signals"], [])
            self.assertIn("too few", result["summary"])

    def test_a_blank_day_changes_nothing(self):
        whole = bars(noisy())
        hole = pd.concat([whole.iloc[:-6], whole.iloc[[-6]].assign(Open=np.nan, High=np.nan, Low=np.nan, Close=np.nan), whole.iloc[-5:]])
        without = whole.drop(whole.index[-6])
        self.assertEqual(ta.analyze_chart(hole), ta.analyze_chart(without))
        blank_end = pd.concat([whole, whole.iloc[[-1]] * np.nan])
        self.assertEqual(ta.analyze_chart(blank_end), ta.analyze_chart(whole))

    def test_works_without_volume(self):
        self.assertNotIn("Who is busier", read(bars(noisy()).drop(columns="Volume")))

    def test_rsi_edges(self):
        self.assertEqual(ta.rsi(pd.Series(np.arange(1.0, 50))).iloc[-1], 100)
        self.assertEqual(ta.rsi(pd.Series(np.arange(50.0, 1, -1))).iloc[-1], 0)
        self.assertTrue(np.isnan(ta.rsi(pd.Series([5.0] * 50)).iloc[-1]))


class HugeMoves(unittest.TestCase):
    def test_a_demerger_is_not_read_as_a_crash(self):
        close = np.r_[noisy(200), noisy(60, seed=9) * 0.35]
        found = read(bars(close))
        self.assertIn("One huge move", found)
        self.assertRegex(found["One huge move"]["message"], r"fell \d\d% in one day, on \d+ \w+ 2026")
        self.assertEqual(list(found)[0], "One huge move")
        self.assertNotIn("Longer trend", found, "an average over both companies means nothing")
        self.assertRegex(found["Price and its average"]["message"], r"last 50 trading days")

    def test_right_after_it_there_is_nothing_to_read(self):
        result = ta.analyze_chart(bars(np.r_[noisy(200), noisy(5) * 0.3]))
        self.assertEqual([s["name"] for s in result["signals"]], ["One huge move"])
        self.assertIn("only 5 trading days since that huge move", result["summary"])


class FallingIsNotGood(unittest.TestCase):
    def test_a_new_low_is_a_warning(self):
        close = np.r_[noisy(200, drift=0), 100.0]
        close[-1] = close[-31:-1].min() * 0.95
        found = read(bars(close))
        self.assertEqual((found["30-day range"]["verdict"], found["Stretch"]["verdict"]), ("bearish", "caution"))
        self.assertIn("falling prices often keep falling", found["Stretch"]["message"])

    def test_just_above_the_low_is_a_warning_too(self):
        close = np.r_[noisy(200, drift=0, swing=0.004)]
        close[-1] = close[-31:-1].min()
        self.assertEqual(read(bars(close, spread=0.002))["30-day range"]["verdict"], "caution")

    def test_a_collapsed_stock_is_no_buying_chance(self):
        rising = np.linspace(100, 160, 240) + np.sin(np.arange(240)) * 0.8
        path = read(bars(np.r_[rising, rising[-1] * np.array([0.93, 0.87, 0.81, 0.76, 0.71])]))["90-day path"]
        self.assertEqual(path["verdict"], "bearish")
        self.assertIn("dropped clearly below the rising path", path["message"])
        for frame in (bars(np.r_[rising, rising[-1] * 0.95]), bars(rising)):
            self.assertNotRegex(read(frame)["90-day path"]["message"], "buy")


class Volume(unittest.TestCase):
    def test_who_is_busier_does_not_depend_on_the_start(self):
        close = 100 + np.cumsum(np.tile([1.0, -1.0], 60))
        volume = np.tile([1000.0, 1100.0], 60)
        self.assertEqual(read(bars(close, volume))["Who is busier"]["verdict"], "neutral")
        early_selling = np.r_[np.linspace(300, 100, 60), close]
        heavy = np.r_[np.full(60, 9e5), volume]
        self.assertEqual(read(bars(early_selling, heavy))["Who is busier"]["verdict"], "neutral")

    def test_heavy_trading_needs_a_direction(self):
        close, volume = noisy(120, swing=0.004), np.r_[np.full(119, 1000.0), 3000.0]
        for step, verdict, word in ((1.03, "bullish", "rose 3.0%"), (0.97, "bearish", "fell 3.0%")):
            close[-1] = close[-2] * step
            s = read(bars(close, volume))["Last day's trading"]
            self.assertEqual(s["verdict"], verdict)
            self.assertIn(f"{word} with 3.0 times the usual trading", s["message"])
        close[-1] = close[-2]
        self.assertNotIn("Last day's trading", read(bars(close, volume)))


class DailyMoves(unittest.TestCase):
    def test_a_price_that_doubled_is_not_wilder(self):
        for growth in (2.6, 1.0, 1 / 2.6):
            frame = bars(np.geomspace(100, 100 * growth, 260), spread=0.02)
            self.assertIn("as much as usual", read(frame)["Daily moves"]["message"])

    def test_real_change_is_seen(self):
        calm, wild = noisy(240, swing=0.005), noisy(20, swing=0.05, seed=8)
        self.assertEqual(read(bars(np.r_[calm, calm[-1] * wild / 100]))["Daily moves"]["verdict"], "caution")


class TiringMoves(unittest.TestCase):
    NAME = "Selling or buying is tiring"

    def lows(self, tail):
        """A steep fall, a bounce, a slightly lower but gentle low, then ``tail``."""
        return np.r_[np.full(60, 100.0) + np.sin(np.arange(60)) * 0.3, np.linspace(99, 80, 6), np.linspace(81, 90, 6),
                     np.linspace(89.5, 79, 12), tail]

    def test_seen_while_fresh(self):
        s = read(bars(self.lows(np.linspace(80, 83, 5))))[self.NAME]
        self.assertEqual(s["verdict"], "bullish")
        self.assertRegex(s["message"], r"RSI \d+, then \d+")

    def test_forgotten_when_old(self):
        self.assertNotIn(self.NAME, read(bars(self.lows(np.linspace(80, 95, 11)))))


class Shapes(unittest.TestCase):
    HAMMER = (100.0, 100.4, 94.0, 100.3)

    def test_a_hammer_needs_a_fall_before_it(self):
        falling = replace_last(bars(np.linspace(130, 101, 60)), self.HAMMER)
        rising = replace_last(bars(np.linspace(60, 99, 60)), self.HAMMER)
        self.assertEqual(read(falling)["Last day's shape"]["verdict"], "bullish")
        self.assertNotIn("Last day's shape", read(rising))

    def test_a_shooting_star_needs_a_rise_before_it(self):
        star = (100.0, 106.0, 99.6, 99.7)
        self.assertEqual(read(replace_last(bars(np.linspace(60, 99, 60)), star))["Last day's shape"]["verdict"], "bearish")
        self.assertNotIn("Last day's shape", read(replace_last(bars(np.linspace(130, 101, 60)), star)))

    def test_three_strong_days_must_be_strong(self):
        base = bars(np.linspace(100, 101, 60))
        tiny = replace_last(base, *[(101 + i * 0.05, 103, 99, 101.03 + i * 0.05) for i in range(3)])
        near_the_high = replace_last(base, *[(102.6 + i * 0.05, 103.1, 99, 102.9 + i * 0.05) for i in range(3)])
        self.assertNotIn("Last three days", read(near_the_high))
        strong = replace_last(base, *[(101 + i * 2, 103.1 + i * 2, 100.9 + i * 2, 103 + i * 2) for i in range(3)])
        self.assertNotIn("Last three days", read(tiny))
        self.assertEqual(read(strong)["Last three days"]["verdict"], "bullish")


class Averages(unittest.TestCase):
    def test_the_crossing_is_dated_right(self):
        close = np.r_[np.linspace(200, 100, 200), np.linspace(101, 220, 60)]
        frame = bars(close)
        gap = frame["Close"].rolling(50).mean() - frame["Close"].rolling(200).mean()
        since = int((gap.iloc[::-1] > 0).to_numpy().argmin()) - 1
        self.assertLess(since, 30)
        s = read(frame)["Longer trend"]
        self.assertEqual(s["verdict"], "bullish")
        self.assertIn(f"{since} trading days ago", s["message"])

    def test_dips_and_bounces(self):
        dip = np.r_[np.linspace(100, 200, 240), np.linspace(198, 178, 20)]
        self.assertIn("a dip in a longer rise", read(bars(dip))["Price and its average"]["message"])
        bounce = np.r_[np.linspace(200, 100, 240), np.linspace(101, 122, 20)]
        self.assertIn("a bounce in a longer fall", read(bars(bounce))["Price and its average"]["message"])

    def test_prices_are_exact_enough_to_compare(self):
        message = read(bars(np.r_[np.full(240, 131.9), 131.6]))["Price and its average"]["message"]
        shown = re.findall(r"₹[\d.,]+\d", message)
        self.assertEqual(shown[0], "₹131.6")
        self.assertNotEqual(shown[0], shown[1])


if __name__ == "__main__":
    unittest.main()
