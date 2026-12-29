import hashlib
import json
import shutil
import sys
import tempfile
import types
import unittest
from unittest import mock

import numpy as np
import pandas as pd

import core
from core import decide as real_rule
from core import factors as real_factors
from core import history, paths, rules


class Sandbox(unittest.TestCase):
    """A temporary data folder, and stand-ins for the modules of other builders."""

    def setUp(self):
        before, folder = paths.data(), tempfile.mkdtemp()
        paths.set_data_root(folder)
        self.addCleanup(shutil.rmtree, folder)
        self.addCleanup(paths.set_data_root, before)
        self.renamed = {}
        self.listed = {}
        self.use("universe", resolve=lambda symbol: self.renamed.get(symbol, symbol),
                 get=lambda symbol: self.listed.get(symbol))

    def use(self, name, **functions):
        fake = types.ModuleType(f"core.{name}")
        fake.__dict__.update(functions)
        for patch in (mock.patch.dict(sys.modules, {f"core.{name}": fake}),
                      mock.patch.object(core, name, fake, create=True)):
            patch.start()
            self.addCleanup(patch.stop)


def old_row(ticker, when, price=100.0, confidence=85, **points):
    return {"schema_version": 2, "scan_date": when, "ticker": ticker, "signal": "BUY", "score": 24.3,
            "confidence": confidence, "price": price,
            "factor_scores": {"Fund": 35, "Comp": 28, "Macro": 15, "Sent": 45, "FinH": 30, "Val": 28, "Fut": 25,
                              **points}}


class OldScans(Sandbox):
    def save(self, *rows, raw=""):
        with open(paths.data("scan_history.jsonl"), "w", encoding="utf-8") as f:
            f.write("".join(json.dumps(r) + "\n" for r in rows) + raw)

    def test_no_file_gives_an_empty_table_with_the_usual_columns(self):
        table = history.old_scans()
        self.assertTrue(table.empty)
        self.assertEqual(list(table.columns), history.COLUMNS)

    def test_symbols_are_bare_and_points_become_columns(self):
        self.save(old_row("M&M.NS", "2026-06-08T16:57:15", Fund=52.0))
        first = history.old_scans().iloc[0]
        self.assertEqual(first["symbol"], "M&M")
        self.assertEqual((first["scan_date"], first["scanned_at"]), ("2026-06-08", "2026-06-08T16:57:15"))
        self.assertEqual((first["Fund"], first["Val"], first["price"]), (52.0, 28.0, 100.0))

    def test_a_price_of_zero_means_no_price(self):
        self.save(old_row("LTIM.NS", "2026-06-10T11:29:19", price=0.0))
        self.assertTrue(history.old_scans()["price"].isna().all())

    def test_the_scan_with_blank_prices_is_marked_and_says_why(self):
        self.save(old_row("TCS.NS", "2026-06-26T13:28:52"), old_row("TCS.NS", "2026-07-09T01:18:21"))
        good, bad = history.old_scans().to_dict("records")
        self.assertFalse(good["bad"])
        self.assertTrue(bad["bad"])
        self.assertIn("chart scores are wrong", bad["problem"])

    def test_scan_size_tells_a_full_scan_from_a_single_lookup_on_the_same_day(self):
        self.save(old_row("TCS.NS", "2026-05-01T11:02:11"),
                  old_row("TCS.NS", "2026-05-01T14:18:03"), old_row("INFY.NS", "2026-05-01T14:18:03"))
        self.assertEqual(history.old_scans()["scan_size"].tolist(), [1, 2, 2])

    def test_a_damaged_line_is_skipped(self):
        self.save(old_row("TCS.NS", "2026-06-08T16:57:15"), raw='{"ticker": "INFY.NS", "scan_da')
        self.assertEqual(history.old_scans()["symbol"].tolist(), ["TCS"])

    def test_reading_leaves_the_file_exactly_as_it_was(self):
        self.save(old_row("TCS.NS", "2026-06-08T16:57:15"))

        def fingerprint():
            with open(paths.data("scan_history.jsonl"), "rb") as f:
                return hashlib.sha256(f.read()).hexdigest()
        before = fingerprint()
        history.old_scans()
        self.assertEqual(fingerprint(), before)


class OldMarket(Sandbox):
    """1,100 made-up companies with random prices, and old scans of them."""

    STOCKS = 1100

    def setUp(self):
        super().setUp()
        self.dice = np.random.default_rng(7)
        self.names = [f"S{i:04d}" for i in range(self.STOCKS)]
        self.days = pd.bdate_range("2025-11-24", periods=290)
        steps = self.dice.normal(0.0002, 0.02, (len(self.days), self.STOCKS))
        self.closes = pd.DataFrame(100 * np.cumprod(1 + steps, axis=0), index=self.days, columns=self.names)
        self.kinds = {}
        self.use("decide", trend_inputs=self.trend_inputs)
        self.use("factors", kind=lambda fields: fields["sector"])
        self.use("fundamentals", get_many=lambda symbols: {
            s: {"fields": {"sector": self.kinds.get(s, "company")}} for s in symbols})

    @staticmethod
    def trend_inputs(closes):
        filled = closes.ffill()
        return pd.DataFrame({
            "ret_6m": (filled.iloc[-1] / filled.iloc[-126] - 1) * 100 if len(closes) >= 126 else np.nan,
            "ret_12m": np.nan, "vol": closes.pct_change().std(), "sessions": closes.notna().sum()})

    def save_scans(self, *scans, best=(), poor=()):
        """``scans`` are (finished at, number of stocks). ``best`` get full marks."""
        rows = []
        for when, size in scans:
            for i, name in enumerate(self.names[:size]):
                points = {"Fund": i % 60, "FinH": i % 40, "Val": (i * 7) % 70}
                if name in best:
                    points = {"Fund": 70, "FinH": 50, "Val": 80}
                rows.append(old_row(name + ".NS", when, confidence=30 if name in poor else 90, **points))
        with open(paths.data("scan_history.jsonl"), "w", encoding="utf-8") as f:
            f.write("".join(json.dumps(r) + "\n" for r in rows))

    def make_rise(self, names):
        climb = np.outer(1.002 ** np.arange(len(self.days)), np.full(len(names), 100.0))
        self.closes[names] = climb * (1 + self.dice.normal(0, 0.002, climb.shape))

    def bought(self):
        made = history.verdicts(self.closes)["made"]
        return set(made.loc[made["verdict"] == "BUY", "symbol"])


class TodaysRuleOnOldScans(OldMarket):
    def test_good_company_fair_price_rising_trend_is_a_buy_and_few_are(self):
        best = self.names[10:20]
        self.make_rise(best)
        self.save_scans(("2026-08-12T18:43:28", self.STOCKS), best=best)
        bought = self.bought()
        self.assertLessEqual(set(best), bought)
        self.assertLessEqual(len(bought), 0.05 * self.STOCKS + 1)                   # only the top 5% can be

    def test_every_limit_of_the_rule_is_applied(self):
        self.save_scans(("2026-08-12T18:43:28", self.STOCKS))
        open_door = json.loads(json.dumps(rules.load()))
        open_door["buy"]["min_rank"] = 0                                            # so that only the other limits hold
        with mock.patch.object(rules, "load", lambda: open_door):
            made = history.verdicts(self.closes)["made"]
        bought = made[made["verdict"] == "BUY"]
        lowest = bought[["company_rank", "price_rank", "trend_rank"]].min()
        self.assertTrue(40 <= lowest["company_rank"] < 42 and 25 <= lowest["price_rank"] < 27
                        and 40 <= lowest["trend_rank"] < 42, lowest.to_dict())
        self.assertAlmostEqual(made.loc[made["careful"], "company_rank"].max(), 20, delta=2)

    def test_it_gives_the_same_answers_as_the_real_rule(self):
        self.use("decide", trend_inputs=real_rule.trend_inputs)
        self.kinds = {name: kind for i, name in enumerate(self.names)
                      for kind in [{0: "bank", 1: "lender", 2: "insurer", 3: "finance"}.get(i % 25, "company")]}
        self.closes.loc["2026-12-15", self.names[5:60:7]] = np.nan                  # some did not trade that day
        self.closes.loc["2026-08-03":"2026-10-01", self.names[100:140]] = np.nan    # some hardly trade at all
        self.closes.loc[:"2026-03-31", self.names[200:400]] = np.nan                # some are less than a year old
        self.save_scans(("2026-12-15T18:43:28", self.STOCKS))
        ours = history.verdicts(self.closes)["made"].set_index("symbol")

        known = self.closes.loc[:"2026-12-15"]
        trend, traded = real_rule.trend_inputs(known), known.iloc[-126:].notna()
        old = history.old_scans().set_index("symbol")
        rows = [{"symbol": s, "kind": self.kinds[s], "price": 100.0, "price_date": "2026-12-15",
                 "facts_date": "2026-12-15", "completeness": 90, "flags": [], "flags_checked": True,
                 "traded_today": bool(traded[s].iloc[-1]), "traded_126": int(traded[s].sum()),
                 "bank": {"gross_bad_loans_pct": 1.0, "net_bad_loans_pct": 0.2, "capital_pct": 17.0,
                          "return_on_assets_pct": 1.5, "quarter": "2026-06-30"} if self.kinds[s] == "bank" else None,
                 "factors": {"Fundamentals": {"score": old.at[s, "Fund"] / 0.7},
                             "Financial Health": {"score": old.at[s, "FinH"] / 0.5},
                             "Valuation": {"score": old.at[s, "Val"]}}, **trend.loc[s].to_dict()}
                for s in self.names]
        theirs = {r["symbol"]: r for r in real_rule.judge(rows)}
        bought = {s for s in ours.index if ours.at[s, "verdict"] == "BUY"}
        self.assertGreater(len(bought), 20)
        self.assertEqual(bought, {s for s, r in theirs.items() if r["verdict"] == "BUY"})
        self.assertEqual({s for s in ours.index if ours.at[s, "careful"]},
                         {s for s, r in theirs.items() if r["careful"]})
        for s in ours.index:
            self.assertAlmostEqual(ours.at[s, "rank"], theirs[s]["rank"], delta=0.11, msg=s)

    def test_lenders_insurers_thin_data_and_stocks_that_do_not_trade_are_never_bought(self):
        best = self.names[1:7]
        self.make_rise(best)
        self.kinds = {"S0001": "lender", "S0002": "insurer"}
        self.closes.loc["2026-08-12", "S0003"] = np.nan                             # no trade that day
        self.save_scans(("2026-08-12T18:43:28", self.STOCKS), best=best, poor=["S0004"])
        self.assertEqual(self.bought() & set(best), {"S0005", "S0006"})

    def test_later_prices_cannot_change_the_answer(self):
        self.save_scans(("2026-06-26T13:28:52", self.STOCKS))                       # a Friday, before the close
        before = history.verdicts(self.closes)["made"]
        self.assertEqual(before["price_date"].unique().tolist(), ["2026-06-25"])    # Thursday's close was the newest
        self.closes.loc["2026-06-26":] *= self.dice.uniform(0.5, 2, self.STOCKS)
        pd.testing.assert_frame_equal(history.verdicts(self.closes)["made"], before)

    def test_banks_are_compared_with_banks(self):
        self.kinds = {name: "bank" for name in self.names[:50]}
        self.save_scans(("2026-08-12T18:43:28", self.STOCKS))
        made = history.verdicts(self.closes)["made"]
        banks = made[made["symbol"].isin(self.kinds)]
        self.assertGreater(banks["company_rank"].max(), 98)
        self.assertLess(banks["company_rank"].min(), 5)

    def test_a_renamed_stock_keeps_its_place(self):
        self.save_scans(("2026-08-12T18:43:28", self.STOCKS))
        self.closes = self.closes.rename(columns={"S0007": "NEWNAME"})
        self.renamed = {"S0007": "NEWNAME"}
        self.kinds = {"NEWNAME": "bank"}                                            # facts are kept under the new name
        found = history.verdicts(self.closes)
        row = found["made"].set_index("symbol").loc["S0007"]
        self.assertEqual(row["company_rank"], 50.0)                                 # the only bank, so in the middle
        self.assertEqual(found["facts_known"], 1.0)

    def test_bad_small_and_too_early_scans_are_left_out_with_a_reason(self):
        self.save_scans(("2026-04-29T12:37:13", 1), ("2026-05-01T14:18:03", self.STOCKS), ("2026-06-10T11:29:19", 213),
                        ("2026-07-09T01:18:21", self.STOCKS), ("2026-08-12T18:43:28", self.STOCKS))
        found = history.verdicts(self.closes)
        self.assertEqual(found["made"]["price_date"].unique().tolist(), ["2026-08-12"])
        why = {x["scan_date"]: x["why"] for x in found["left_out"]}
        self.assertEqual(sorted(why), ["2026-05-01", "2026-06-10", "2026-07-09"])
        self.assertIn("not enough prices", why["2026-05-01"])
        self.assertIn("only 213", why["2026-06-10"])
        self.assertIn("chart scores are wrong", why["2026-07-09"])

    def test_two_scans_of_the_same_week_are_not_counted_twice(self):
        self.save_scans(("2026-08-12T18:43:28", self.STOCKS), ("2026-08-16T14:34:03", self.STOCKS),
                        ("2026-08-19T18:00:00", self.STOCKS))
        found = history.verdicts(self.closes)
        self.assertEqual(found["made"]["price_date"].unique().tolist(), ["2026-08-12", "2026-08-19"])
        self.assertEqual([x["scan_date"] for x in found["left_out"]], ["2026-08-16"])
        self.assertIn("only 2 trading days after", found["left_out"][0]["why"])

    def test_without_company_facts_the_name_decides_and_that_is_admitted(self):
        self.use("fundamentals", get_many=lambda symbols: {})
        self.use("factors", kind=real_factors.kind)
        self.listed = {"S0001": {"name": "Sample Housing Finance Limited", "industry": "Financial Services"},
                       "S0002": {"name": "Sample Bank Limited", "industry": None},
                       "S0003": {"name": "Sample Motors Limited", "industry": "Automobile and Auto Components"}}
        best = self.names[1:4]
        self.make_rise(best)
        self.save_scans(("2026-08-12T18:43:28", self.STOCKS), best=best)
        found = history.verdicts(self.closes)
        made = found["made"].set_index("symbol")
        self.assertEqual(made.loc[best, "verdict"].tolist(), ["DON'T BUY", "DON'T BUY", "BUY"])
        self.assertEqual(made.at["S0002", "company_rank"], 50.0)                    # the only bank, so in the middle
        self.assertEqual(found["facts_known"], 0)
        self.assertIn("judged by their name", found["differences"][-1])

        # Yahoo does not know the company: every fact is there, and every fact is blank.
        self.use("fundamentals", get_many=lambda symbols: {
            s: {"fields": {"name": None, "sector": None, "industry": None, "debt_equity": None}} for s in symbols})
        made = history.verdicts(self.closes)["made"].set_index("symbol")
        self.assertEqual(made.loc[best, "verdict"].tolist(), ["DON'T BUY", "DON'T BUY", "BUY"])


if __name__ == "__main__":
    unittest.main()
