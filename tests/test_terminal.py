"""StockBot in the Terminal: what is printed, what is asked, and what happens when things go wrong.

The other modules are replaced by small stand-ins, so nothing here uses the internet.
"""

import contextlib
import io
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from datetime import date, datetime
from unittest import mock

import pandas as pd
from rich.cells import cell_len
from rich.console import Console

import core
import main
import web
from core import net, paths
from dashboard import display

TODAY = datetime(2026, 12, 27, 14, 0, tzinfo=paths.IST)      # a Sunday; NSE was last open on Thursday the 24th


def stock(symbol="GOODCO", name="Good Company Limited", **changes):
    return {
        "symbol": symbol, "name": name, "sector": "Industrials", "industry": "Machines", "size": "Medium", "selling": "Easy",
        "price": 350.5, "price_date": "2026-12-24", "change_1d": -1.53, "facts_date": "2026-12-20",
        "verdict": "BUY", "code": "OK", "rank": 97.0, "headline": "A strong company at a fair price, and it is rising.",
        "pillars": {"company": {"rank": 86.2, "label": "Strong", "good": ["Sales grew 22% in a year. That is fast."]},
                    "price": {"rank": 64.0, "label": "Fair", "good": ["You pay ₹15 for each ₹1 of yearly profit. That is cheap."]},
                    "trend": {"rank": 91.0, "label": "Rising"}},
        "why": ["Almost no debt"], "risks": ["Fell 31% at one point in the last year"], "blockers": [],
        "flip": "its price starts falling", **changes}


def dont_buy(symbol, name, **changes):
    return stock(symbol, name, **{"verdict": "DON'T BUY", "code": "WEAK", "rank": 12.0, "headline": "The company is weak.",
                                  "blockers": [{"code": "WEAK", "text": "Weaker than 90% of similar companies"}], **changes})


def scan_of(stocks, **changes):
    return {"schema": 3, "price_date": "2026-12-24", "complete": True, "finished_at": "2026-12-24T20:00:00+05:30",
            "coverage": {"listed": 2663, "judged": 2300, "no_answer": [], "note": None},
            "universe": {"added": [], "renamed": [], "removed": []}, "stocks": stocks, **changes}


def owned(symbol, name, answer, headline="It is fine.", **changes):
    return {"symbol": symbol, "name": name, "qty": 10, "avg_price": 100.0, "price": 104.0, "invested": 1000.0, "value": 1040.0,
            "gain": 40.0, "gain_pct": 4.0, "days_held": 60, "price_is_old": False,
            "answer": {"answer": answer, "headline": headline, "why": ["A reason"], "sell_if": ["The company gets weak"],
                       "urgent": False}, **changes}


class Case(unittest.TestCase):
    """Every core module is a stand-in with quiet, sensible answers. A test changes what it needs."""

    def setUp(self):
        folder, before = tempfile.mkdtemp(), paths.data()
        paths.set_data_root(folder)
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        self.addCleanup(paths.set_data_root, before)
        self.patch(paths, "now_ist", lambda: TODAY)

        self.latest = scan_of([stock()])
        self.due = False
        self.positions, self.saved, self.lots = [], [], []
        self.opened, self.bought, self.sold = [], [], []
        self.listed = {}
        for symbol, name in (("GOODCO", "Good Company Limited"), ("TCS", "Tata Consultancy Services Limited"),
                             ("TATASTEEL", "Tata Steel Limited"), ("TATAPOWER", "Tata Power Company Limited"),
                             ("INFY", "Infosys Limited"), ("M&M", "Mahindra & Mahindra Limited")):
            self.listed[symbol] = {"symbol": symbol, "name": name, "listed_on": "2004-08-25", "active": True}
        self.runs = 0
        self.run_scan = self.finished_scan
        prices = pd.DataFrame({"TCS": [2880.0], "TATASTEEL": [139.0]}, index=pd.DatetimeIndex(["2026-12-24"]))

        self.stand_in("scan", latest=lambda: self.latest, is_due=lambda: self.due, run=self._run, one=self.check_one,
                      stocks=lambda: {s["symbol"]: s for s in (self.latest or {"stocks": []})["stocks"]},
                      progress_now=lambda: {"running": False, "ok": True, "message": "Up to date."})
        self.stand_in("my_stocks", overview=self.overview)
        self.stand_in("universe", get=lambda s: self.listed.get(paths.bare(s)), all_stocks=lambda: self.listed,
                      search=self.search, recent_listings=lambda days=180: [], refresh=lambda: {"note": None},
                      former_names=lambda s: [], resolve=lambda s: {"TISCO": "TATASTEEL"}.get(s, s))
        self.stand_in("holdings", lots=lambda s=None: [x for x in self.lots if s in (None, x["symbol"])],
                      saved=lambda: self.saved, save=self.saved.append, buy=self.buy, sell=self.sell)
        self.stand_in("prices", last_date=lambda: "2026-12-24", live=lambda symbols: {},
                      # "Adjusted" prices are half of what was printed, as after a 1:1 bonus.
                      panel=lambda field, days, adjusted: prices * (1.0 if field == "low" else 1.02) / (2 if adjusted else 1))
        self.stand_in("nse_calendar", is_trading_day=lambda d: d.weekday() < 5 and d != date(2026, 12, 25))
        self.stand_in("track", scoreboard=lambda: {"buy": {"finished": 0, "text": ["On trial: 41 BUY calls so far, and none is old enough to judge."]}})
        self.stand_in("money_profile", load=lambda: None)
        self.stand_in("portfolio", suggest_amount=lambda stock, profile, positions: {
            "shares": 5, "why": "5 shares would be a careful start.", "warnings": ["You have no emergency fund yet."]})
        self.stand_in("tax", estimate=lambda lots, price, qty, on: {"tax_now": 208.0})
        self.stand_in("server", package=web, serve=lambda open_browser=True, say=print: self.opened.append(open_browser))

    def patch(self, *args, **kw):
        patcher = mock.patch.object(*args, **kw)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def stand_in(self, name, package=core, **parts):
        module = types.ModuleType(f"{package.__name__}.{name}")
        module.__dict__.update(parts)
        self.patch(package, name, module, create=True)
        modules = mock.patch.dict(sys.modules, {module.__name__: module})
        modules.start()
        self.addCleanup(modules.stop)
        return module

    # ── what the stand-ins do ──
    def _run(self, progress=None, stop=None):
        self.runs += 1
        return self.run_scan(progress, stop)

    def finished_scan(self, progress, stop):
        progress({"running": True, "step": "Getting the latest prices", "pct": 10, "seconds_left": 200})
        self.due = False
        return self.latest

    def check_one(self, symbol):
        raise net.Unavailable("Yahoo could not be reached")

    def overview(self, live=True):
        return {"positions": self.positions, "totals": {"invested": 1000, "value": 1040, "gain": 40, "gain_pct": 4.0},
                "week": None, "saved": self.saved, "sales": [], "live_at": None, "live_source": None}

    def search(self, text, limit=12):
        def words(text):
            return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()
        return [s for s in self.listed.values() if words(text) in words(s["name"]) or words(text) in words(s["symbol"])][:limit]

    def buy(self, symbol, qty, price, on, note="", charges=0.0, snapshot=None):
        self.bought.append((symbol, qty, price, on, snapshot))
        return {"id": "1"}

    def sell(self, symbol, qty, price, on, reason="", charges=0.0):
        if qty > sum(lot["qty"] for lot in self.lots if lot["symbol"] == symbol):
            raise ValueError("You own 5 shares, so you can't sell 50.")
        self.sold.append((symbol, qty, price, on))
        return [{"gain": 1000.0}]

    # ── running it ──
    def stockbot(self, *typed, keyboard=True, lines=(), keys=(), width=80):
        """Run a command. Returns the exit code and the text on the screen."""
        lines, keys = iter(lines), iter(keys)

        def line(prompt):
            typed = next(lines, EOFError)
            if not isinstance(typed, str):
                raise typed
            return typed
        console = Console(record=True, width=width, file=io.StringIO(), highlight=False)
        code = main.main(list(typed), main.Talk(console, keyboard, line, lambda: next(keys, None)))
        return code, console.export_text()

    def assertFits(self, text, width=80):
        for line in text.splitlines():
            self.assertLessEqual(cell_len(line), width, line)

    def assertOrder(self, text, *parts):
        at = 0
        for part in parts:
            found = text.find(part, at)
            self.assertNotEqual(found, -1, f"{part!r} is missing or comes too early in\n{text}")
            at = found + len(part)


class NormalRun(Case):
    def test_shows_the_result_and_opens_the_page(self):
        code, text = self.stockbot()
        self.assertEqual(code, 0)
        self.assertEqual(self.runs, 0, "nothing newer, so nothing to update")
        self.assertIn("Up to date. Prices of 24 Dec 2026, 2,300 stocks checked.", text)
        self.assertRegex(text, r"Good Company +GOODCO +₹350\.50 Medium")
        self.assertIn("Sales grew 22% in a year. You pay ₹15 for each ₹1 of yearly profit.", text)
        self.assertEqual(self.opened, [True])

    def test_every_pick_has_its_own_reason(self):
        self.latest = scan_of([stock("A", "Company A", pillars={"company": {"good": ["It has no debt."]}}),
                               stock("B", "Company B", pillars={"price": {"good": [{"text": "You pay ₹9 for each ₹1 of yearly profit."}]}}),
                               stock("C", "Company C", pillars={}, headline="Only a headline."),
                               stock("D", "Company D", pillars={}, headline=None),
                               stock("E", "Company E", serious=["It did not pay back a loan."], selling="Hard")])
        _, text = self.stockbot()
        flat = " ".join(text.split())
        for words in ("It has no debt.", "You pay ₹9 for each ₹1", "Only a headline.", "Company: Not known.",
                      "Read the warning first. Hard to sell quickly."):
            self.assertIn(words, flat)
        self.assertFits(text)

    def test_a_low_window_gets_less_and_a_high_one_the_worst_risk(self):
        self.latest = scan_of([stock(f"S{i}", f"Company Number {i} Limited") for i in range(9)])
        self.positions = [owned("TCS", "Tata Consultancy Services Limited", "KEEP")]
        for height, risks in ((24, 0), (40, 5)):
            screen = io.StringIO()
            console = Console(file=screen, width=80, height=height, force_terminal=True, highlight=False)
            main.main(["--no-prompt"], main.Talk(console, True))
            text = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", screen.getvalue())
            self.assertEqual(text.count("! Fell 31% at one point in the last year"), risks, text)
            self.assertLess(len(text.splitlines()), height)

    def test_updates_when_nse_has_a_newer_day(self):
        self.due = True
        for typed in ([], ["--all"]):
            with self.subTest(typed=typed):
                self.due, self.runs = True, 0
                _, text = self.stockbot(*typed)
                self.assertEqual(self.runs, 1)
                self.assertIn("Updated. Prices of 24 Dec 2026", text)

    def test_fits_on_one_screen_and_has_none_of_the_old_noise(self):
        self.latest = scan_of([stock(f"S{i}", f"Company Number {i} Limited", rank=95 + i / 100) for i in range(60)])
        self.positions = [owned("TCS", "Tata Consultancy Services Limited", "SELL", "The company was weak in both checks.")]
        _, text = self.stockbot()
        self.assertFits(text)
        self.assertIn("60 stocks pass every check today. The 5 best:", text)
        self.assertEqual(len(re.findall(r"^ +\d Company Number", text, re.M)), 5)
        self.assertOrder(text, "Company Number 59", "Company Number 58")
        for old in ("BUY THESE", "/100", "+-", "budget", "STRONG", "None", "nan"):
            self.assertNotIn(old, text)

    def test_a_stock_to_sell_comes_before_the_picks(self):
        self.positions = [owned("TCS", "Tata Consultancy Services Limited", "KEEP"),
                          owned("INFY", "Infosys Limited", "WATCH", "It has been falling for a while."),
                          owned("TATASTEEL", "Tata Steel Limited", "SELL", "The company was weak in both checks.", gain_pct=-38.2)]
        _, text = self.stockbot()
        self.assertOrder(text, "look at these first", "SELL", "Tata Steel, down 38.2%. The company was weak in both checks.",
                         "WATCH", "Infosys", "BUY", "Good Company")
        self.assertNotIn("Tata Consultancy", text, "a stock that is fine needs no attention")

    def test_every_sell_is_shown_however_many_there_are(self):
        self.positions = ([owned(f"W{i}", f"Watch {i}", "WATCH") for i in range(9)]
                          + [owned(f"S{i}", f"Sell {i}", "SELL") for i in range(7)])
        _, text = self.stockbot()
        for i in range(7):
            self.assertIn(f"Sell {i},", text)
        self.assertIn("and 9 more to watch", text)

    def test_says_so_when_every_owned_stock_is_fine(self):
        self.positions = [owned("TCS", "Tata Consultancy Services Limited", "KEEP")]
        self.assertIn("Nothing to do. 1 stock, it says KEEP.", self.stockbot()[1])

    def test_no_stock_passes(self):
        self.latest = scan_of([stock("NEAR", "Nearly There Limited", verdict="DON'T BUY", code="NOT_BEST", rank=94.0)])
        code, text = self.stockbot()
        self.assertEqual(code, 0)
        self.assertIn("No stock passes every check today. That happens, and waiting costs nothing.", " ".join(text.split()))
        self.assertIn("still DON'T BUY: Nearly There.", text)

    def test_a_pick_that_is_already_owned_is_marked(self):
        self.positions = [owned("GOODCO", "Good Company Limited", "KEEP")]
        self.assertRegex(self.stockbot()[1], r"Good Company  yours")

    def test_hard_to_sell_is_said_next_to_the_pick(self):
        self.latest = scan_of([stock(size="Tiny", selling="Hard")])
        self.assertIn("Hard to sell quickly.", self.stockbot()[1])

    def test_new_companies_are_counted(self):
        core.universe.recent_listings = lambda days=180: [{"symbol": "A", "name": "A", "days_listed": 3},
                                                          {"symbol": "B", "name": "B", "days_listed": 90}]
        self.assertIn("1 company joined in the last month.", self.stockbot()[1])
        self.due, self.latest = True, scan_of([stock()], universe={"added": ["A", "B", "C"]})
        self.assertIn("3 companies joined since the last update.", self.stockbot()[1])

    def test_the_record_is_told_with_its_losses(self):
        core.track.scoreboard = lambda: {"buy": {"finished": 80, "text": [
            "On trial: 2 separate 2-month periods finished, and 12 are needed before this proves anything.",
            "After 40 trading days and costs, BUY picks did 1.2 points worse than the average stock.", "Best: A. Worst: B."]}}
        text = " ".join(self.stockbot()[1].split())
        self.assertIn("BUY picks did 1.2 points worse than the average stock.", text)

    def test_the_record_is_never_left_out(self):
        def broken():
            raise RuntimeError("no calls file")
        core.track.scoreboard = broken
        code, text = self.stockbot()
        self.assertEqual(code, 0)
        self.assertIn("Nobody knows yet if BUY picks do better than a simple index fund.", " ".join(text.split()))

    def test_one_broken_part_does_not_hide_the_rest(self):
        def broken(live=True):
            raise RuntimeError("secret technical words")
        core.my_stocks.overview = broken
        code, text = self.stockbot()
        self.assertEqual(code, 0)
        self.assertIn("Something went wrong while checking My stocks.", text)
        self.assertIn("Good Company", text)
        self.assertNotIn("secret technical words", text)
        with open(paths.run("terminal.log"), encoding="utf-8") as log:
            self.assertIn("secret technical words", log.read())


class Quick(Case):
    """``stockbot-quick`` runs ``--top 100``."""

    def test_does_not_update_and_shows_at_most_15(self):
        self.due = True
        self.latest = scan_of([stock(f"S{i}", f"Company Number {i}", rank=95 + i / 100) for i in range(60)])
        _, text = self.stockbot("--top", "100")
        self.assertEqual(self.runs, 0)
        self.assertIn("NSE has newer prices than these.", text)
        self.assertIn("The 15 best:", text)
        self.assertEqual(len(re.findall(r"^ +\d+ Company Number", text, re.M)), 15)
        self.assertEqual(self.opened, [True])

    def test_an_old_answer_says_how_old_it_is(self):
        self.due, self.latest = True, scan_of([stock()], price_date="2026-09-20")
        text = " ".join(self.stockbot("--top", "100")[1].split())
        self.assertIn("These answers are 98 days old. Prices have moved since.", text)
        self.assertIn("1 stock passed every check on 20 Sep 2026.", text)
        self.assertNotIn("today", text)
        self.latest = scan_of([], price_date="2026-09-20")
        self.assertIn("No stock passed every check on 20 Sep 2026.", self.stockbot("--top", "100")[1])

    def test_an_incomplete_update_is_still_incomplete_later(self):
        note = "StockBot could only check 52% of the stocks because it was stopped."
        self.due, self.latest = True, scan_of([stock()], complete=False, coverage={"judged": 1386, "no_answer": ["X"] * 916, "note": note})
        for typed in (["--top", "100"], ["--ticker", "GOODCO"], ["--mine"]):
            with self.subTest(typed=typed):
                self.positions = [owned("GOODCO", "Good Company Limited", "KEEP")]
                text = " ".join(self.stockbot(*typed)[1].split())
                self.assertIn(note, text)
                self.assertNotIn("NSE has newer prices", text)

    def test_a_number_that_fits_is_a_normal_run(self):
        self.latest = scan_of([stock(f"S{i}", f"Company Number {i}") for i in range(60)])
        for typed in (["--top", "10"], ["--all", "--top", "100"]):
            with self.subTest(typed=typed):
                self.due, self.runs = True, 0
                _, text = self.stockbot(*typed)
                self.assertEqual(self.runs, 1)
                self.assertIn(f"The {min(int(typed[-1]), 15)} best:", text)


class WithoutKeyboard(Case):
    def test_prints_and_ends(self):
        for typed in ([], ["--all"], ["--terminal"], ["--top", "3"], ["--no-page"]):
            with self.subTest(typed=typed):
                code, text = self.stockbot(*typed, keyboard=False)
                self.assertEqual(code, 0)
                self.assertIn("Good Company", text)
        self.assertEqual(self.opened, [], "a page nobody asked for would keep the program running")

    def test_no_prompt_is_the_same_with_a_keyboard(self):
        code, _ = self.stockbot("--no-prompt", lines=["never read"], keys=["b"])
        self.assertEqual(code, 0)
        self.assertEqual(self.opened, [])

    def test_a_failed_update_is_an_error_for_other_programs(self):
        self.due, self.run_scan = True, self.no_internet
        self.assertEqual(self.stockbot("--no-prompt")[0], 1)

    def no_internet(self, progress, stop):
        raise net.Unavailable("No share prices could be downloaded. Check your internet and try again.")

    def test_input_that_is_missing_or_closed(self):
        with mock.patch.object(sys, "stdin", None):
            self.assertFalse(main._has_keyboard())
        closed = io.StringIO()
        closed.close()
        with mock.patch.object(sys, "stdin", closed):
            self.assertFalse(main._has_keyboard())

    def test_questions_end_when_the_input_closes(self):
        code, text = self.stockbot("--buy", "TCS")
        self.assertEqual(code, 1)
        self.assertIn("Nothing was written down.", text)
        self.assertEqual(self.bought, [])

    def test_the_page_opens_without_a_browser_when_asked(self):
        self.stockbot("--no-page")
        self.assertEqual(self.opened, [False])


class Updating(Case):
    """Ctrl+C, no internet, and updates that reached too few companies."""

    def setUp(self):
        super().setUp()
        self.due = True
        self.latest = scan_of([stock()], price_date="2026-12-20")
        self.addCleanup(signal.signal, signal.SIGINT, signal.signal(signal.SIGINT, signal.default_int_handler))
        self.test_is_over = threading.Event()
        self.addCleanup(self.test_is_over.set)

    @staticmethod
    def press_ctrl_c():
        os.kill(os.getpid(), signal.SIGINT)

    def test_ctrl_c_stops_quickly_and_shows_what_is_known(self):
        def slow(progress, stop):
            progress({"running": True, "step": "Reading company facts", "pct": 40, "seconds_left": 600})
            time.sleep(0.3)
            self.press_ctrl_c()
            self.assertTrue(stop.wait(20), "the update was not asked to stop")
            return scan_of([stock()], complete=False, coverage={"judged": 900, "no_answer": ["X"] * 1400, "note": (
                "StockBot could only check 39% of the stocks because it was stopped. "
                "Update again to fill the gaps: it carries on where it stopped.")})
        self.run_scan = slow
        began = time.monotonic()
        code, text = self.stockbot()
        self.assertLess(time.monotonic() - began, 4)
        self.assertEqual(code, 0)
        flat = " ".join(text.split())
        self.assertIn("This update is not complete. StockBot could only check 39% of the stocks because it was stopped.", flat)
        self.assertIn("Last full check. Prices of 20 Dec 2026", flat)
        self.assertIn("Good Company", flat)
        self.assertEqual(self.opened, [], "after Ctrl+C the owner gets the Terminal back")
        self.assertIn("stockbot-quick", flat)

    def test_a_second_ctrl_c_does_not_wait(self):
        def stuck(progress, stop):
            time.sleep(0.2)
            self.press_ctrl_c()
            time.sleep(0.6)
            self.press_ctrl_c()
            self.test_is_over.wait(30)
            return self.latest
        self.run_scan = stuck
        began = time.monotonic()
        code, text = self.stockbot()
        self.assertLess(time.monotonic() - began, 4)
        self.assertEqual(code, 0)
        self.assertIn("You stopped the update. What was read is kept", " ".join(text.split()))
        self.assertIn("Good Company", text)

    def test_an_update_that_was_stopped_late_can_still_be_complete(self):
        def nearly_done(progress, stop):
            time.sleep(0.2)
            self.press_ctrl_c()
            stop.wait(20)
            self.latest, self.due = scan_of([stock()]), False
            return self.latest
        self.run_scan = nearly_done
        code, text = self.stockbot()
        self.assertEqual(code, 0)
        self.assertIn("Updated. Prices of 24 Dec 2026", text)
        self.assertEqual(self.opened, [])

    def test_a_download_that_hangs_does_not_hold_the_window(self):
        """In its own process, because this ends the program for real."""
        program = """if True:
            import os, runpy, signal, sys, time
            from concurrent.futures import ThreadPoolExecutor
            from tests.test_terminal import Case
            case = Case()
            case.setUp()
            case.due = True
            def hangs(progress, stop):
                with ThreadPoolExecutor(1) as pool:      # Python waits for these before it ends
                    pool.submit(time.sleep, 60)
                    for _ in range(2):
                        time.sleep(0.4)
                        os.kill(os.getpid(), signal.SIGINT)
            case.run_scan = hangs
            sys.argv = ["main.py", "--no-prompt"]
            runpy.run_path("main.py", run_name="__main__")
            """
        began = time.monotonic()
        done = subprocess.run([sys.executable, "-c", program], cwd=paths.ROOT, stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, timeout=40, env={**os.environ, "TMPDIR": paths.data()})
        self.assertLess(time.monotonic() - began, 15)
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.assertIn("You stopped the update.", done.stdout)
        self.assertIn("Good Company", done.stdout)

    def test_what_could_not_be_refreshed_is_said(self):
        note = "These could not be refreshed this time, so older ones were used: NSE's watch lists."
        self.latest = scan_of([stock()], coverage={"judged": 2300, "no_answer": [], "note": note})
        self.assertIn(note, " ".join(self.stockbot()[1].split()))

    def test_no_internet(self):
        def fail(progress, stop):
            raise net.Unavailable("No share prices could be downloaded. Check your internet and try again.")
        self.run_scan = fail
        _, text = self.stockbot()
        flat = " ".join(text.split())
        self.assertIn("The update did not work. No share prices could be downloaded. Check your internet and try again.", flat)
        self.assertIn("Last full check. Prices of 20 Dec 2026", flat)
        self.assertIn("Good Company", flat)
        self.assertEqual(self.opened, [True], "the saved answers can still be read on the page")
        self.assertNotIn("NSE has newer prices", flat, "getting them was just tried")

    def test_an_unexpected_error_is_not_a_page_of_code(self):
        def crash(progress, stop):
            raise KeyError("market_cap")
        self.run_scan = crash
        _, text = self.stockbot()
        self.assertIn("The details are in data/run/terminal.log", " ".join(text.split()))
        self.assertNotIn("Traceback", text)
        with open(paths.run("terminal.log"), encoding="utf-8") as log:
            self.assertIn("KeyError: 'market_cap'", log.read())

    def test_the_first_update_ever_is_incomplete(self):
        note = "StockBot could only check 52% of the stocks because Yahoo limited the requests. Update again to fill the gaps."
        partial = scan_of([stock()], complete=False, coverage={"judged": 1386, "no_answer": ["X"] * 916, "note": note})
        self.latest = None

        def limited(progress, stop):
            self.latest = partial
            return partial
        self.run_scan = limited
        _, text = self.stockbot()
        flat = " ".join(text.split())
        self.assertIn("This is the first check of the market.", flat)
        self.assertEqual(flat.count(note), 1)
        self.assertIn("1,386 stocks checked, 916 could not be.", flat)
        self.assertIn("Better stocks may be missing from this list.", flat)
        self.assertOrder(flat, "This update is not complete.", "Good Company")

    def test_no_answers_at_all(self):
        self.latest = None

        def fail(progress, stop):
            raise net.Unavailable("NSE's list of stocks could not be loaded. Check your internet and try again.")
        self.run_scan = fail
        code, text = self.stockbot()
        self.assertEqual(code, 0)
        self.assertIn("There are no answers yet.", text)
        self.assertNotIn("No stock passes", text, "not having looked is not the same as finding nothing")

    def test_another_window_is_updating(self):
        def taken(progress, stop):
            raise paths.AlreadyRunning("StockBot is already updating.")
        self.run_scan = taken
        states = iter([{"running": True, "step": "Reading company facts", "pct": 50, "seconds_left": 60},
                       {"running": False, "ok": True, "message": "Up to date."}])
        core.scan.progress_now = lambda: next(states)
        with mock.patch.object(main.time, "sleep"):
            code, text = self.stockbot()
        self.assertEqual(code, 0)
        self.assertIn("already updating in another window", text)
        self.assertIn("Updated.", text)
        _, text = self.stockbot(keyboard=False)
        self.assertIn("These are the answers from before that.", " ".join(text.split()))

        def stop_watching(seconds):
            raise KeyboardInterrupt
        core.scan.progress_now = lambda: {"running": True, "step": "Reading company facts", "pct": 50, "seconds_left": 60}
        with mock.patch.object(main.time, "sleep", stop_watching):
            code, text = self.stockbot()
        self.assertEqual((code, len(self.opened)), (0, 1), "only the first run opened the page")
        self.assertIn("These are the answers from before that.", " ".join(text.split()))

    def test_the_bar_shows_the_step_and_the_time_left(self):
        screen = io.StringIO()
        with display.UpdateBar(Console(file=screen, width=80, force_terminal=True)) as bar:
            bar.show({"step": "Reading [facts] of A\x1b[2J & B", "pct": 42.4, "seconds_left": 250})
            time.sleep(0.25)
        self.assertIn("Reading [facts] of A [2J & B", screen.getvalue())
        self.assertIn("42%  about 4 min left", screen.getvalue())
        self.assertNotIn("\x1b[2J", screen.getvalue())


class OneStock(Case):
    def test_every_way_to_type_a_symbol(self):
        self.latest = scan_of([stock("TCS", "Tata Consultancy Services Limited")])
        for typed in (["TCS"], ["tcs"], ["tcs.ns"], [" Tcs.NS "], ["Tata", "Consultancy"], ["tata consultancy services ltd"]):
            with self.subTest(typed=typed):
                code, text = self.stockbot("--all", "--ticker", *typed)
                self.assertEqual(code, 0)
                self.assertRegex(text, r"Tata Consultancy Services Limited  TCS +BUY")
        self.assertEqual(self.runs, 0, "looking at one stock never starts a full update")

    def test_the_whole_answer_for_a_buy(self):
        code, text = self.stockbot("--ticker", "GOODCO")
        self.assertEqual(code, 0)
        self.assertOrder(text, "BUY", "₹350.50, down 1.5% on 24 Dec 2026", "Healthier than 86%", "Cheaper than 64%",
                         "Rising more steadily than 91%", "Why", "Almost no debt", "Watch out", "Fell 31%",
                         "This would become DON'T BUY if:")
        self.assertFits(text)

    def test_the_whole_answer_for_a_dont_buy(self):
        self.latest = scan_of([dont_buy("TCS", "Tata Consultancy Services Limited", pillars={
            "company": {"rank": 10.0, "label": "Weak"}, "price": {"rank": None, "label": None}})])
        _, text = self.stockbot("--ticker", "TCS")
        self.assertOrder(text, "DON'T BUY", "Not known", "no answer for this part yet", "Why not",
                         "Weaker than 90% of similar companies", "On the good side", "Watch out", "What would change this:")

    def test_no_weak_point_is_left_out_and_none_is_said_twice(self):
        self.latest = scan_of([stock(risks=["Profit fell 9%.", "Heavy debt."], pillars={
            "company": {"rank": 99.7, "label": "Strong", "bad": ["Profit fell 9%.", "Sales fell 2%."]},
            "trend": {"rank": 91.0, "label": "Rising", "bad": [{"text": "Its price jumps around a lot."}, "The price is down 7%."]}},
            blockers=[{"text": "The price is down 7%. That is too much."}], verdict="DON'T BUY")])
        _, text = self.stockbot("--ticker", "GOODCO")
        self.assertOrder(text, "Watch out", "Profit fell 9%.", "Heavy debt.", "Sales fell 2%.", "Its price jumps around a lot.")
        self.assertEqual((text.count("Profit fell 9%."), text.count("The price is down 7%.")), (1, 1))
        self.assertIn("Healthier than 99% of similar companies", text)

    def test_dont_buy_does_not_mean_sell(self):
        self.latest = scan_of([dont_buy("TCS", "Tata Consultancy Services Limited")])
        self.positions = [owned("TCS", "Tata Consultancy Services Limited", "KEEP")]
        self.lots = [{"symbol": "TCS", "qty": 10}]
        text = " ".join(self.stockbot("--ticker", "TCS")[1].split())
        self.assertIn("You own 10 shares, up 4.0%. KEEP: It is fine. (DON'T BUY only means: don't buy more now.)", text)

    def test_a_name_that_fits_several_companies(self):
        self.latest = scan_of([stock("TATASTEEL", "Tata Steel Limited")])
        code, text = self.stockbot("--ticker", "tata", lines=["2"])
        self.assertEqual(code, 0)
        self.assertIn('3 companies fit "tata".', text)
        self.assertRegex(text, r"Tata Steel Limited  TATASTEEL +BUY")
        for answer in ("", "9", "x", "²", "-1"):
            with self.subTest(answer=answer):
                self.assertEqual(self.stockbot("--ticker", "tata", lines=[answer])[0], 1)
        code, text = self.stockbot("--ticker", "tata", keyboard=False)
        self.assertEqual(code, 1)
        self.assertIn("TATAPOWER", text)
        self.assertIn("Type its symbol", text)

    def test_a_misspelled_name(self):
        code, text = self.stockbot("--ticker", "infosis", lines=[""])
        self.assertEqual(code, 1)
        self.assertOrder(text, 'NSE has no company called "infosis".', "Did you mean one of these?", "INFY")
        code, text = self.stockbot("--ticker", "[/red] zzz (", lines=[])
        self.assertEqual(code, 1)
        self.assertIn('NSE has no company called "[/red] zzz (".', text)

    def test_a_stock_the_last_update_missed_is_checked_now(self):
        core.scan.one = lambda symbol: stock(symbol, "Infosys Limited")
        code, text = self.stockbot("--ticker", "infy")
        self.assertEqual(code, 0)
        self.assertRegex(text, r"Infosys Limited  INFY +BUY")

    def test_a_check_that_fails_shows_the_last_answer(self):
        self.latest = scan_of([dont_buy("INFY", "Infosys Limited", facts_date=None, headline="Too little is known.")])
        code, text = self.stockbot("--ticker", "infy")
        self.assertEqual(code, 0)
        self.assertIn("StockBot could not finish checking INFY.", text)
        self.assertIn("Too little is known.", text)
        self.latest = scan_of([])
        self.assertEqual(self.stockbot("--ticker", "infy")[0], 1)

    def test_nothing_to_compare_with_yet(self):
        self.latest = None
        code, text = self.stockbot("--ticker", "TCS")
        self.assertEqual(code, 1)
        self.assertIn("hasn't checked the market yet", " ".join(text.split()))

    def test_nse_list_not_loaded_yet(self):
        self.listed.clear()
        core.universe.refresh = lambda: {"note": "NSE's stock list could not be loaded. Check your internet connection and try again."}
        code, text = self.stockbot("--ticker", "TCS")
        self.assertEqual(code, 1)
        self.assertIn("NSE's stock list could not be loaded.", text)


class OutsideText(Case):
    """Names and headlines come from websites."""

    NASTY = ["[bold]Loud[/bold] Limited", "Update [/red] Limited", "Foo [update] Limited", "Trailing\\", ":fire: Limited",
             "Two\nlines", "Clear\x1b[2Jscreen", "‮drawkcab"]

    def test_is_shown_as_it_is(self):
        for name in self.NASTY:
            with self.subTest(name=name):
                shown = display.plain(name)
                self.latest = scan_of([stock("X", name, headline=name, why=[name], risks=[{"text": name}], flip=name, industry=name)])
                self.listed = {"X": {"symbol": "X", "name": name, "active": True}}
                self.positions = [owned("X", name, "SELL", name)]
                self.lots = [{"symbol": "X", "qty": 10}]
                core.universe.recent_listings = lambda days=180: [{"symbol": "X", "name": name, "days_listed": 1}]
                for typed in ([], ["--ticker", "X"], ["--mine"], ["--new"], ["--ticker", name]):
                    code, text = self.stockbot(*typed)
                    self.assertEqual(code, 0, text)
                    self.assertIn(shown.removesuffix(" Limited"), text)
                    self.assertNotIn("\x1b", text)
                    self.assertFits(text)

    def test_notes_from_a_website_are_safe_too(self):
        self.due = True

        def fail(progress, stop):
            raise net.Unavailable("host [/bold] answered [500]")
        self.run_scan = fail
        self.assertIn("host [/bold] answered [500]", self.stockbot()[1])


class MyStocks(Case):
    def test_nothing_owned_yet(self):
        code, text = self.stockbot("--mine")
        self.assertEqual(code, 0)
        self.assertIn("You haven't added any stocks yet.", text)
        self.assertIn("stockbot --buy TCS --qty 5 --price 2900", " ".join(text.split()))

    def test_the_most_urgent_first_with_the_reason_and_what_to_do(self):
        self.positions = [owned("TCS", "Tata Consultancy Services Limited", "KEEP"),
                          owned("M&M", "Mahindra & Mahindra Limited", "SELL", "The company was weak in both checks.", gain=-310.4, gain_pct=-38.2)]
        code, text = self.stockbot("--mine")
        self.assertEqual(code, 0)
        self.assertOrder(text, "SELL", "Mahindra & Mahindra Limited  M&M, down ₹310 (38.2%)", "10 shares bought at ₹100.00, held 2 months",
                         "The company was weak in both checks.", "A reason", "stockbot --sold 'M&M'",
                         "KEEP", "Tata Consultancy", "StockBot would say SELL if:", "The company gets weak", "In all")
        self.assertFits(text)

    def test_everything_else_on_the_screen(self):
        self.positions = [owned("TCS", "Tata Consultancy Services Limited", "KEEP", days_held=1)]
        self.positions[0]["answer"]["tax"] = {"note": "Waiting 40 more days lowers the tax."}
        self.saved = ["ABB", "[b]"]
        week = {"todo": "Nothing to do this week.", "dates": [{"date": "2027-01-09", "symbol": "TCS", "text": "Quarterly results are due."}]}
        core.my_stocks.overview = lambda live=True: {
            **self.overview(), "week": week, "live_at": "2026-12-24T15:30:00+05:30", "live_source": "last close",
            "totals": {"invested": 1000, "value": 1040, "gain": 40, "gain_pct": 4.0, "index_value": 1100, "vs_index": -60}}
        _, text = self.stockbot("--mine")
        self.assertOrder(text, "Nothing to do this week.", "Closing prices of 24 Dec 2026", "KEEP", "held 1 day.",
                         "Waiting 40 more days lowers the tax.", "In all", "You paid ₹1,000, worth ₹1,040 now, up ₹40 (4.0%).",
                         "₹1,100. The fund did better.", "Coming up for your stocks", "9 Jan 2027  TCS: Quarterly results are due.",
                         "Saved for later", "ABB, [b]")

    def test_answers_that_are_old_or_missing(self):
        self.positions = [owned("TCS", "Tata Consultancy Services Limited", "KEEP")]
        self.due = True
        self.assertIn("NSE has newer prices than these.", self.stockbot("--mine")[1])
        self.latest = None
        self.assertIn("hasn't checked the market yet", " ".join(self.stockbot("--mine")[1].split()))

    def test_ctrl_c_while_it_loads(self):
        def interrupted(live=True):
            raise KeyboardInterrupt
        core.my_stocks.overview = interrupted
        code, text = self.stockbot("--mine")
        self.assertEqual(code, 130)
        self.assertIn("Stopped.", text)

    def test_no_answer_is_never_shown_as_keep(self):
        self.positions = [{**owned("TCS", "Tata Consultancy Services Limited", "KEEP"), "answer": None}]
        for typed in ([], ["--mine"]):
            _, text = self.stockbot(*typed)
            self.assertIn("StockBot has no answer for it yet.", text)
            self.assertNotIn("KEEP", text)

    def test_an_owned_stock_that_left_nse(self):
        self.listed["INFY"]["active"] = False
        self.lots = [{"symbol": "INFY", "qty": 10}]
        self.positions = [owned("INFY", "Infosys Limited", "SELL", "Nobody can trade it any more.")]
        self.latest = scan_of([stock("INFY", "Infosys Limited")])
        _, text = self.stockbot("--ticker", "infy")
        self.assertNotIn("Watch out", text, "yesterday's BUY is worth nothing now")
        self.assertOrder(text, "Infosys Limited is no longer on NSE's list", "You own 10 shares", "SELL", "Nobody can trade it any more.")

    def test_numbers_that_are_not_known(self):
        self.positions = [owned("TCS", "Tata Consultancy Services Limited", "WATCH", price=None, value=None, gain=None, gain_pct=None)]
        core.my_stocks.overview = lambda live=True: {**self.overview(), "totals": {"invested": 1000, "value": None, "gain": None}}
        _, text = self.stockbot("--mine")
        self.assertIn("Now –.", text)
        self.assertNotIn("₹0", text)
        self.assertNotIn("None", text)


class WritingDown(Case):
    def test_a_purchase(self):
        self.latest = scan_of([stock("TCS", "Tata Consultancy Services Limited", price=2900.0)])
        code, text = self.stockbot("--all", "--buy", "tcs.ns", "--qty", "5", "--price", "₹2,900", "--date", "24-12-2026")
        self.assertEqual(code, 0)
        (symbol, qty, price, on, snapshot), = self.bought
        self.assertEqual((symbol, qty, price, on), ("TCS", 5, 2900.0, "2026-12-24"))
        self.assertEqual((snapshot["verdict"], snapshot["rank"], snapshot["pillars"]["company"]["rank"]), ("BUY", 97.0, 86.2))
        self.assertIn("5 shares of Tata Consultancy Services at ₹2,900 on 24 Dec 2026, ₹14,500 in all.", " ".join(text.split()))
        self.assertNotIn("DON'T BUY", text)

    def test_the_price_is_repeated_as_it_was_typed(self):
        for typed, shown in (("2900.50", "at ₹2,900.50 on"), ("2900", "at ₹2,900 on")):
            self.assertIn(shown, " ".join(self.stockbot("--buy", "TCS", "--qty", "3", "--price", typed)[1].split()))

    def test_a_scan_that_cannot_be_read_does_not_stop_a_purchase(self):
        def broken():
            raise RuntimeError("damaged scan")
        core.scan.stocks = broken
        self.assertEqual(self.stockbot("--buy", "TCS", "--qty", "5", "--price", "2900")[0], 0)
        self.assertEqual((len(self.bought), self.bought[0][4]), (1, None))

    def test_when_saving_fails_the_owner_is_told_to_look(self):
        def full(*args, **kw):
            raise OSError("No space left on device")
        core.holdings.buy = full
        code, text = self.stockbot("--buy", "TCS", "--qty", "5", "--price", "2900")
        self.assertEqual(code, 1)
        self.assertIn("Look in stockbot --mine if it is there before you type it again.", " ".join(text.split()))
        self.assertNotIn("Written down", text)

    def test_without_a_date_it_is_the_last_day_nse_was_open(self):
        self.stockbot("--buy", "TCS", "--qty", "5", "--price", "2900")
        self.assertEqual(self.bought[0][3], "2026-12-24", "today is a Sunday and Friday was Christmas")
        for hour, day in ((8, "2026-12-24"), (10, "2026-12-28")):
            self.patch(paths, "now_ist", lambda: datetime(2026, 12, 28, hour, 0, tzinfo=paths.IST))
            self.assertEqual(main._last_open_day().isoformat(), day)

    def test_buying_a_dont_buy_is_allowed_but_said(self):
        self.latest = scan_of([dont_buy("TCS", "Tata Consultancy Services Limited")])
        code, text = self.stockbot("--buy", "TCS", "--qty", "5", "--price", "2900")
        self.assertEqual((code, len(self.bought)), (0, 1))
        self.assertIn("StockBot says DON'T BUY for this one: The company is weak.", text)

    def test_a_wrong_symbol_saves_nothing(self):
        for typed in ("TCSS", "NOSUCHSTOCK", "tata", "TATAPOW"):
            for lines in ([], [""]):
                with self.subTest(typed=typed, lines=lines):
                    code, text = self.stockbot("--buy", typed, "--qty", "5", "--price", "2900", lines=lines)
                    self.assertEqual(code, 1)
                    self.assertIn("Nothing was written down.", text)
        self.assertEqual(self.bought, [])

    def test_a_guess_is_only_saved_after_a_yes(self):
        code, _ = self.stockbot("--buy", "steel", "--qty", "5", "--price", "140", lines=["1"])
        self.assertEqual((code, self.bought[0][0]), (0, "TATASTEEL"))

    def test_a_price_far_from_the_real_one_is_questioned(self):
        typed = ("--buy", "TCS", "--qty", "5", "--price", "290")
        for lines, saved in ((["n"], 0), ([""], 0), ([], 0), (["y"], 1)):
            with self.subTest(lines=lines):
                self.bought.clear()
                code, text = self.stockbot(*typed, lines=lines)
                self.assertEqual((code, len(self.bought)), (1 - saved, saved))
                self.assertIn("You typed ₹290 for one share, but the real price was between ₹2,880 and ₹2,938 on 24 Dec 2026.",
                              " ".join(text.split()))
        for closed in ({"keyboard": False}, {"lines": []}):
            self.bought.clear()
            code, text = self.stockbot(*typed, **closed)
            self.assertEqual((code, self.bought), (1, []))
            self.assertIn("--yes", text, "nobody can answer, so say what to type")
        self.assertEqual(self.stockbot(*typed, "--yes", keyboard=False)[0], 0)

    def test_a_price_of_today_is_compared_with_the_live_price(self):
        self.patch(paths, "now_ist", lambda: datetime(2026, 12, 28, 11, 0, tzinfo=paths.IST))
        core.prices.live = lambda symbols: {"TCS": {"price": 3000.0, "at": "2026-12-28T10:59:00+05:30"}}
        _, text = self.stockbot("--buy", "TCS", "--qty", "5", "--price", "300", lines=["n"])
        self.assertIn("the real price was ₹3,000 on 28 Dec 2026", " ".join(text.split()))
        self.stockbot("--buy", "TCS", "--qty", "5", "--price", "2950")
        self.assertEqual(self.bought[0][:4], ("TCS", 5, 2950.0, "2026-12-28"))

    def test_the_price_check_cannot_stop_a_purchase(self):
        def broken(*args, **kw):
            raise RuntimeError("damaged price file")
        core.prices.panel = broken
        self.assertEqual(self.stockbot("--buy", "TCS", "--qty", "5", "--price", "2900")[0], 0)
        self.assertEqual(len(self.bought), 1)

    def test_other_likely_mistakes_are_questioned(self):
        self.listed["TCS"]["listed_on"] = "2026-06-01"
        self.lots = [{"symbol": "TCS", "qty": 5, "price": 2900.0, "on": "2026-12-24"}]
        for typed, doubt in ((["--date", "2026-12-25"], "NSE was closed on 25 Dec 2026."),
                             (["--date", "2025-12-24"], "This company joined NSE on 1 Jun 2026, after 24 Dec 2025."),
                             ([], "You already wrote down exactly this purchase.")):
            with self.subTest(doubt=doubt):
                code, text = self.stockbot("--buy", "TCS", "--qty", "5", "--price", "2900", *typed, lines=["n"])
                self.assertEqual((code, self.bought), (1, []))
                self.assertIn(doubt, text)
        self.listed["INFY"]["active"] = False
        self.assertIn("This company is no longer on NSE's list.", self.stockbot("--buy", "INFY", "--qty", "5", "--price", "1000", lines=["n"])[1])

    def test_missing_numbers_are_asked_for(self):
        self.latest = scan_of([stock("TCS", "Tata Consultancy Services Limited")])
        code, text = self.stockbot("--buy", "TCS", lines=["five", "0", "5", "2,900", ""])
        self.assertEqual(code, 0)
        self.assertEqual(self.bought[0][:4], ("TCS", 5, 2900.0, "2026-12-24"))
        flat = " ".join(text.split())
        self.assertIn("First buy Tata Consultancy Services in your broker app.", flat)
        self.assertIn("5 shares would be a careful start. You have no emergency fund yet.", flat)
        self.stockbot("--buy", "TCS", "--price", "2900", lines=["5", "yesterday", "23-12-2026"])
        self.assertEqual(self.bought[1][3], "2026-12-23")
        self.assertEqual(self.stockbot("--buy", "TCS", lines=["5", "2900"])[0], 1, "the input closed before the last answer")
        code, text = self.stockbot("--buy", "TCS", lines=["x"] * 50)
        self.assertEqual((code, text.count("How many shares")), (1, 3), "it does not ask forever")
        code, text = self.stockbot("--buy", "TCS", keyboard=False)
        self.assertEqual(code, 1)
        self.assertIn("--qty 5 --price 2900", " ".join(text.split()))

    def test_a_sale(self):
        self.lots = [{"symbol": "TCS", "qty": 5}]
        code, text = self.stockbot("--sold", "consultancy", "--qty", "5", "--price", "2900", lines=["1"])
        self.assertEqual((code, self.sold), (0, [("TCS", 5, 2900.0, "2026-12-24")]))
        self.assertIn("You made ₹1,000 on it. Keep about ₹208.00 aside for tax.", " ".join(text.split()))

    def test_a_sale_of_a_stock_that_changed_its_symbol(self):
        self.lots = [{"symbol": "TISCO", "qty": 5}]
        self.sell = lambda *args, **kw: self.sold.append(args) or []
        core.holdings.sell = self.sell
        self.assertEqual(self.stockbot("--sold", "tata steel", "--qty", "5", "--price", "140")[0], 0)
        self.assertEqual(self.sold[0][0], "TATASTEEL")

    def test_ctrl_c_at_a_question_cancels(self):
        for lines in ([KeyboardInterrupt], ["5", KeyboardInterrupt], ["5", "2900", KeyboardInterrupt], ["5", "290", "", KeyboardInterrupt]):
            with self.subTest(lines=lines):
                code, text = self.stockbot("--buy", "TCS", lines=lines)
                self.assertEqual((code, self.bought), (1, []))
                self.assertIn("Nothing was written down.", text)

    def test_a_sale_that_cannot_be(self):
        code, text = self.stockbot("--sold", "TCS", "--qty", "5", "--price", "2900")
        self.assertEqual(code, 1)
        self.assertIn("My stocks is empty", text)
        self.lots = [{"symbol": "TCS", "qty": 5}]
        code, text = self.stockbot("--sold", "INFY", "--qty", "5", "--price", "2900")
        self.assertEqual(code, 1)
        self.assertIn("You own: TCS.", text)
        code, text = self.stockbot("--sold", "TCS", "--qty", "50", "--price", "2900")
        self.assertEqual(code, 1)
        self.assertOrder(text, "You own 5 shares, so you can't sell 50.", "Nothing was written down.")
        self.assertEqual(self.sold, [])

    def test_a_saved_sale_stays_saved_when_the_tax_cannot_be_worked_out(self):
        def unknown_year(*args):
            raise ValueError("no tax table for 2028")
        core.tax.estimate = unknown_year
        self.lots = [{"symbol": "TCS", "qty": 5}]
        code, text = self.stockbot("--sold", "TCS", "--qty", "5", "--price", "2900")
        self.assertEqual((code, len(self.sold)), (0, 1))
        self.assertNotIn("Nothing was written down", text)


class OneByOne(Case):
    """``--terminal``"""

    def setUp(self):
        super().setUp()
        self.latest = scan_of([stock("TCS", "Tata Consultancy Services Limited", price=2900.0, rank=99.0), stock(rank=98.0)])

    def test_buy_save_next_and_quit(self):
        code, text = self.stockbot("--terminal", keys=["x", "", "B", "s"], lines=["5", "2900", ""])
        self.assertEqual(code, 0)
        self.assertEqual(self.bought[0][:3], ("TCS", 5, 2900.0))
        self.assertEqual(self.saved, ["GOODCO"])
        self.assertOrder(text, "1 of 2", "Written down:", "2 of 2", "Saved.", "That was the last one.")
        self.assertEqual(self.opened, [], "the Terminal is used instead of the page")

    def test_quit_and_a_closed_input_both_end_it(self):
        for keys in (["q"], [], ["n", None]):
            with self.subTest(keys=keys):
                code, text = self.stockbot("--terminal", keys=keys)
                self.assertEqual(code, 0)
                self.assertNotIn("That was the last one.", text)

    def test_nothing_to_go_through(self):
        self.latest = scan_of([])
        code, text = self.stockbot("--terminal", keys=["b"])
        self.assertEqual(code, 0)
        self.assertIn("No stock passes every check today.", text)

    @unittest.skipIf(os.name == "nt", "needs a Unix terminal")
    def test_real_keys(self):
        import pty
        ours, theirs = pty.openpty()
        self.addCleanup(os.close, ours)
        with os.fdopen(theirs) as keyboard, mock.patch.object(sys, "stdin", keyboard):
            for sent, key in ((b"n", "n"), (b"\x1b[B", ""), (b"\x04", None), (b"\n", "\n")):
                with self.subTest(sent=sent):
                    threading.Timer(0.15, os.write, (ours, sent)).start()
                    self.assertEqual(main._one_key(), key)


class NewOnNse(Case):
    def test_newest_companies(self):
        core.universe.recent_listings = lambda days=180: [
            {"symbol": f"NEW{i}", "name": f"New Company {i} Limited", "listed_on": "2026-12-22", "days_listed": 5} for i in range(20)]
        core.universe.refresh = lambda: {"note": "NSE could not be reached, so this is the stock list from 20 December 2026."}
        self.latest = scan_of([stock("NEW0", "New Company 0 Limited", verdict="DON'T BUY", code="TOO_NEW", price=112.3)])
        code, text = self.stockbot("--new")
        self.assertEqual(code, 0)
        self.assertIn("20 companies joined NSE in the last month.", text)
        self.assertRegex(text, r"22 Dec 2026 +New Company 0 +NEW0 +₹112\.30 +Too new")
        self.assertIn("NSE could not be reached", text)
        self.assertIn("5 more joined in the last 6 months.", text)
        self.assertFits(text)


class Commands(unittest.TestCase):
    def test_help_is_quick_because_nothing_heavy_is_loaded(self):
        code = "import sys, main; print([m for m in ('pandas', 'numpy', 'requests', 'yfinance', 'core.scan') if m in sys.modules])"
        done = subprocess.run([sys.executable, "-c", code], cwd=paths.ROOT, capture_output=True, text=True, timeout=30)
        self.assertEqual(done.stdout.strip(), "[]", done.stderr)
        done = subprocess.run([sys.executable, os.path.join(paths.ROOT, "main.py"), "--help"], cwd=tempfile.gettempdir(),
                              capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0)
        self.assertIn("stockbot --ticker TCS", done.stdout)
        self.assertLessEqual(max(map(len, done.stdout.splitlines())), 80)

    def test_mistakes_are_explained(self):
        for typed, words in ((["--buy", "TCS", "--qty", "2.5"], "is not a whole number"),
                             (["--buy", "TCS", "--price", "nan"], "is not a number above 0"),
                             (["--buy", "TCS", "--price", "-5"], "is not a number above 0"),
                             (["--buy", "TCS", "--date", "2026-13-01"], "is not a day"),
                             (["--buy", "TCS", "--date", "2099-01-01"], "hasn't happened yet"),
                             (["--qty", "5"], "only go with --buy or --sold"),
                             (["--top", "0"], "is not a number above 0"),
                             (["--once"], "unrecognized arguments: --once")):
            with self.subTest(typed=typed), contextlib.redirect_stderr(io.StringIO()) as said:
                with self.assertRaises(SystemExit) as stopped:
                    main._read_command(typed)
                self.assertEqual(stopped.exception.code, 2)
                self.assertIn(words, said.getvalue())
                self.assertIn("stockbot --help", said.getvalue())

    def test_numbers_and_days_as_people_write_them(self):
        for text, number in (("2,900.50", 2900.5), ("₹1,23,456", 123456.0), ("Rs. 40", 40.0), ("rs 40/-", 40.0)):
            self.assertEqual(main._number(text), number)
        for text in ("2026-12-24", "24-12-2026", "24/12/2026", "24 Dec 2026", "24-Dec-2026"):
            self.assertEqual(main._day(text), date(2026, 12, 24))


class Words(unittest.TestCase):
    def test_rupees_the_indian_way(self):
        for amount, text in ((350.5, "₹350.50"), (999.994, "₹999.99"), (2900.4, "₹2,900"), (145230, "₹1,45,230"),
                             (12345678, "₹1,23,45,678"), (-1500, "-₹1,500"), (0, "₹0.00"), (None, "–"), (float("nan"), "–")):
            self.assertEqual(display.rupees(amount), text)

    def test_moves_are_words_not_signs(self):
        for pct, text in ((4.07, "up 4.1%"), (-38.27, "down 38.3%"), (0.01, "no change"), (None, ""), (float("nan"), "")):
            self.assertEqual(display.moved(pct), text)

    def test_what_to_type_can_be_copied(self):
        self.assertEqual(display.command("--ticker", "M&M"), "stockbot --ticker 'M&M'")
        self.assertEqual(display.command("--ticker", "BAJAJ-AUTO"), "stockbot --ticker BAJAJ-AUTO")

    def test_days(self):
        self.assertEqual(display.day("2026-12-04T15:30:00+05:30"), "4 Dec 2026")
        self.assertEqual(display.day(None), "–")
        for days, text in ((0, "bought today"), (1, "held 1 day"), (44, "held 44 days"), (60, "held 2 months"), (366, "held 1 year"), (420, "held 1.1 years"), (731, "held 2 years"), (None, "")):
            self.assertEqual(display.held(days), text)


if __name__ == "__main__":
    unittest.main()
