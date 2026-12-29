"""One update from start to finish, with every website replaced by a stand-in."""

import contextlib
import sys
import tempfile
import threading
import types
import unittest
from datetime import date
from unittest import mock

import numpy as np
import pandas as pd

from core import paths, rules, scan
from core.net import Blocked, Unavailable

DAYS = pd.bdate_range(end="2026-12-24", periods=280)
COUNT = 60


class World:
    """A small market of 60 ordinary companies that answers like the real modules."""

    def __init__(self):
        self.symbols = [f"S{i:02d}" for i in range(COUNT)]
        self.listed = {s: {"symbol": s, "name": f"{s} Limited", "series": "EQ", "isin": f"INE{i:03d}", "listed_on": "2010-01-01",
                           "active": True, "nifty500": i < 30, "industry": None, "good": i / COUNT} for i, s in enumerate(self.symbols)}
        self.known = set()                 # companies whose facts were read
        self.can_read = COUNT
        self.owned, self.saved, self.asked, self.logged = [], [], [], []
        steps = np.arange(len(DAYS))[:, None]
        wiggle = 0.01 * np.sin(steps * 1.7)
        self.close = pd.DataFrame(100 * np.exp(steps * (np.arange(COUNT) - 20) / 60000 + wiggle), index=DAYS, columns=self.symbols)

    # what the modules offer
    def panel(self, field="close", days=260, adjusted=True):
        return {"volume": self.close * 0 + 1000, "turnover": self.close * 0 + 9.0}.get(field, self.close).tail(days)

    def refresh_facts(self, symbols, max_age_days=7, progress=None, stop=None):
        self.asked = list(symbols)
        for i, s in enumerate(symbols):
            if stop is not None and stop.is_set() or i >= self.can_read:
                return {"blocked": i >= self.can_read, "failed": list(symbols[i:])}
            self.known.add(s)
            if progress:
                progress(i + 1, len(symbols), f"Reading company facts: {s}")
        return {"blocked": False, "failed": []}

    def get_many(self, symbols):
        out = {}
        for s in symbols:
            if s in self.known:
                good = self.listed[s]["good"]
                out[s] = {"symbol": s, "fetched_at": "2026-12-27T10:00:00+05:30", "completeness": 95, "missing": [], "notes": [], "figures_to": "2026-09-30",
                          "fields": {"name": f"{s} Limited", "sector": "Industrials", "industry": "Specialty Industrial Machinery", "pe": 40 - 30 * good, "pb": 6 - 5 * good,
                                     "ev_ebitda": 25 - 18 * good, "peg": 2 - good, "roe": 0.05 + 0.25 * good, "profit_margin": 0.02 + 0.2 * good,
                                     "revenue_growth": 0.3 * good, "earnings_growth": 0.4 * good, "debt_equity": 150 - 140 * good,
                                     "current_ratio": 1 + good, "free_cash_flow": 1e9 * good, "total_revenue": 1e10, "eps": 5.0, "shares": 5e8, "market_cap": 5e10}}
        return out

    def modules(self):
        ok = lambda *a, **k: {}
        def asked(symbols, progress=None, stop=None, **k):
            for i in range(len(symbols) if progress else 0):
                progress(i + 1, len(symbols))
            return {}
        return {
            "universe": dict(refresh=lambda *a: {"count": COUNT, "renamed": [["OLD", "S01"]]}, all_stocks=lambda: self.listed, scan_list=lambda: list(self.symbols),
                             resolve=lambda s: s, get=self.listed.get, added_since=lambda day: [{"symbol": "S05"}] if day <= "2026-12-20" else []),
            "surveillance": dict(refresh=ok, flags=lambda s: [], checked_at=lambda: "2026-12-27"),
            "nse_calendar": dict(refresh=ok, last_session=lambda now=None: date(2026, 12, 24)),
            "nse_announcements": dict(refresh=ok, serious=lambda s: []),
            "nse_daily": dict(catch_up=ok),
            "prices": dict(panel=self.panel, last_date=lambda: "2026-12-24", index=lambda name, days: pd.Series([100.0, 99.0], index=DAYS[-2:]),
                           latest=lambda: pd.DataFrame({"turnover_cr": 9.0 + np.arange(COUNT)}, index=self.symbols)),
            "fundamentals": dict(refresh=self.refresh_facts, refresh_years=asked, fill_gaps=asked, refresh_pledges=asked, get_many=self.get_many,
                                 get=lambda s: self.get_many([s]).get(s), pledge=lambda s: {"pledged_pct": 0.0, "promoter_change": 0.0},
                                 years=lambda s: [{"year": y, "profit": 1e9, "op_cash": 1e9} for y in (2023, 2024, 2025, 2026)]),
            "bank_quality": dict(refresh=ok, get=lambda s: None),
            "holdings": dict(lots=lambda *a, **k: [{"symbol": s} for s in self.owned], saved=lambda: self.saved),
            "track": dict(log=lambda s: self.logged.append(s["price_date"])),
        }

    @contextlib.contextmanager
    def running(self, **changes):
        import core
        fakes = {f"core.{name}": types.SimpleNamespace(**attrs) for name, attrs in self.modules().items()}
        for spot, value in changes.items():
            module, _, attr = spot.partition("__")
            setattr(fakes[f"core.{module}"], attr, value)
        with mock.patch.dict(sys.modules, fakes):
            before = {n: getattr(core, n.split(".")[1], None) for n in fakes}
            for name, fake in fakes.items():
                setattr(core, name.split(".")[1], fake)
            try:
                yield
            finally:
                for name, module in before.items():
                    if module is None:
                        delattr(core, name.split(".")[1])
                    else:
                        setattr(core, name.split(".")[1], module)


class ScanCase(unittest.TestCase):
    def setUp(self):
        paths.set_data_root(tempfile.mkdtemp())
        self.world = World()


class AFullUpdate(ScanCase):
    def test_every_stock_gets_an_answer_and_the_scan_is_kept(self):
        with self.world.running():
            made = scan.run()
        self.assertTrue(made["complete"])
        self.assertEqual((made["price_date"], made["rules"], made["coverage"]["judged"]), ("2026-12-24", rules.name(), COUNT))
        self.assertEqual({r["verdict"] for r in made["stocks"]}, {"BUY", "DON'T BUY"})
        self.assertEqual(scan.latest()["finished_at"], made["finished_at"])
        self.assertEqual(scan.stocks()["S59"]["verdict"], "BUY")
        self.assertEqual(self.world.logged, ["2026-12-24"])
        self.assertEqual(scan.stocks()["S10"]["industry"], "Specialty industrial machinery")
        self.assertIn("fell 1.0%", made["market"]["text"])

    def test_owned_stocks_come_first_and_are_checked_even_when_nse_restricts_them(self):
        self.world.owned = ["S40"]
        self.world.listed["RESTRICTED"] = {**self.world.listed["S01"], "symbol": "RESTRICTED", "series": "BZ", "nifty500": False}
        self.world.saved = ["RESTRICTED", "GONEFROMLIST"]
        with self.world.running():
            scan.run()
        self.assertEqual(set(self.world.asked[:2]), {"S40", "RESTRICTED"})
        self.assertEqual(self.world.asked[2], "S29")    # then the Nifty 500, the most traded first
        self.assertIn("RESTRICTED", scan.stocks())

    def test_new_and_renamed_stocks_are_told(self):
        with self.world.running():
            scan.run()
            paths.write_json(paths.data("last_scan.json"), {**scan.latest(), "price_date": "2026-12-18"})
            made = scan.run()
        self.assertEqual(made["universe"], {"added": ["S05"], "renamed": [["OLD", "S01"]], "removed": []})

    def test_the_progress_bar_only_moves_forward_and_ends_with_a_sentence(self):
        seen = []
        with self.world.running():
            scan.run(progress=lambda state: seen.append(dict(state)))
        shares = [s["pct"] for s in seen]
        self.assertEqual(shares, sorted(shares))
        self.assertEqual((seen[-1]["running"], seen[-1]["ok"], seen[-1]["pct"]), (False, True, 100))
        self.assertRegex(seen[-1]["message"], r"^Up to date\. 60 stocks checked, \d+ say BUY\.$")
        self.assertEqual(scan.progress_now()["message"], seen[-1]["message"])


    def test_slow_questions_are_only_asked_where_they_can_change_the_answer(self):
        self.world.owned = ["S03"]
        pledges = mock.Mock(return_value={})
        with self.world.running(fundamentals__refresh_pledges=pledges):
            made = scan.run()
        buys = {r["symbol"] for r in made["stocks"] if r["verdict"] == "BUY"}
        self.assertEqual(set(pledges.call_args.args[0]), buys | {"S03"})


class WhenItGoesWrong(ScanCase):
    def test_being_blocked_halfway_says_so_and_keeps_the_good_scan(self):
        with self.world.running():
            good = scan.run()
            self.world.known.clear()
            self.world.can_read = 20
            made = scan.run()
        self.assertFalse(made["complete"])
        self.assertIn("33% of the stocks, because Yahoo limited the requests", made["coverage"]["note"])
        self.assertEqual(scan.latest()["finished_at"], good["finished_at"])
        self.assertIn("the last full check", scan.progress_now()["message"])
        self.assertEqual(len(self.world.logged), 1)      # an incomplete scan never enters the record

    def test_a_first_update_that_is_incomplete_is_still_shown(self):
        self.world.can_read = 20
        with self.world.running():
            scan.run()
        self.assertFalse(scan.latest()["complete"])
        self.assertIsNone(scan.stocks()["S59"]["facts_date"])
        self.assertEqual(scan.stocks()["S59"]["code"], "NO_DATA")    # unknown, not bad

    def test_the_next_update_carries_on_and_completes_it(self):
        self.world.can_read = 20
        with self.world.running():
            scan.run()
            self.world.can_read = COUNT
            scan.run()
        self.assertTrue(scan.latest()["complete"])

    def test_stopping_downloads_nothing_more_and_still_answers(self):
        stop = threading.Event()
        def after_a_few(state):
            if state["step"].startswith("Reading company facts") and state["done"] > 10:
                stop.set()
        years = mock.Mock(return_value={})
        with self.world.running(fundamentals__refresh_years=years), mock.patch.object(scan._Progress, "_show", lambda self, state, force=False: self.tell(state)):
            made = scan.run(progress=after_a_few, stop=stop)
        self.assertLess(len(self.world.known), 15)
        years.assert_not_called()
        self.assertIn("before it was stopped", made["coverage"]["note"])

    def test_a_list_that_fails_is_told_and_does_not_stop_the_update(self):
        with self.world.running(nse_announcements__refresh=mock.Mock(side_effect=Blocked("NSE refused the announcements.")),
                                surveillance__refresh=lambda *a: {"note": "The watch lists are from yesterday."}):
            made = scan.run()
        self.assertTrue(made["complete"])
        self.assertEqual(made["coverage"]["note"], "The watch lists are from yesterday. NSE refused the announcements.")

    def test_no_internet_at_all_is_one_clear_sentence(self):
        with self.world.running(prices__last_date=lambda: None), self.assertRaises(Unavailable):
            scan.run()
        self.assertEqual(scan.progress_now()["message"], "No share prices could be downloaded. Check your internet and try again.")
        self.assertFalse(scan.progress_now()["running"])

    def test_two_updates_cannot_run_at_once(self):
        with self.world.running(), paths.only_one("scan"), self.assertRaises(paths.AlreadyRunning):
            scan.run()

    def test_an_update_that_died_is_not_shown_as_running(self):
        paths.write_json(paths.run("progress.json"), {"running": True, "step": "x", "done": 1, "total": 9, "pct": 5, "seconds_left": 9,
                                                      "message": None, "ok": None, "started_at": None, "finished_at": None})
        self.assertEqual((scan.progress_now()["running"], scan.progress_now()["ok"]), (False, False))

    def test_the_old_file_format_and_a_damaged_file_count_as_no_scan(self):
        for text in ('[{"ticker": "TCS.NS"}]', '{"schema": 3, "stocks": ['):
            with open(paths.data("last_scan.json"), "w") as f:
                f.write(text)
            self.assertIsNone(scan.latest())
            self.assertEqual(scan.stocks(), {})


class OneStock(ScanCase):
    def test_it_is_compared_with_everyone_and_put_into_the_scan(self):
        with self.world.running():
            scan.run()
            before = scan.latest()
            answer = scan.one("s59.ns")
        self.assertEqual((answer["symbol"], answer["verdict"]), ("S59", "BUY"))
        self.assertEqual(len(scan.latest()["stocks"]), COUNT)
        self.assertEqual(scan.latest()["finished_at"], before["finished_at"])

    def test_unknown_stock_and_unreadable_facts(self):
        with self.world.running():
            with self.assertRaises(LookupError):
                scan.one("NOSUCH")
            self.world.can_read = 0
            with self.assertRaises(Unavailable):
                scan.one("S01")


class IsItTime(ScanCase):
    def test_due_until_the_newest_session_is_in(self):
        with self.world.running():
            self.assertTrue(scan.is_due())
            scan.run()
            self.assertFalse(scan.is_due())
        with self.world.running(nse_calendar__last_session=lambda now=None: date(2026, 12, 28)):
            self.assertTrue(scan.is_due())


if __name__ == "__main__":
    unittest.main()
