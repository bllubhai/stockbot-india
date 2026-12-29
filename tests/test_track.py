import contextlib
import io
import json
import os
import unittest
from unittest import mock

import numpy as np
import pandas as pd

from core import paths, rules, track
from tests.test_history import OldMarket, Sandbox


def stock(symbol, verdict="DON'T BUY", rank=50.0, careful=False, price=100.0):
    pillar = lambda value: {"rank": value, "label": "OK", "good": [], "bad": []}
    return {"symbol": symbol, "verdict": verdict, "code": "OK" if verdict == "BUY" else "NOT_BEST",
            "careful": careful, "rank": rank, "price": price,
            "pillars": {"company": pillar(60.0), "price": pillar(55.0), "trend": pillar(70.0)}}


def scan(day, stocks, finished=None, complete=True):
    return {"schema": 3, "rules": rules.name(), "complete": complete, "price_date": day,
            "finished_at": finished or f"{day}T20:00:00+05:30", "stocks": stocks}


class World(Sandbox):
    """A made-up market where every weekday is a trading day."""

    def setUp(self):
        super().setUp()
        self.closes = pd.DataFrame()
        self.fund = pd.Series(dtype=float)
        self.jumps = {}
        self.give_prices()

    def give_prices(self):
        self.asked_for_prices = 0

        def panel(field="close", days=260, adjusted=True):
            self.assertEqual((field, adjusted), ("close", True), "only split-adjusted closes are fair")
            self.asked_for_prices += 1
            return self.closes.iloc[-days:].copy()

        self.use("prices", panel=panel, fund=lambda days=800: self.fund.iloc[-days:].copy(),
                 jumps=lambda symbol: self.jumps.get(symbol, []), JUMP_UP_PCT=45.0)
        self.use("nse_calendar", is_trading_day=lambda d: d.weekday() < 5)

    def market(self, start, sessions, **daily_change):
        """Prices that move by a fixed percentage a day, starting at 100."""
        days = pd.bdate_range(start, periods=sessions)
        steps = np.arange(sessions)
        self.fund = pd.Series(100 * (1 + daily_change.pop("fund", 0) / 100) ** steps, index=days)
        self.closes = pd.DataFrame({s: 100 * (1 + c / 100) ** steps for s, c in daily_change.items()}, index=days)
        return days


class Saving(World):
    def test_a_complete_scan_is_saved_with_every_answer(self):
        self.assertEqual(track.log(scan("2026-12-24", [stock("AAA", "BUY", 97.1), stock("BBB", careful=True)])), 2)
        saved = track.calls()
        self.assertEqual(saved["symbol"].tolist(), ["AAA", "BBB"])
        self.assertEqual(saved["verdict"].tolist(), ["BUY", "DON'T BUY"])
        self.assertEqual(saved["careful"].tolist(), [False, True])
        ranks = saved.loc[0, ["rank", "company_rank", "price_rank", "trend_rank"]].tolist()
        self.assertEqual(ranks, [97.1, 60, 55, 70])

    def test_an_unfinished_scan_is_not_saved(self):
        self.assertEqual(track.log(scan("2026-12-24", [stock("AAA")], complete=False)), 0)
        self.assertTrue(track.calls().empty)

    def test_one_price_date_is_never_saved_twice(self):
        track.log(scan("2026-12-24", [stock("AAA", "BUY")]))
        self.assertEqual(track.log(scan("2026-12-24", [stock("AAA")], finished="2026-12-27T21:00:00+05:30")), 0)
        self.assertEqual(track.calls()["verdict"].tolist(), ["BUY"])

    def test_scans_closer_than_five_sessions_are_not_saved(self):
        track.log(scan("2026-12-07", [stock("AAA")]))
        self.assertEqual(track.log(scan("2026-12-11", [stock("AAA")])), 0)          # 4 sessions later
        self.assertEqual(track.log(scan("2026-12-14", [stock("AAA")])), 1)          # 5 sessions later
        self.assertEqual(track.log(scan("2026-12-01", [stock("AAA")])), 0)          # older prices again

    def test_a_missing_number_stays_missing(self):
        unknown = stock("AAA", rank=None, price=None)
        unknown["pillars"] = {}
        track.log(scan("2026-12-24", [unknown]))
        row = track.calls().iloc[0]
        self.assertTrue(pd.isna(row["rank"]) and pd.isna(row["company_rank"]) and pd.isna(row["price"]))

    def test_a_cut_off_save_does_not_take_the_next_one_with_it(self):
        track.log(scan("2026-12-07", [stock("AAA")]))
        with open(paths.track("calls.jsonl"), "a", encoding="utf-8") as f:
            f.write('{"price_date": "2026-12-14", "calls": [["AAA", "BU')
        self.assertEqual(track.log(scan("2026-12-14", [stock("BBB")])), 1)
        self.assertEqual(track.calls()["symbol"].tolist(), ["AAA", "BBB"])

    def test_a_changed_rule_starts_its_record_from_zero(self):
        self.market("2026-01-01", 200, AAA=1, BBB=0)
        track.log(scan("2026-01-05", [stock("AAA", "BUY"), stock("BBB")]))
        self.assertEqual(track.scoreboard()["buy"]["calls"], 1)
        changed = json.loads(json.dumps(rules.load()))
        changed["buy"]["min_rank"] = 80                                             # same name, other number
        with mock.patch.object(rules, "load", lambda: changed):
            self.assertEqual(track.scoreboard()["buy"]["calls"], 0)
            self.assertEqual(track.calls()["todays_rule"].tolist(), [False, False]) # kept, but not counted
            self.assertEqual(track.log(scan("2026-01-06", [stock("AAA", "BUY")])), 1)


class Checking(World):
    def result(self, rule="buy", sessions=20):
        return next(h for h in track.scoreboard()[rule]["horizons"] if h["sessions"] == sessions)

    def test_no_record_yet_is_said_plainly(self):
        board = track.scoreboard()
        self.assertEqual(board["buy"]["status"], "on trial")
        self.assertIn("No record yet", board["headline"])
        self.assertEqual(self.asked_for_prices, 0)

    def test_calls_that_are_too_young_give_no_result_but_a_date(self):
        self.market("2026-01-01", 30, AAA=1, BBB=0)
        track.log(scan("2026-01-05", [stock("AAA", "BUY"), stock("BBB")]))
        buy = track.scoreboard()["buy"]
        self.assertEqual((buy["calls"], buy["finished"], buy["periods"]), (1, 0, 0))
        self.assertIsNone(buy["gap_average"])
        self.assertIn("not old enough to judge", buy["text"][0])
        self.assertEqual(buy["next_result_on"], "2026-03-03")                       # 40 weekdays after 6 January
        self.assertIn("3 Mar 2026", " ".join(buy["text"]))

    def test_bought_at_the_next_close_with_costs_taken_off(self):
        days = self.market("2026-01-01", 60, AAA=0, BBB=0, fund=0)
        call = days.get_loc("2026-01-05")
        self.closes.iloc[call + 1:, 0] = 200.0                                      # jumps before we could buy
        self.closes.iloc[call + 21:, 0] = 220.0                                     # +10% after we bought
        track.log(scan("2026-01-05", [stock("AAA", "BUY"), stock("BBB")]))
        r = self.result()
        self.assertAlmostEqual(r["result_pct"], 9.5)
        self.assertAlmostEqual(r["average_pct"], 5.0)                               # (10 + 0) / 2, no costs
        self.assertAlmostEqual(r["gap_average"], 4.5)
        self.assertAlmostEqual(r["gap_fund"], 9.5)
        self.assertEqual((r["best"]["symbol"], r["best"]["bought_on"]), ("AAA", "2026-01-06"))

    def test_the_logged_price_is_never_used_so_a_split_is_not_a_loss(self):
        self.market("2026-01-01", 60, AAA=0, BBB=0)
        track.log(scan("2026-01-05", [stock("AAA", "BUY", price=1000.0), stock("BBB")]))  # 1:10 split since then
        self.assertAlmostEqual(self.result()["result_pct"], -0.5)

    def test_a_scan_that_ends_after_the_close_buys_the_day_after(self):
        days = self.market("2026-01-01", 60, AAA=0, BBB=0)
        tuesday = days.get_loc("2026-01-06")
        self.closes.iloc[tuesday + 1:, 0] = 150.0
        track.log(scan("2026-01-05", [stock("AAA", "BUY"), stock("BBB")], finished="2026-01-06T15:45:00+05:30"))
        self.assertAlmostEqual(self.result()["result_pct"], -0.5)                   # Tuesday's close was already gone

    def test_a_wrong_clock_cannot_buy_at_the_price_the_verdict_was_based_on(self):
        days = self.market("2026-01-01", 60, AAA=0, BBB=0)
        self.closes.loc[days > "2026-01-05", "AAA"] = 150.0
        track.log(scan("2026-01-05", [stock("AAA", "BUY"), stock("BBB")], finished="2026-01-05T14:30:00"))
        self.assertAlmostEqual(self.result()["result_pct"], -0.5)

    def test_a_stock_that_does_not_trade_on_the_buying_day_is_bought_when_it_does(self):
        days = self.market("2026-01-01", 60, AAA=0, BBB=0)
        self.closes.loc[days[3:5], "AAA"] = np.nan                                  # no trades on 6 and 7 January
        self.closes.loc[days[10]:, "AAA"] = 110.0
        track.log(scan("2026-01-05", [stock("AAA", "BUY"), stock("BBB")]))
        self.assertAlmostEqual(self.result()["result_pct"], 9.5)

    def test_a_call_without_any_price_is_counted_not_hidden(self):
        self.market("2026-01-01", 60, AAA=0, BBB=0)
        track.log(scan("2026-01-05", [stock("AAA", "BUY"), stock("GHOST", "BUY"), stock("BBB")]))
        buy = track.scoreboard()["buy"]
        self.assertEqual((buy["finished"], buy["not_checked"]), (1, 1))
        self.assertIn("1 call could not be checked", " ".join(buy["text"]))

    def test_a_scan_older_than_the_saved_prices_is_not_bought_at_a_much_later_price(self):
        track.log(scan("2024-01-05", [stock("AAA", "BUY"), stock("BBB")]))
        self.market("2026-01-01", 60, AAA=1, BBB=0)
        track.log(scan("2026-01-05", [stock("AAA", "BUY"), stock("BBB")]))
        buy = track.scoreboard()["buy"]
        self.assertEqual((buy["scans"], buy["calls"]), (1, 1))
        self.assertIn("1 saved scan is older than the prices", buy["text"][-1])

    def test_without_any_usable_price_the_calls_are_still_counted(self):
        track.log(scan("2024-01-05", [stock("AAA", "BUY"), stock("BBB")]))
        for nothing_useful in (0, 60):                                              # no prices, then only newer ones
            self.market("2026-01-01", nothing_useful, AAA=1, BBB=0)
            buy = track.scoreboard()["buy"]
            self.assertEqual((buy["calls"], buy["finished"], buy["next_result_on"]), (1, 0, None))
            self.assertIn("not on this computer yet", buy["text"][0])

    def test_a_price_reset_is_not_counted_as_a_gain(self):
        days = self.market("2026-01-01", 60, MERGED=0, AAA=0, BBB=0)
        self.closes.loc[days[8]:days[11], "MERGED"] = np.nan                        # not traded for four days, then
        self.closes.loc[days[12]:, "MERGED"] = 940.0                                # ten old shares became one
        track.log(scan("2026-01-05", [stock("MERGED", "BUY"), stock("AAA", "BUY"), stock("BBB")]))
        r = self.result()
        self.assertEqual((r["finished"], r["not_checked"]), (1, 1))
        self.assertAlmostEqual(r["average_pct"], 0.0)

    def test_a_sudden_drop_nobody_explains_is_kept_as_a_loss_but_pointed_out(self):
        days = self.market("2026-01-01", 60, AAA=0, BBB=0)
        self.closes.loc[days[10]:, "AAA"] = 20.0
        self.jumps = {"AAA": [{"date": f"{days[10]:%Y-%m-%d}", "move_pct": -80.0}]}
        track.log(scan("2026-01-05", [stock("AAA", "BUY"), stock("BBB")]))
        buy = track.scoreboard()["buy"]
        self.assertAlmostEqual(buy["result_pct"], -80.5)
        self.assertIn("fell 80% in one day (15 Jan 2026) and NSE lists no split", " ".join(buy["text"]))

    def test_a_stock_that_stopped_trading_keeps_its_last_price(self):
        days = self.market("2026-01-01", 60, AAA=0, BBB=0, CCC=0)
        self.closes.loc[days[8]:, "AAA"] = 40.0
        self.closes.loc[days[10]:, "AAA"] = np.nan
        track.log(scan("2026-01-05", [stock("AAA", "BUY"), stock("BBB"), stock("CCC")]))
        r = self.result()
        self.assertAlmostEqual(r["result_pct"], -60.5)
        self.assertAlmostEqual(r["average_pct"], -20.0)

    def test_a_renamed_stock_is_followed(self):
        self.market("2026-01-01", 60, NEWNAME=1, BBB=0)
        self.renamed = {"OLDNAME": "NEWNAME"}
        track.log(scan("2026-01-05", [stock("OLDNAME", "BUY"), stock("BBB")]))
        r = self.result()
        self.assertEqual(r["finished"], 1)
        self.assertGreater(r["result_pct"], 20)

    def test_unjudged_stocks_are_not_part_of_the_average(self):
        self.market("2026-01-01", 60, AAA=0, BBB=0, NEWBIE=5)
        track.log(scan("2026-01-05", [stock("AAA", "BUY"), stock("BBB"), stock("NEWBIE", rank=None)]))
        self.assertAlmostEqual(self.result()["average_pct"], 0.0)

    def test_careful_is_right_when_those_stocks_do_worse_and_costs_count_against_it(self):
        days = self.market("2026-01-01", 60, BAD=0, GOOD=0)
        self.closes.loc[days[10]:, "BAD"] = 90.0
        self.closes.loc[days[10]:, "GOOD"] = 110.0
        track.log(scan("2026-01-05", [stock("BAD", careful=True), stock("GOOD")]))
        r = self.result("careful")
        self.assertAlmostEqual(r["result_pct"], -10.0)                              # what those stocks really did
        self.assertAlmostEqual(r["gap_average"], 9.5)
        self.assertAlmostEqual(r["gap_fund"], 9.5)

    def test_without_the_fund_price_half_the_comparison_is_missing_and_nothing_is_claimed(self):
        self.market("2023-01-02", 700, AAA=0.2, BBB=0)
        self.fund = self.fund.iloc[:0]
        for day in self.closes.index[2:-41:5]:
            track.log(scan(f"{day:%Y-%m-%d}", [stock("AAA", "BUY"), stock("BBB")]))
        buy = track.scoreboard()["buy"]
        self.assertIsNone(buy["gap_fund"])
        self.assertIsNone(buy["beat_fund_pct"])
        self.assertGreater(buy["gap_average"], 0)
        self.assertEqual(buy["status"], "on trial")
        self.assertIn("could not be loaded", buy["text"][-1])

    def test_a_result_waits_for_the_fund_price_of_that_day(self):
        self.market("2026-01-01", 24, AAA=1, BBB=0, fund=1)
        track.log(scan("2026-01-05", [stock("AAA", "BUY"), stock("BBB")]))          # checked on the last session
        self.fund = self.fund.iloc[:-1]
        self.assertIsNone(self.result()["gap_fund"])

    def test_the_answer_can_be_saved_as_json(self):
        self.market("2026-01-01", 200, AAA=0.2, BBB=0, fund=0.1)
        track.log(scan("2026-01-05", [stock("AAA", "BUY"), stock("BBB", careful=True)]))
        json.dumps(track.scoreboard(), allow_nan=False)


class Judging(World):
    """The status may only change after enough separate periods."""

    def run_for(self, periods, **daily_change):
        sessions = 40 * periods + 5
        days = self.market("2023-01-02", sessions, **daily_change)
        for day in days[2:sessions - 2:5]:
            track.log(scan(f"{day:%Y-%m-%d}", [stock("AAA", "BUY"), stock("BBB"), stock("CCC")]))
        return track.scoreboard()["buy"]

    def test_weekly_scans_that_share_days_are_one_period(self):
        buy = self.run_for(2, AAA=0.2, BBB=0, CCC=0, fund=0)
        self.assertEqual(buy["periods"], 2)
        self.assertGreater(buy["scans"], 8)
        self.assertIn("On trial: 2 separate 2-month periods finished", buy["text"][0])
        self.assertIn("too few periods to tell skill from luck", buy["text"][-1])

    def test_ahead_of_both_is_only_working_after_twelve_periods(self):
        self.assertEqual(self.run_for(11, AAA=0.2, BBB=0, CCC=0, fund=0.05)["status"], "on trial")
        buy = self.run_for(12, AAA=0.2, BBB=0, CCC=0, fund=0.05)
        self.assertEqual((buy["periods"], buy["status"]), (12, "working"))
        self.assertIn("Working so far", buy["text"][0])

    def test_behind_both_is_not_working_after_six_periods(self):
        self.assertEqual(self.run_for(5, AAA=-0.1, BBB=0, CCC=0, fund=0.05)["status"], "on trial")
        buy = self.run_for(6, AAA=-0.1, BBB=0, CCC=0, fund=0.05)
        self.assertEqual(buy["status"], "not working")
        self.assertIn("index fund would have been the better choice", buy["text"][0])

    def test_beating_only_the_average_stock_is_not_enough(self):
        buy = self.run_for(13, AAA=0.05, BBB=0, CCC=0, fund=0.2)
        self.assertGreater(buy["gap_average"], 0)
        self.assertLess(buy["gap_fund"], 0)
        self.assertEqual(buy["status"], "on trial")
        self.assertIn("not beaten both", buy["text"][0])

    def test_a_small_lead_with_big_swings_is_called_possible_luck(self):
        days = pd.bdate_range("2023-01-02", periods=40 * 12 + 5)
        swings = np.where((np.arange(len(days)) // 40) % 2, 0.5, -0.45) / 100
        self.closes = pd.DataFrame({"AAA": 100 * np.cumprod(1 + swings), "BBB": 100.0, "CCC": 100.0}, index=days)
        self.fund = pd.Series(100.0, index=days)
        for day in days[2:-2:40]:
            track.log(scan(f"{day:%Y-%m-%d}", [stock("AAA", "BUY"), stock("BBB"), stock("CCC")]))
        buy = track.scoreboard()["buy"]
        self.assertTrue(buy["could_be_luck"])
        self.assertIn("luck", buy["text"][-1])

    def test_one_lucky_month_with_many_scans_cannot_decide_alone(self):
        days = self.market("2023-01-02", 600, AAA=0, BBB=0, CCC=0, fund=0)
        self.closes.loc[days[41]:, "AAA"] = 130.0                                   # +30% once, seen by eight scans
        self.closes["AAA"] *= 0.9985 ** np.maximum(np.arange(600) - 45, 0)          # then a slow loss
        for i in [*range(2, 40, 5), *range(50, 555, 41)]:                           # eight scans, then one per period
            track.log(scan(f"{days[i]:%Y-%m-%d}", [stock("AAA", "BUY"), stock("BBB"), stock("CCC")]))
        buy = track.scoreboard()["buy"]
        self.assertGreaterEqual(buy["periods"], 12)
        self.assertGreater(buy["gap_fund"], 0)                                      # the plain average looks good
        self.assertLess(np.mean([p["gap_fund"] for p in buy["by_period"]]), 0)      # but most periods lost
        self.assertEqual(buy["status"], "on trial")

    def test_a_result_that_turns_around_with_the_waiting_time_says_so(self):
        days = self.market("2026-01-01", 80, AAA=0, BBB=0, fund=0)
        self.closes.loc[days[30]:, "AAA"] = 110.0
        self.closes.loc[days[55]:, "AAA"] = 80.0
        track.log(scan("2026-01-05", [stock("AAA", "BUY"), stock("BBB")]))
        said = " ".join(track.scoreboard()["buy"]["text"])
        self.assertIn("Against the fund the answer depends on how long you wait: it lost 0.5 points after 20, "
                      "gained 9.5 points after 40 and lost 20.5 points after 60 trading days.", said)

    def test_the_averages_are_the_averages_of_the_rows_shown(self):
        buy = self.run_for(3, AAA=0.2, BBB=0.1, CCC=-0.1, fund=0.05)
        for key in ("result_pct", "average_pct", "fund_pct", "gap_average", "gap_fund"):
            self.assertAlmostEqual(buy[key], np.mean([c[key] for c in buy["checks"]]))


class Replay(OldMarket, World):
    def setUp(self):
        super().setUp()
        self.fund = pd.Series(100 * 1.0003 ** np.arange(len(self.days)), index=self.days)

    def test_it_is_labelled_and_never_mixed_with_the_real_record(self):
        self.save_scans(("2026-08-12T18:43:28", self.STOCKS))
        result = track.replay()
        self.assertTrue(result["ready"])
        self.assertEqual(result["label"], "Replay: a practice run on old scans")
        self.assertEqual((result["buy"]["status"], result["careful"]["status"]), ("practice run", "practice run"))
        self.assertIn("not StockBot's record", result["text"][0])
        self.assertEqual(track.scoreboard()["buy"]["calls"], 0)
        self.assertTrue(track.calls().empty)

    def test_overlapping_scans_count_as_few_periods_and_both_comparisons_are_shown(self):
        self.save_scans(("2026-08-12T18:43:28", self.STOCKS), ("2026-08-30T14:34:03", self.STOCKS))
        result = track.replay()
        self.assertEqual(result["scans"], ["2026-08-12", "2026-08-28"])
        self.assertEqual((result["buy"]["scans"], result["buy"]["periods"]), (2, 1))
        said = " ".join(result["text"])
        self.assertIn("only 1 separate period", said)
        self.assertIn("the average stock", said)
        self.assertIn("a Nifty 50 index fund", said)

    def test_the_printed_report_shows_the_record_and_the_replay_apart(self):
        self.save_scans(("2026-08-12T18:43:28", self.STOCKS))
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            track.main()
        record, replay = printed.getvalue().split("REPLAY: A PRACTICE RUN ON OLD SCANS")
        self.assertIn("No record yet", record)
        self.assertIn("It paid off on", replay)
        self.assertIn("2026-08-13", replay)                                         # bought the day after the scan

    def test_a_finished_replay_is_kept_and_made_again_when_the_rule_changes(self):
        self.save_scans(("2026-08-12T18:43:28", self.STOCKS))
        first = track.replay()
        self.assertTrue(first["final"])
        asked = self.asked_for_prices
        self.assertEqual(track.replay(), first)
        self.assertEqual(self.asked_for_prices, asked)
        changed = json.loads(json.dumps(rules.load()))
        changed["careful"]["company_at_or_below"] = 10
        with mock.patch.object(rules, "load", lambda: changed):
            track.replay()
        self.assertEqual(self.asked_for_prices, asked + 1)

    def test_an_unfinished_replay_is_made_again_every_time(self):
        self.save_scans(("2026-08-12T18:43:28", self.STOCKS), ("2026-12-01T18:00:00", self.STOCKS))
        self.assertFalse(track.replay()["final"])                                   # the second scan is too young
        asked = self.asked_for_prices
        track.replay()
        self.assertEqual(self.asked_for_prices, asked + 1)

    def test_without_prices_it_says_so_and_saves_nothing(self):
        self.save_scans(("2026-08-12T18:43:28", self.STOCKS))
        self.closes = pd.DataFrame()
        result = track.replay()
        self.assertFalse(result["ready"])
        self.assertIn("not downloaded yet", result["text"][0])
        self.assertFalse(os.path.exists(paths.track("replay.json")))

    def test_a_damaged_saved_replay_is_made_again(self):
        self.save_scans(("2026-08-12T18:43:28", self.STOCKS))
        track.replay()
        paths.write_json(paths.track("replay.json"), {"key": track.replay()["key"], "final": True})
        self.assertTrue(track.replay()["ready"])

    def test_without_old_scans_it_says_so(self):
        self.assertIn("no old scans", track.replay()["text"][0])


if __name__ == "__main__":
    unittest.main()
