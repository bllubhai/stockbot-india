"""
The page's server and its addresses.

The first half starts the real server and attacks it: the page can change what the
owner says they own, so a mistake there matters. The second half calls every address
with invented core modules, also in the states that used to break the old page: no scan
yet, a damaged file, a renamed stock, and websites that refuse to answer.
"""

import contextlib
import gzip
import http.client
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from datetime import date, datetime, timedelta
from unittest import mock

import pandas as pd

import core
from core import net, paths
from web import api, server

NOW = datetime(2026, 12, 28, 20, 0, tzinfo=paths.IST)          # a Monday evening
FRIDAY, MONDAY = "2026-12-24", "2026-12-28"                    # the 25th was a holiday


# ── invented core modules ────────────────────────────────────────────────────
def record(symbol, verdict="DON'T BUY", code="WEAK", rank=30.0, **more):
    """One judged stock, in the shape core/scan.py saves."""
    return {
        "symbol": symbol, "name": f"{symbol} Limited", "series": "EQ", "sector": "Industrials", "industry": "Tools",
        "kind": "company", "listed_on": "2015-02-03", "nifty500": True, "price": 100.0, "price_date": FRIDAY,
        "change_1d": -0.5, "ret_12m": 31.0, "market_cap_cr": 5200.0, "size": "Medium", "turnover_cr": 12.3, "selling": "Easy",
        "fields": {"pe": 14.2, "roe": 0.21}, "completeness": 92, "facts_date": "2026-12-20",
        "pillars": {p: {"rank": rank, "label": "OK", "good": ["Good"], "bad": []} for p in ("company", "price", "trend")},
        "rank": rank, "verdict": verdict, "code": code, "headline": "One sentence.", "why": ["Earns well"], "risks": ["Fell 28%"],
        "blockers": [], "flip": "The rank changes.", "careful": False, **more}


def saved_scan(*stocks, **more):
    return {"schema": 3, "rules": "buy-v3", "started_at": "2026-12-24T19:30:00+05:30", "finished_at": "2026-12-24T19:44:00+05:30",
            "price_date": FRIDAY, "complete": True,
            "coverage": {"listed": 2663, "judged": len(stocks), "no_answer": [], "note": None},
            "universe": {"added": [], "renamed": [], "removed": []},
            "market": {"nifty500_1d": -0.8, "rising_pct": 41, "text": "The market fell."}, "stocks": list(stocks), **more}


def listed(symbol, listed_on="2015-02-03", **more):
    return {"symbol": symbol, "name": f"{symbol} Limited", "series": "EQ", "isin": f"INE{symbol}", "listed_on": listed_on,
            "first_seen": "2026-12-01", "last_seen": MONDAY, "active": True, "nifty500": False, "industry": "Tools", **more}


class FakeUniverse:
    def __init__(self, *entries, renamed=()):
        self.entries = {e["symbol"]: e for e in entries}
        self.renamed = [list(pair) for pair in renamed]
        self.answers = {"added": [], "removed": [], "renamed": self.renamed, "checked_at": MONDAY + "T19:00:00+05:30",
                        "stale": False, "note": None}
        self.refreshed = 0

    def refresh(self, force=False):
        self.refreshed += 1
        return dict(self.answers)

    def all_stocks(self):
        return {s: dict(e) for s, e in self.entries.items()}

    def resolve(self, symbol):
        return dict(self.renamed).get(symbol, symbol)

    def get(self, symbol):
        found = self.entries.get(self.resolve(symbol))
        return dict(found) if found else None

    def former_names(self, symbol):
        return [old for old, new in self.renamed if new == symbol]

    def recent_listings(self, days=180):
        since = (paths.today_ist() - timedelta(days=days)).isoformat()
        found = [{**e, "days_listed": (paths.today_ist() - date.fromisoformat(e["listed_on"])).days}
                 for e in self.entries.values() if e["active"] and e["listed_on"] >= since]
        return sorted(found, key=lambda e: e["listed_on"], reverse=True)

    def search(self, text, limit=12):
        text = text.lower()
        return [dict(e) for e in self.entries.values() if text in e["symbol"].lower() or text in e["name"].lower()][:limit]

    @staticmethod
    def day_text(iso):
        d = date.fromisoformat(iso[:10])
        return f"{d.day} {d:%B %Y}"


class FakeScan:
    """Reads the saved file the way core/scan.py does."""

    def __init__(self):
        self.asked, self.stopped = [], 0
        self.started = True

    def latest(self):
        found = paths.read_json(paths.data("last_scan.json"))
        return found if isinstance(found, dict) and found.get("schema") == 3 else None

    def stocks(self):
        return {r["symbol"]: r for r in (self.latest() or {}).get("stocks", [])}

    def is_due(self):
        return self.latest() is None

    def progress_now(self):
        return {"running": False, "step": "", "done": 0, "total": 0, "pct": 0, "message": None, "ok": None}

    def start_in_background(self):
        return self.started

    def stop_background(self):
        self.stopped += 1

    def one(self, symbol):
        self.asked.append(symbol)
        return record(symbol, "BUY", "OK", 97.0)


class FakePrices:
    """A year of prices that rise by 1 rupee a day, ending on Thursday the 24th at 400."""

    def __init__(self, days):
        self.days = pd.DatetimeIndex([d for d in pd.bdate_range(end=FRIDAY, periods=300)])
        self.sessions = days                       # symbol -> how many days it has traded

    def _close(self, symbol):
        n = self.sessions.get(symbol, 0)
        return pd.Series([400.0 - n + i + 1 for i in range(n)], index=self.days[len(self.days) - n:], dtype=float)

    def history(self, symbol, days=400):
        close = self._close(symbol)
        return pd.DataFrame({"Open": close, "High": close + 5, "Low": close - 5, "Close": close, "Volume": 1000.0}).iloc[-days:]

    def panel(self, field="close", days=260, adjusted=True):
        shift = {"high": 5, "low": -5}.get(field, 0)
        return pd.DataFrame({s: self._close(s) + shift for s in self.sessions}, index=self.days).iloc[-days:]

    def latest(self):
        rows = {s: {"close": 400.0, "prev_close": 399.0, "change_pct": 0.25, "date": FRIDAY} for s in self.sessions}
        return pd.DataFrame.from_dict(rows, orient="index", columns=["close", "prev_close", "change_pct", "date"])

    def live(self, symbols):
        return {s: {"price": 401.0, "change_pct": 0.3, "at": MONDAY + "T15:30:00+05:30", "source": "last close", "stale": False}
                for s in symbols if s in self.sessions}


class FakeHoldings:
    """Keeps purchases in memory, on purpose without protecting itself: a change reads
    everything, takes a moment, and writes everything back, like a file does."""

    def __init__(self):
        self.all, self.kept, self.sold = [], [], []
        self.odd = []                              # what the real one finds strange about a purchase

    def lots(self, symbol=None, open_only=True):
        return [dict(lot) for lot in self.all if symbol in (None, lot["symbol"])]

    def buy(self, symbol, qty, price, on, note="", charges=0.0, snapshot=None):
        before = list(self.all)
        time.sleep(0.02)
        lot = {"id": f"lot{len(before) + 1}", "symbol": symbol, "qty": qty, "price": price, "on": on,
               "note": note, "charges": charges, "snapshot": snapshot}
        self.all = [*before, lot]
        return dict(lot) | {"warnings": list(self.odd)}

    def sell(self, symbol, qty, price, on, reason="", charges=0.0):
        owned = sum(lot["qty"] for lot in self.lots(symbol))
        if qty > owned:
            raise ValueError(f"You own {owned} shares of {symbol}, so you can't sell {qty}.")
        self.sold.append({"symbol": symbol, "qty": qty, "buy_price": 400.0, "bought_on": "2026-10-01", "price": price, "on": on,
                          "gain": 10.0, "gain_pct": 1.0, "index_pct": -2.0, "reason": reason})
        return self.sold[-1:]

    def edit(self, lot_id, **changes):
        for lot in self.all:
            if lot["id"] == lot_id:
                lot.update(changes)
                return dict(lot)
        raise ValueError("That purchase no longer exists.")

    def delete(self, lot_id):
        before = len(self.all)
        self.all = [lot for lot in self.all if lot["id"] != lot_id]
        if len(self.all) == before:
            raise ValueError("That purchase no longer exists.")

    def save(self, symbol):
        self.kept = [*self.kept, symbol]

    def unsave(self, symbol):
        self.kept = [s for s in self.kept if s != symbol]

    def saved(self):
        return list(self.kept)

    def sales(self):
        return list(self.sold)

    def totals(self, positions):
        paid = sum(p["invested"] for p in positions)
        return {"invested": paid, "value": paid + 50, "gain": 50.0, "gain_pct": 5.0, "today": 1.0,
                "index_value": paid + 20, "vs_index": 30.0}


class CoreTest(unittest.TestCase):
    """Runs with an empty data folder and invented core modules."""

    def log(self):
        """What StockBot wrote down as a bug."""
        with contextlib.suppress(FileNotFoundError), open(paths.run("web.log"), encoding="utf-8") as f:
            return f.read()
        return ""

    def setUp(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        self.addCleanup(paths.set_data_root, paths.data())
        paths.set_data_root(folder)

        self.universe = FakeUniverse(
            listed("GOOD"), listed("NEAR"), listed("POOR"), listed("QUIET"),
            listed("NEWNAME"), listed("FRESH", "2026-12-18"), listed("GONE", active=False, last_seen="2026-11-20"),
            renamed=[("OLDNAME", "NEWNAME")])
        self.scan = FakeScan()
        self.prices = FakePrices({"GOOD": 300, "NEAR": 300, "POOR": 300, "QUIET": 300, "NEWNAME": 300, "FRESH": 4})
        self.holdings = FakeHoldings()
        self.fakes = {
            "universe": self.universe, "scan": self.scan, "prices": self.prices, "holdings": self.holdings,
            "nse_calendar": types.SimpleNamespace(
                is_trading_day=lambda d: d.weekday() < 5 and d.isoformat() != "2026-12-25",
                last_session=lambda now=None: date.fromisoformat(MONDAY),
                market_status=lambda now=None: {"open": False, "label": "The market is closed for today."},
                upcoming=lambda symbols=None, days=45: [{"symbol": symbols[0], "date": "2027-01-22", "kind": "results",
                                                         "text": "Quarterly results are due."}]),
            "surveillance": types.SimpleNamespace(flags=lambda symbol: []),
            "my_stocks": types.SimpleNamespace(overview=self.overview),
            "money_profile": types.SimpleNamespace(
                QUESTIONS=[{"id": "spend", "text": "How much do you spend in a month?", "type": "money"}],
                load=lambda: paths.read_json(paths.private("profile.json")),
                save=lambda answers: paths.write_json(paths.private("profile.json"), answers),
                problems=lambda answers: [] if answers.get("spend") else ["Write what you spend in a month."],
                needs_review=lambda profile: False),
            "planner": types.SimpleNamespace(plan=lambda profile: {"steps": [], "headline": "Fill your emergency fund first."}),
            "portfolio": types.SimpleNamespace(
                suggest_amount=lambda stock, profile, positions, stock_money=None: {
                    "shares": 2, "amount": 800.0, "why": "2 shares fit your plan.", "warnings": []}),
            "technical_analysis": types.SimpleNamespace(analyze_chart=lambda hist: {"signals": [], "summary": "Quiet."}),
            "track": types.SimpleNamespace(
                scoreboard=mock.Mock(return_value={"headline": "On trial: 3 BUY calls so far.", "buy": {}, "careful": {}}),
                replay=lambda: {"ready": False, "text": ["No old scans."]}),
            "news": types.SimpleNamespace(
                headlines=lambda symbol, name, max_age_hours=6: [
                    {"title": "Wins an order", "url": "https://example.com/a", "date": FRIDAY, "source": "Mint", "mood": "good"}],
                checked=lambda symbol: NOW.isoformat()),
            "nse_announcements": types.SimpleNamespace(refresh=lambda force=False: {}, checked_at=lambda: FRIDAY,
                                                       filings=lambda symbol, days=14: []),
            "tax": types.SimpleNamespace(estimate=lambda lots, price, qty=None, on=None: {"tax_now": 68.0}),
        }
        for name, fake in self.fakes.items():
            self.replace(core, name, fake, create=True)
        self.replace(paths, "now_ist", lambda: NOW)
        self.replace(api, "_asked_for", {})
        api._trial.cache_clear()

    def replace(self, where, name, value, **more):
        patch = mock.patch.object(where, name, value, **more)
        patch.start()
        self.addCleanup(patch.stop)

    def overview(self, live=True):
        positions = {}
        for lot in self.holdings.lots():
            p = positions.setdefault(lot["symbol"], {"symbol": lot["symbol"], "name": lot["symbol"], "qty": 0, "invested": 0.0,
                                                     "lots": [], "answer": {"answer": "WATCH", "headline": "Watch it."}})
            p["qty"] += lot["qty"]
            p["invested"] += lot["qty"] * lot["price"]
            p["lots"].append(lot)
        positions = list(positions.values())
        return {"positions": positions, "totals": self.holdings.totals(positions), "week": None, "saved": self.holdings.saved(),
                "sales": self.holdings.sales(), "live_at": MONDAY, "live_source": "live" if live else "last close"}

    def save_scan(self, *stocks, **more):
        stocks = stocks or (record("POOR"), record("GOOD", "BUY", "OK", 98.0), record("NEAR", code="NOT_BEST", rank=93.0))
        paths.write_json(paths.data("last_scan.json"), saved_scan(*stocks, **more))

    def get(self, address, **sent):
        status, body = api.answer("GET", address, sent)
        self.assertEqual(status, 200, body)
        json.dumps(paths.plain(body), allow_nan=False)
        return body

    def post(self, address, **sent):
        status, body = api.answer("POST", address, sent)
        self.assertEqual(status, 200, body)
        return body

    def refused(self, method, address, **sent):
        """The sentence the owner reads when something is not possible."""
        status, body = api.answer(method, address, sent)
        self.assertGreaterEqual(status, 400, body)
        self.assertTrue(body["error"].endswith((".", "?")), body)
        return status, body["error"]


# ── the server itself ────────────────────────────────────────────────────────
class ServerTest(CoreTest):
    """Talks to a started server, byte by byte where a browser would tidy things up."""

    def setUp(self):
        super().setUp()
        outer = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, outer, ignore_errors=True)
        self.static = os.path.join(outer, "static")
        os.makedirs(os.path.join(self.static, "js"))
        for name, text in {"static/index.html": "<h1>StockBot</h1>", "static/js/app.js": "start();" * 500,
                           "static/.hidden.js": "SECRET", "static/notes.md": "SECRET", "outside.js": "SECRET",
                           "outside.json": "SECRET", "staticky.js": "SECRET"}.items():
            with open(os.path.join(outer, name), "w", encoding="utf-8") as f:
                f.write(text)
        os.symlink(os.path.join(outer, "outside.js"), os.path.join(self.static, "link.js"))
        os.symlink(outer, os.path.join(self.static, "up"))
        os.symlink(os.path.join(outer, "staticky.js"), os.path.join(self.static, "near.js"))
        self.replace(server, "static_folder", lambda: self.static)

        self.server, self.url = server.start()
        self.port = self.server.server_port
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def ask(self, method, path, body=None, host=None, **headers):
        """Returns status, headers and content. ``X_StockBot="1"`` becomes a header."""
        line = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            line.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            for value in [host] if isinstance(host, str) else host if host is not None else [f"127.0.0.1:{self.port}"]:
                line.putheader("Host", value)
            for name, value in headers.items():
                line.putheader(name.replace("_", "-"), value)
            if body is not None and "Content_Length" not in headers:
                line.putheader("Content-Length", str(len(body)))
            line.endheaders(body)
            reply = line.getresponse()
            return reply.status, reply.headers, reply.read()
        finally:
            line.close()

    def send(self, address, sent, **headers):
        """A change, sent the way the page sends it unless ``headers`` says otherwise."""
        body = sent if isinstance(sent, bytes) else json.dumps(sent).encode()
        headers = {"Content_Type": "application/json", "X_StockBot": "1", "Origin": self.url, **headers}
        status, _, reply = self.ask("POST", f"/api/{address}", body, **{k: v for k, v in headers.items() if v is not None})
        return status, json.loads(reply)

    def raw(self, text):
        """Send exactly these bytes and return everything that comes back."""
        with socket.create_connection(("127.0.0.1", self.port), timeout=10) as line:
            line.sendall(text)
            line.shutdown(socket.SHUT_WR)
            return b"".join(iter(lambda: line.recv(65536), b""))


class OnlyThisPage(ServerTest):
    def test_only_this_computer_can_reach_it(self):
        self.assertEqual(self.server.socket.getsockname()[0], "127.0.0.1")
        self.assertEqual(self.url, f"http://127.0.0.1:{self.port}")

    def test_another_name_for_this_computer_is_refused(self):
        for host in ("evil.example", f"evil.example:{self.port}", f"127.0.0.1.evil.example:{self.port}", "127.0.0.1",
                     "localhost", f"127.0.0.1:{self.port + 1}", f"0.0.0.0:{self.port}", "", [],
                     [f"127.0.0.1:{self.port}", "evil.example"]):
            for method, path in (("GET", "/"), ("GET", "/api/home"), ("HEAD", "/"), ("POST", "/api/save")):
                with self.subTest(host=host, method=method, path=path):
                    status, headers, _ = self.ask(method, path, host=host, body=b"{}" if method == "POST" else None,
                                                  Content_Type="application/json", X_StockBot="1")
                    self.assertEqual(status, 403)
                    self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        self.assertEqual(self.holdings.kept, [])

    def test_its_own_names_work(self):
        for host in (f"127.0.0.1:{self.port}", f"localhost:{self.port}", f"LocalHost:{self.port}"):
            self.assertEqual(self.ask("GET", "/", host=host)[0], 200)

    def test_changes_are_only_taken_from_its_own_page(self):
        sent = {"symbol": "GOOD"}
        for origin in ("https://evil.example", "null", f"https://127.0.0.1:{self.port}", f"http://127.0.0.1:{self.port + 1}",
                       f"http://127.0.0.1:{self.port}.evil.example", f"http://localhost:{self.port}", ""):
            with self.subTest(origin=origin):
                status, reply = self.send("save", sent, Origin=origin)
                self.assertEqual((status, reply["error"]), (403, "Only StockBot's own page may do that."))
        self.assertEqual(self.send("save", sent, Sec_Fetch_Site="cross-site", Origin=None)[0], 403)
        self.assertEqual(self.holdings.kept, [])

        self.assertEqual(self.send("save", sent)[0], 200)
        self.assertEqual(self.send("save", sent, Origin=None, Sec_Fetch_Site="same-origin")[0], 200)
        self.assertEqual(self.holdings.kept, ["GOOD", "GOOD"])

    def test_other_pages_cannot_read_what_the_owner_has(self):
        self.assertEqual(self.ask("GET", "/api/mine", Origin="https://evil.example")[0], 403)
        self.assertEqual(self.ask("GET", "/api/mine", Sec_Fetch_Site="same-site")[0], 403)
        status, headers, _ = self.ask("OPTIONS", "/api/buy", Origin="https://evil.example",
                                      Access_Control_Request_Method="POST", Access_Control_Request_Headers="x-stockbot")
        self.assertEqual(status, 501)
        self.assertNotIn("Access-Control-Allow-Origin", headers)
        # A link on another page may still open StockBot.
        self.assertEqual(self.ask("GET", "/", Sec_Fetch_Site="cross-site")[0], 200)

    def test_a_change_needs_the_header_and_json(self):
        sent = {"symbol": "GOOD"}
        self.assertEqual(self.send("save", sent, X_StockBot=None)[0], 403)
        self.assertEqual(self.send("save", sent, X_StockBot="0")[0], 403)
        for kind in ("text/plain", "application/x-www-form-urlencoded", "multipart/form-data; boundary=x", None):
            with self.subTest(kind=kind):
                self.assertEqual(self.send("save", sent, Content_Type=kind)[0], 415)
        self.assertEqual(self.holdings.kept, [])
        self.assertEqual(self.send("save", sent, Content_Type="application/json; charset=utf-8")[0], 200)

    def test_unreadable_changes_are_refused_with_a_sentence(self):
        for body in (b"", b"{", b"[]", b'"GOOD"', b"null", b'{"symbol": NaN}', b'{"symbol": "\xff"}', b"[" * 60_000):
            with self.subTest(body=body[:20]):
                status, reply = self.send("save", body)
                self.assertEqual(status, 400)
                self.assertIn("Load the page again", reply["error"])
        self.assertEqual(self.holdings.kept, [])


class TooMuch(ServerTest):
    def test_the_limit_is_64_kb(self):
        room = 64 * 1024 - len(json.dumps({"symbol": "GOOD", "x": ""}))
        self.assertEqual(self.send("save", {"symbol": "GOOD", "x": "a" * room})[0], 200)
        self.assertEqual(self.send("save", {"symbol": "GOOD", "x": "a" * (room + 1)})[0], 413)
        self.assertEqual(self.holdings.kept, ["GOOD"])

    def test_a_huge_body_still_gets_its_answer(self):
        """Hanging up while the browser is sending would show 'StockBot isn't running'."""
        for _ in range(5):
            status, reply = self.send("save", b"a" * 2_000_000)
            self.assertEqual(status, 413)
            self.assertIn("too much text", reply["error"])
        status, _ = self.send("save", b"a" * 200_000, Origin="https://evil.example")
        self.assertEqual(status, 403)

    def test_a_claimed_size_is_not_waited_for(self):
        for claims in ({"Content_Length": "9" * 5000}, {"Content_Length": "100000000"}, {"Content_Length": "-5"},
                       {"Content_Length": "+5"}, {"Content_Length": "5_0"}, {"Content_Length": "abc"},
                       {"Transfer_Encoding": "chunked"}, {}):
            with self.subTest(claims=claims):
                began = time.monotonic()
                status, _, reply = self.ask("POST", "/api/save", Content_Type="application/json", X_StockBot="1", **claims)
                self.assertIn(status, (400, 411, 413))
                self.assertIn("error", json.loads(reply))
                self.assertLess(time.monotonic() - began, 2)
        head = (f"POST /api/save HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\nContent-Type: application/json\r\n"
                "X-StockBot: 1\r\nContent-Length: 17\r\nContent-Length: 18\r\n\r\n")
        self.assertIn(b" 400 ", self.raw(head.encode() + b'{"symbol":"GOOD"} ')[:20])
        self.assertEqual(self.holdings.kept, [])

    def test_a_change_that_arrives_cut_off_is_not_made(self):
        head = (f"POST /api/save HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\nContent-Type: application/json\r\n"
                "X-StockBot: 1\r\nContent-Length: 40\r\n\r\n")
        self.raw(head.encode() + b'{"symbol":"GOOD"}')
        self.assertEqual(self.holdings.kept, [])


class Files(ServerTest):
    def test_the_page_and_its_parts(self):
        status, headers, page = self.ask("GET", "/")
        self.assertEqual((status, headers["Content-Type"], page), (200, "text/html; charset=utf-8", b"<h1>StockBot</h1>"))
        status, headers, _ = self.ask("GET", "/js/app.js?v=1")
        self.assertEqual((status, headers["Content-Type"]), (200, "text/javascript; charset=utf-8"))
        self.assertEqual(headers["Cache-Control"], "no-cache")

    def test_nothing_outside_the_folder_can_be_read(self):
        secrets = ("/../outside.js", "/../outside.json", "/js/../../outside.js", "/%2e%2e/outside.js", "/%2E%2e%2foutside.js",
                   "/..%2foutside.js", "/js/%2e%2e/%2e%2e/outside.js", "/..%5coutside.js", "/..\\outside.js", "/%252e%252e/outside.js",
                   "/../static/index.html", "/../staticky.js", "/./index.html", "/js/./app.js", "//outside.js", "/%2f/outside.js",
                   f"/{self.static}/index.html", f"/{self.static}/../outside.js", f"/%2f{self.static[1:]}/index.html",
                   "/link.js", "/near.js", "/up/outside.js", "/.hidden.js", "/notes.md", "/js", "/js/", "/index.html/", "/index.html%00.js",
                   "/outside.js", "/../core/rules.py", "/../../core/rules.json", "/%2e%2e/%2e%2e/core/rules.py", "/etc/passwd",
                   "/" + "a" * 5000 + ".js", "/C:/index.html")
        for path in secrets:
            with self.subTest(path=path[:60]):
                status, headers, content = self.ask("GET", path)
                self.assertEqual(status, 404)
                self.assertNotIn(b"SECRET", content)
                self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(self.ask("GET", "/%ff%fe.js")[0], 400)

    def test_the_real_folder_does_not_leak_either(self):
        self.replace(server, "static_folder", lambda: os.path.join(paths.ROOT, "web", "static"))
        for path in ("/../server.py", "/../../core/rules.json", "/%2e%2e/%2e%2e/core/rules.json", "/../../data/last_scan.json"):
            self.assertEqual(self.ask("GET", path)[0], 404, path)

    def test_a_whole_address_in_the_first_line_is_refused(self):
        reply = self.raw(f"GET http://evil.example/index.html HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n\r\n".encode())
        self.assertIn(b" 400 ", reply[:20])

    def test_unknown_addresses(self):
        status, headers, page = self.ask("GET", "/nothing")
        self.assertEqual((status, headers["Cache-Control"]), (404, "no-store"))
        self.assertIn(b'<a href="/">', page)
        for method, path, expected in (("GET", "/api/nothing", 404), ("GET", "/api/", 404), ("GET", "/api/buy", 405),
                                       ("GET", "/api/home/", 404), ("GET", "/api/../index.html", 404)):
            status, _, reply = self.ask(method, path)
            self.assertEqual(status, expected, path)
            self.assertIn("error", json.loads(reply))
        self.assertEqual(self.send("nothing", {})[0], 404)
        self.assertEqual(self.send("home", {})[0], 405)
        self.assertEqual(self.ask("POST", "/index.html", b"{}", Content_Type="application/json", X_StockBot="1")[0], 405)


class Answers(ServerTest):
    def test_head_tells_the_same_without_the_content(self):
        self.save_scan()
        for path in ("/", "/js/app.js", "/api/home", "/nothing", "/api/nothing"):
            with self.subTest(path=path):
                full, short = self.ask("GET", path), self.ask("HEAD", path)
                self.assertEqual(short[0], full[0])
                self.assertEqual(short[1]["Content-Length"], str(len(full[2])))
                self.assertEqual(short[1]["Content-Type"], full[1]["Content-Type"])
                reply = self.raw(f"HEAD {path} HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n\r\n".encode())
                self.assertEqual(reply.partition(b"\r\n\r\n")[2], b"")

    def test_head_changes_nothing(self):
        status, _, _ = self.ask("HEAD", "/api/save", b'{"symbol":"GOOD"}', Content_Type="application/json", X_StockBot="1")
        self.assertEqual(status, 405)
        self.assertEqual(self.holdings.kept, [])

    def test_unknown_methods_and_broken_requests_get_a_safe_answer(self):
        for method in ("PUT", "DELETE", "PATCH", "OPTIONS", "TRACE", "CONNECT", "SAVE"):
            status, headers, reply = self.ask(method, "/api/save", b'{"symbol":"GOOD"}', X_StockBot="1")
            self.assertEqual(status, 501)
            self.assertIn("error", json.loads(reply))
            self.assertIn("default-src 'self'", headers["Content-Security-Policy"])
        for text in (b"hello\r\n\r\n", b"GET / HTTP/9.9\r\n\r\n", b"GET / FTP/1.0\r\n\r\n", b"GET /\r\n\r\n",
                     b"GET /" + b"a" * 70_000 + b" HTTP/1.1\r\n\r\n", b"GET / HTTP/1.1\r\n" + b"A: b\r\n" * 200 + b"\r\n"):
            with self.subTest(text=text[:30]):
                self.assertIn(b"error", self.raw(text))
        self.assertEqual(self.holdings.kept, [])
        self.assertEqual(self.ask("GET", "/")[0], 200)

    def test_every_answer_carries_the_safety_headers(self):
        for path, keep in (("/", "no-cache"), ("/api/home", "no-store"), ("/api/nothing", "no-store")):
            headers = self.ask("GET", path)[1]
            self.assertEqual(headers["Content-Security-Policy"],
                             "default-src 'self'; style-src 'self' https://fonts.googleapis.com; "
                             "font-src https://fonts.gstatic.com; img-src 'self' data:; connect-src 'self'; "
                             "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
            self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
            self.assertEqual(headers["Referrer-Policy"], "no-referrer")
            self.assertEqual(headers["Cache-Control"], keep)

    def test_big_answers_are_zipped_when_the_browser_can_read_it(self):
        plain = self.ask("GET", "/js/app.js")
        self.assertNotIn("Content-Encoding", plain[1])
        zipped = self.ask("GET", "/js/app.js", Accept_Encoding="br, GZIP;q=0.8")
        self.assertEqual(zipped[1]["Content-Encoding"], "gzip")
        self.assertEqual(int(zipped[1]["Content-Length"]), len(zipped[2]))
        self.assertLess(len(zipped[2]), len(plain[2]))
        self.assertEqual(gzip.decompress(zipped[2]), plain[2])
        self.assertNotIn("Content-Encoding", self.ask("GET", "/js/app.js", Accept_Encoding="gzip;q=0, br")[1])
        self.assertNotIn("Content-Encoding", self.ask("GET", "/", Accept_Encoding="gzip")[1])       # too small

    def test_two_requests_at_once(self):
        """A slow page must not stop the others, such as the progress bar."""
        both = threading.Barrier(2, timeout=5)

        def slow(symbol, name, max_age_hours=6):
            both.wait()                                    # passes only if the other one runs too
            return []

        self.fakes["news"].headlines = slow
        replies = []
        askers = [threading.Thread(target=lambda s=s: replies.append(self.ask("GET", f"/api/news?symbol={s}")))
                  for s in ("GOOD", "NEAR")]
        for asker in askers:
            asker.start()
        for asker in askers:
            asker.join(10)
        self.assertEqual([json.loads(r[2])["problems"] for r in replies], [[], []])

    def test_quick_clicks_lose_no_purchase(self):
        replies = []
        sent = {"symbol": "GOOD", "price": 400, "on": FRIDAY}
        clicks = [threading.Thread(target=lambda n=n: replies.append(self.send("buy", {**sent, "qty": n})[0])) for n in range(1, 9)]
        for click in clicks:
            click.start()
        for click in clicks:
            click.join(10)
        self.assertEqual(replies, [200] * 8)
        self.assertEqual(sorted(lot["qty"] for lot in self.holdings.all), list(range(1, 9)))

    def test_text_from_other_websites_arrives_unchanged(self):
        title = "₹500 cr order </script> \u2028 \ud800 [/b]"
        self.fakes["news"].headlines = lambda *a, **k: [{"title": title, "url": "javascript:alert(1)"}]
        item = json.loads(self.ask("GET", "/api/news?symbol=M%26M")[2] or b"{}")
        self.assertIn("error", item)                       # M&M is not on this invented list, and arrives as M&M
        self.assertIn("M&M", item["error"])
        item = json.loads(self.ask("GET", "/api/news?symbol=GOOD")[2])["news"][0]
        self.assertEqual(item, {"title": title.replace("\ud800", "?"), "url": None})


class WhenItBreaks(ServerTest):
    def test_a_bug_gives_a_plain_sentence_and_a_note_in_the_log(self):
        self.fakes["my_stocks"].overview = mock.Mock(side_effect=ZeroDivisionError("secret detail"))
        status, _, reply = self.ask("GET", "/api/mine")
        self.assertEqual(status, 500)
        self.assertNotIn("secret detail", reply.decode())
        self.assertIn("Something went wrong inside StockBot", json.loads(reply)["error"])
        self.assertIn("ZeroDivisionError: secret detail", self.log())
        self.assertIn("api/mine", self.log())

    def test_the_log_stays_under_1_mb(self):
        self.fakes["my_stocks"].overview = mock.Mock(side_effect=RuntimeError("x" * 100_000))
        for i in range(120):
            self.assertEqual(api.answer("GET", "progress", {})[0], 200)
            with contextlib.suppress(RuntimeError):
                try:
                    api.answer("GET", "mine", {})
                except RuntimeError:
                    api.log_problem(f"number {i}")
                    raise
            self.assertLess(os.path.getsize(paths.run("web.log")), 1_000_000)
        self.assertIn("number 119", self.log())
        self.assertNotIn("number 0\n", self.log())

    def test_a_browser_that_leaves_is_no_error(self):
        big = [{"title": "x" * 1000}] * 20_000
        self.fakes["news"].headlines = lambda *a, **k: big
        with mock.patch("sys.stderr") as terminal:
            for _ in range(3):
                line = socket.create_connection(("127.0.0.1", self.port))
                line.sendall(f"GET /api/news?symbol=GOOD HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n\r\n".encode())
                line.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, b"\x01\0\0\0\0\0\0\0")
                line.close()
            time.sleep(0.5)
            self.assertEqual(self.ask("GET", "/")[0], 200)
        terminal.write.assert_not_called()
        self.assertEqual(self.log(), "")


class StartingAndStopping(CoreTest):
    """serve(): which port, which page, and a clean end. The browser is never opened."""

    def setUp(self):
        super().setUp()
        self.said, self.shown = [], []
        self.replace(server.webbrowser, "open", self.show)

    def show(self, url):
        """Stands in for the browser: looks at the page once, then presses Ctrl+C."""
        self.shown.append(url)
        line = http.client.HTTPConnection(url.removeprefix("http://"), timeout=5)
        line.request("GET", "/api/progress")
        self.assertEqual(line.getresponse().status, 200)
        line.close()
        raise KeyboardInterrupt

    def free_port(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            return s.getsockname()[1]

    def port_of(self, url):
        return int(url.rsplit(":", 1)[1])

    def serve(self, port, **more):
        server.serve(port=port, say=self.said.append, **more)

    def test_opens_the_page_and_stops_cleanly(self):
        port = self.free_port()
        for _ in range(2):                                 # the same port is free again at once
            self.serve(port)
        self.assertEqual(self.shown, [f"http://127.0.0.1:{port}"] * 2)
        self.assertIn(f"http://127.0.0.1:{port} ", self.said[0])
        self.assertEqual(self.said[1], "StockBot is closed.")
        self.assertEqual(self.scan.stopped, 2)             # an update started from the page ends with it
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1", port), timeout=1)

    def test_a_port_used_by_another_program_is_left_alone(self):
        with socket.create_server(("127.0.0.1", 0)) as other:
            port = other.getsockname()[1]
            threading.Thread(target=self.answer_like_another_program, args=(other,), daemon=True).start()
            self.serve(port)
        self.assertGreater(self.port_of(self.shown[-1]), port)

    def test_a_program_on_every_address_is_left_alone_too(self):
        """macOS would let us take over its port for this computer, and its own page would
        stop working. So a port that answers is skipped even though it could be taken."""
        port = self.free_port()
        with mock.patch.object(server, "_answers", side_effect=lambda p: p == port):
            self.serve(port)
        self.assertGreater(self.port_of(self.shown[-1]), port)

    def test_a_program_that_never_answers_does_not_hold_us_up(self):
        with socket.create_server(("127.0.0.1", 0)) as other:
            port, began = other.getsockname()[1], time.monotonic()
            self.serve(port)
            self.assertLess(time.monotonic() - began, 5)
        self.assertGreater(self.port_of(self.shown[-1]), port)

    def answer_like_another_program(self, listening):
        with contextlib.suppress(OSError):
            while True:
                line, _ = listening.accept()
                with line:
                    if line.recv(1000):
                        line.sendall(b"HTTP/1.1 200 OK\r\nServer: StockBot/another-folder\r\nContent-Length: 0\r\n\r\n")

    def test_a_page_that_is_already_open_is_shown_again(self):
        first, url = server.start()
        self.addCleanup(first.server_close)
        self.addCleanup(first.shutdown)
        with self.assertRaises(KeyboardInterrupt):         # raised by our invented browser: serve() does not wait here
            self.serve(first.server_port)
        self.assertEqual(self.shown, [url])
        self.assertEqual(self.said, [f"StockBot is already open at {url}"])
        self.assertEqual(self.scan.stopped, 0)

    def test_without_a_browser_the_address_is_still_told(self):
        port = self.free_port()
        self.replace(server, "_wait_for_ctrl_c", mock.Mock(side_effect=KeyboardInterrupt))
        with mock.patch.object(server.webbrowser, "open", return_value=False):
            self.serve(port)
        self.assertIn(f"Type this address in it: http://127.0.0.1:{port}", self.said[1])
        self.serve(port, open_browser=False)
        self.assertEqual(self.shown, [])

    def test_a_change_being_saved_is_finished_first(self):
        saved = []

        def slow_save(symbol):
            time.sleep(0.4)
            saved.append(symbol)

        self.holdings.save = slow_save
        click = threading.Thread(target=api.answer, args=("POST", "save", {"symbol": "GOOD"}))
        click.start()
        time.sleep(0.1)
        api.close()
        self.assertEqual(saved, ["GOOD"])
        click.join()

    def test_ctrl_c_in_a_real_terminal(self):
        port = self.free_port()
        command = f"from web import server; server.serve(port={port}, open_browser=False)"
        run = subprocess.Popen([sys.executable, "-u", "-c", command], cwd=paths.ROOT, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, text=True, env={**os.environ, "STOCKBOT_DATA": paths.data()})
        self.addCleanup(run.stdout.close)
        self.addCleanup(run.kill)
        self.assertIn(f"http://127.0.0.1:{port} ", run.stdout.readline())
        line = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        line.request("GET", "/")
        self.assertIn(b"StockBot", line.getresponse().read())
        run.send_signal(signal.SIGINT)
        rest, _ = run.communicate(timeout=10)
        self.assertEqual((rest, run.returncode), ("StockBot is closed.\n", 0))


# ── the addresses ────────────────────────────────────────────────────────────
BUY = {"symbol": "GOOD", "qty": 5, "price": 398.5, "on": FRIDAY}
READ = [("home", {}), ("discover", {}), ("stock", {"symbol": "GOOD"}), ("stock", {"symbol": "QUIET"}), ("news", {"symbol": "GOOD"}),
        ("search", {"q": "good"}), ("mine", {}), ("new", {}), ("scoreboard", {}),
        ("plan", {}), ("all", {}), ("progress", {})]
CHANGE = [("check", {"symbol": "GOOD"}), ("buy", BUY), ("sell", {**BUY, "qty": 1}), ("lot/edit", {"id": "lot1", "qty": 6}),
          ("lot/delete", {"id": "lot1"}), ("save", {"symbol": "GOOD"}), ("unsave", {"symbol": "GOOD"}),
          ("plan", {"answers": {"spend": 20000}}), ("update", {})]


class Reading(CoreTest):
    def test_every_address_in_the_plan_exists(self):
        self.assertEqual({a for a, _ in READ}, set(api._GET))
        self.assertEqual({a for a, _ in CHANGE}, set(api._POST))

    def test_home(self):
        self.save_scan()
        self.post("buy", **BUY)
        self.post("save", symbol="NEAR")
        home = self.get("home")
        self.assertEqual(home["scan"], {
            "price_date": FRIDAY, "finished_at": "2026-12-24T19:44:00+05:30", "complete": True, "judged": 3, "listed": 2663,
            "sessions_old": 1, "note": None, "rules": "buy-v3"})                      # the 25th was a holiday, then a weekend
        self.assertEqual(home["counts"], {"buy": 1, "judged": 3, "mine": 1, "needs_look": 1, "new": 1, "saved": 1})
        self.assertEqual(home["market"], {"nifty500_1d": -0.8, "rising_pct": 41, "text": "The market fell.",
                                          "open": False, "label": "The market is closed for today."})
        self.assertEqual((home["due"], home["update"]["running"], home["problems"]), (False, False, []))
        self.assertEqual(home["trial"], "On trial: 3 BUY calls so far.")

    def test_home_says_that_an_update_was_incomplete(self):
        """The old page showed 1,386 stocks as if they were all, while 916 had failed."""
        note = "StockBot could only check 60% of the stocks."
        self.save_scan(complete=False, coverage={"listed": 2302, "judged": 1386, "no_answer": ["TCS"], "note": note})
        scan = self.get("home")["scan"]
        self.assertEqual((scan["complete"], scan["judged"], scan["listed"], scan["note"]), (False, 1386, 2302, note))

    def test_the_record_is_worked_out_once_per_update(self):
        """The page asks for home every time it is looked at, and this part is slow."""
        self.save_scan()
        for _ in range(3):
            self.get("home")
        self.assertEqual(self.fakes["track"].scoreboard.call_count, 1)
        self.save_scan(finished_at="2026-12-28T19:50:00+05:30")
        self.get("home")
        self.assertEqual(self.fakes["track"].scoreboard.call_count, 2)

    def test_discover(self):
        near = [record(f"N{i}", code="NOT_BEST", rank=80.0 + i) for i in range(14)]
        self.save_scan(record("GOOD", "BUY", "OK", 95.2), *near, record("POOR"), record("QUIET", "BUY", "OK", 99.1))
        self.post("buy", **BUY)
        self.post("save", symbol="QUIET")
        found = self.get("discover")
        self.assertEqual([c["symbol"] for c in found["picks"]], ["QUIET", "GOOD"])
        self.assertEqual([c["symbol"] for c in found["almost"]], [f"N{i}" for i in range(13, 1, -1)])
        self.assertEqual(set(found["picks"][0]), set(
            "symbol name sector industry isin size selling price price_date change_1d ret_12m headline verdict code rank "
            "pillars why risks flip listed_on owned saved".split()))
        self.assertEqual([(c["owned"], c["saved"], c["isin"]) for c in found["picks"]],
                         [(False, True, "INEQUIET"), (True, False, "INEGOOD")])

    def test_stock(self):
        self.save_scan()
        self.post("buy", **BUY)
        page = self.get("stock", symbol=" good.ns ")
        self.assertEqual(page["stock"], record("GOOD", "BUY", "OK", 98.0))
        chart = page["chart"]
        self.assertEqual({len(chart["dates"]), len(chart["close"]), len(chart["avg200"])}, {250})
        self.assertEqual((chart["dates"][-1], chart["close"][-1]), (FRIDAY, 400.0))
        self.assertEqual(chart["avg200"][-1], 300.5)                    # the mean of 201 to 400
        self.assertIsNone(chart["avg200"][0])                           # only 51 days are known by then
        self.assertEqual(page["mine"]["qty"], 5)
        self.assertEqual(page["suggest"]["shares"], 2)
        self.assertEqual(page["dates"][0]["date"], "2027-01-22")
        self.assertEqual(page["listing"]["isin"], "INEGOOD")
        self.assertEqual(page["problems"], [])
        self.assertIsNone(self.get("stock", symbol="NEAR")["mine"])

    def test_a_stock_without_an_answer(self):
        self.save_scan()
        page = self.get("stock", symbol="QUIET")
        stock = page["stock"]
        self.assertEqual((stock["verdict"], stock["code"], stock["rank"]), ("DON'T BUY", "NOT_CHECKED", None))
        self.assertEqual((stock["price"], stock["price_date"], stock["headline"]),
                         (400.0, FRIDAY, "StockBot hasn't checked this stock yet."))
        self.assertLessEqual(set(record("QUIET")), set(stock))           # the page finds everything it looks for
        self.assertIn("no longer on NSE's list", self.get("stock", symbol="GONE")["stock"]["headline"])
        self.fakes["surveillance"].flags = lambda symbol: [{"code": "BZ", "level": "block", "text": "NSE restricted it."}]
        self.assertEqual(self.get("stock", symbol="QUIET")["stock"]["headline"], "NSE restricted it.")

    def test_a_stock_nse_does_not_have(self):
        self.save_scan()
        for address in ("stock", "news"):
            status, sentence = self.refused("GET", address, symbol="RELAINCE")
            self.assertEqual(status, 404)
            self.assertIn("NSE has no stock called RELAINCE", sentence)
        for odd in ("", "   ", "../../etc", "A" * 40, "<script>", "TATA STEEL"):
            self.assertEqual(self.refused("GET", "stock", symbol=odd)[0], 400)
        self.assertEqual(self.refused("GET", "stock")[0], 400)
        self.assertEqual(self.refused("POST", "check", symbol=["GOOD"])[0], 400)

    def test_a_stock_with_too_few_prices_has_an_empty_chart(self):
        self.save_scan()
        self.prices.sessions["GOOD"] = 0
        page = self.get("stock", symbol="GOOD")
        self.assertEqual((page["chart"], page["chart_read"]), ({"dates": [], "close": [], "avg200": []}, None))

    def test_only_ordinary_links_are_passed_on(self):
        self.save_scan()
        links = ["https://a.in/1", "http://a.in/2", "javascript:alert(1)", "data:text/html,x", " javascript:x", None, 5]
        self.fakes["news"].headlines = lambda *a, **k: [{"title": "x", "url": url} for url in links]
        self.fakes["nse_announcements"].filings = lambda *a, **k: [{"title": "x", "url": "file:///etc/passwd"}, {"title": "y"}]
        found = self.get("news", symbol="GOOD")
        self.assertEqual([item["url"] for item in found["news"]], links[:2] + [None] * 5)
        self.assertEqual([item["url"] for item in found["filings"]], [None, None])

    def test_no_news_is_not_the_same_as_not_looked_up(self):
        self.save_scan()
        found = self.get("news", symbol="GOOD")
        self.assertEqual((found["checked"], found["problems"]), (True, []))
        self.fakes["news"].headlines = lambda *a, **k: []
        for when in (None, "2026-12-01T10:00:00+05:30"):               # never, and a failed try four weeks later
            self.fakes["news"].checked = lambda symbol, when=when: when
            found = self.get("news", symbol="GOOD")
            self.assertEqual((found["checked"], found["problems"]), (False, ["StockBot could not load the news just now."]))

    def test_news_does_not_wait_for_a_silent_nse(self):
        self.save_scan()
        self.replace(api, "_PATIENCE", 0.2)
        answered = threading.Event()
        self.addCleanup(answered.set)
        self.fakes["nse_announcements"].refresh = lambda force=False: answered.wait(20)
        self.fakes["nse_announcements"].filings = lambda *a, **k: [{"title": "An older filing", "url": None}]
        began = time.monotonic()
        page = self.get("news", symbol="GOOD")
        self.assertLess(time.monotonic() - began, 2)
        self.assertEqual((len(page["news"]), len(page["filings"])), (1, 1))
        self.assertEqual(page["problems"], ["StockBot could not load what the company told NSE just now."])

    def test_the_first_load_of_filings_is_left_to_an_update(self):
        self.save_scan()
        self.fakes["nse_announcements"].checked_at = lambda: None
        self.fakes["nse_announcements"].refresh = mock.Mock()
        self.assertEqual(self.get("news", symbol="GOOD")["problems"], ["StockBot could not load what the company told NSE just now."])
        self.fakes["nse_announcements"].refresh.assert_not_called()

    def test_search(self):
        self.save_scan()
        self.assertEqual(self.get("search", q="good")["results"], [
            {"symbol": "GOOD", "name": "GOOD Limited", "verdict": "BUY", "code": "OK", "size": "Medium", "rank": 98.0}])
        self.assertEqual(self.get("search", q="quiet")["results"][0]["verdict"], None)
        self.universe.entries |= {f"BIG{i}": listed(f"BIG{i}") for i in range(20)}
        self.assertEqual(len(self.get("search", q="big")["results"]), 8)
        self.assertEqual(self.get("search", q="  ")["results"], [])
        self.assertEqual(self.get("search")["results"], [])
        for odd in ("(", "[", "*", "+", "c++", "\\", "a(", "x" * 5000):  # these crashed the old page
            self.assertEqual(self.get("search", q=odd)["results"], [])

    def test_mine(self):
        self.save_scan()
        self.post("buy", **BUY)
        for symbol in ("GOOD", "QUIET"):
            self.post("save", symbol=symbol)
        page = self.get("mine")
        self.assertEqual(page["positions"][0]["answer"]["answer"], "WATCH")
        self.assertEqual([(c["symbol"], c["code"], c["owned"], c["saved"]) for c in page["saved"]],
                         [("GOOD", "OK", True, True), ("QUIET", "NOT_CHECKED", False, True)])

    def test_new(self):
        self.save_scan(record("FRESH", code="TOO_NEW"), universe={"added": [], "removed": [], "renamed": [["A", "B"]]})
        self.universe.entries["TODAY"] = listed("TODAY", MONDAY)
        page = self.get("new")
        self.assertEqual([s["symbol"] for s in page["listings"]], ["TODAY", "FRESH"])
        today, fresh = page["listings"]
        self.assertEqual((fresh["first_price"], fresh["price"], fresh["change_pct"], fresh["code"], fresh["days_listed"]),
                         (397.0, 400.0, 0.8, "TOO_NEW", 10))
        # It has 4 of the 126 trading days it needs, so it is ready on the 122nd day after the 28th.
        self.assertEqual(fresh["judged_from"], str(pd.bdate_range("2026-12-29", periods=122)[-1].date()))
        self.assertEqual((today["price"], today["change_pct"], today["verdict"], today["code"]), (None, None, None, "NOT_CHECKED"))
        self.assertEqual(today["judged_from"], str(pd.bdate_range("2026-12-29", periods=126)[-1].date()))
        self.assertEqual(page["renamed"], [["OLDNAME", "NEWNAME"], ["A", "B"]])
        self.assertEqual(page["removed"], [{"symbol": "GONE", "name": "GONE Limited", "last_seen": "2026-11-20"}])
        self.assertEqual((page["stale"], page["checked_at"][:10]), (False, MONDAY))

    def test_all(self):
        """A number that is not known must not look like 0: it would sort first as the cheapest."""
        self.save_scan(record("GOOD", "BUY", "OK", 98.0), record("POOR", rank=None, price=None, fields={"pe": None, "roe": float("nan")},
                                                                 pillars={}, name=None))
        table = self.get("all")
        good, poor = (dict(zip(table["columns"], row, strict=True)) for row in table["rows"])
        self.assertEqual(table["columns"], "symbol,name,verdict,code,rank,company,price_rank,trend,price,change_1d,ret_12m,size,"
                                           "sector,market_cap_cr,pe,roe,debt_equity".split(","))
        self.assertEqual((good["pe"], good["roe"], good["debt_equity"], good["company"]), (14.2, 0.21, None, 98.0))
        self.assertEqual((poor["name"], poor["price"], poor["pe"], poor["roe"], poor["rank"], poor["trend"]),
                         ("POOR", None, None, None, None, None))

    def test_scoreboard(self):
        """What was sold counts as well, or the losers would vanish from the owner's result."""
        self.assertIsNone(self.get("scoreboard")["mine"])
        self.save_scan()
        self.post("buy", **{**BUY, "price": 400})                       # 2,000 rupees, invented result: up 50, 30 ahead of the fund
        self.assertEqual(self.get("scoreboard")["mine"], {"invested": 2000.0, "gain": 50.0, "vs_index": 30.0, "open": 1, "sold": 0})
        self.post("sell", **{**BUY, "qty": 2})                          # cost 800, made 10, the fund lost 2% of 800 meanwhile
        page = self.get("scoreboard")
        self.assertEqual(page["mine"], {"invested": 2800.0, "gain": 60.0, "vs_index": 56.0, "open": 1, "sold": 1})
        self.assertEqual((page["rules"]["headline"], page["replay"]["ready"]), ("On trial: 3 BUY calls so far.", False))
        self.holdings.sold[0]["index_pct"] = None                       # the fund's price is not known for those days
        self.assertIsNone(self.get("scoreboard")["mine"]["vs_index"])

    def test_plan(self):
        page = self.get("plan")
        self.assertEqual((page["answers"], page["plan"], page["needs_review"]), (None, None, False))
        self.assertEqual(page["questions"][0]["id"], "spend")
        status, body = api.answer("POST", "plan", {"answers": {}})
        self.assertEqual((status, body), (400, {"error": "Write what you spend in a month.",
                                                "problems": ["Write what you spend in a month."]}))
        self.assertEqual(self.refused("POST", "plan", answers="x")[0], 400)
        self.assertIsNone(self.get("plan")["answers"])
        saved = self.post("plan", answers={"spend": 20000})
        self.assertEqual((saved["answers"], saved["plan"]["headline"]), ({"spend": 20000}, "Fill your emergency fund first."))
        self.assertEqual(self.get("plan"), saved)

    def test_update_and_progress(self):
        self.assertEqual(self.post("update"), {"started": True})
        self.scan.started = False
        self.assertEqual(self.post("update"), {"started": False})
        self.assertFalse(self.get("progress")["running"])


class WithoutAScan(CoreTest):
    """The first day, and the day a file is damaged. Both crashed or misled the old page."""

    def every_address(self):
        home = self.get("home")
        self.assertIsNone(home["scan"])
        self.assertEqual((home["counts"]["buy"], home["counts"]["judged"], home["counts"]["new"]), (None, None, 1))
        self.assertTrue(home["due"])
        self.assertEqual(self.get("discover"), {"picks": [], "almost": [], "problems": []})
        self.assertEqual(self.get("all")["rows"], [])
        self.assertEqual(self.get("search", q="good")["results"][0]["verdict"], None)
        self.assertEqual(self.get("new")["listings"][0]["code"], "NOT_CHECKED")
        page = self.get("stock", symbol="GOOD")
        self.assertEqual((page["stock"]["code"], page["stock"]["headline"], page["chart"]["close"][-1]),
                         ("NOT_CHECKED", "StockBot hasn't checked the market yet.", 400.0))
        status, sentence = self.refused("POST", "check", symbol="GOOD")
        self.assertEqual(status, 409)                      # one company alone cannot be compared with anything
        self.assertIn("has to check the market first", sentence)
        self.assertEqual(self.scan.asked, [])
        self.assertIsNone(self.post("buy", **BUY)["lot"]["snapshot"])
        self.post("save", symbol="GOOD")
        self.assertEqual(self.get("mine")["saved"][0]["code"], "NOT_CHECKED")
        for address, sent in READ:
            self.get(address, **sent)
        self.assertEqual(self.log(), "")

    def test_no_scan_yet(self):
        self.every_address()

    def test_a_damaged_file(self):
        for name, text in {"cut off": json.dumps(saved_scan(record("GOOD")))[:200], "empty": "", "not text": "\x00\xff",
                           "the old StockBot's list": json.dumps([{"ticker": "GOOD.NS", "signal": "BUY"}]), "a number": "7"}.items():
            with self.subTest(name):
                self.holdings.__init__()
                with open(paths.data("last_scan.json"), "w", encoding="utf-8") as f:
                    f.write(text)
                self.every_address()

    def test_a_scan_module_that_hands_out_nonsense(self):
        for nonsense in ([], {}, {"stocks": None}, "x"):
            self.scan.latest = lambda nonsense=nonsense: nonsense
            self.assertIsNone(self.get("home")["scan"])
            self.assertEqual(self.get("discover")["picks"], [])

    def test_a_new_stockbot_loads_the_list_when_someone_searches(self):
        full, self.universe.entries = self.universe.entries, {}

        def load(force=False):
            self.universe.entries = full
            return {}

        self.universe.refresh = load
        self.assertEqual(self.get("search", q="good")["results"][0]["symbol"], "GOOD")

    def test_no_internet_on_the_first_day(self):
        """"NSE has no such stock" would be a lie when the list could not be loaded."""
        self.universe.entries = {}
        self.assertEqual(self.get("search", q="good")["results"], [])
        for method, address in (("GET", "stock"), ("POST", "buy"), ("POST", "save")):
            status, sentence = self.refused(method, address, **BUY)
            self.assertEqual(status, 503)
            self.assertIn("list of companies could not be loaded", sentence)


class RenamedStock(CoreTest):
    """OLDNAME is called NEWNAME since yesterday. Nothing about it may get lost."""

    def check_page(self):
        for name in ("OLDNAME", "NEWNAME", "oldname.ns"):
            page = self.get("stock", symbol=name)
            self.assertEqual((page["stock"]["symbol"], page["stock"]["name"], page["stock"]["verdict"]),
                             ("NEWNAME", "NEWNAME Limited", "BUY"))
            self.assertEqual(page["mine"]["qty"], 5)
            self.assertTrue(page["saved"])
            self.assertEqual(page["listing"]["former_names"], ["OLDNAME"])
        card = self.get("discover")["picks"][0]
        self.assertEqual((card["symbol"], card["owned"], card["saved"], card["isin"]), ("NEWNAME", True, True, "INENEWNAME"))
        self.assertEqual([c["symbol"] for c in self.get("mine")["saved"]], ["NEWNAME"])
        self.assertEqual(self.get("search", q="newname")["results"][0]["verdict"], "BUY")
        self.assertEqual(self.get("all")["rows"][0][0], "NEWNAME")

    def own_it_as(self, name):
        self.holdings.all = [{"id": "lot1", "symbol": name, "qty": 5, "price": 400.0, "on": "2026-10-01"}]
        self.holdings.kept = [name]

    def test_checked_before_the_change(self):
        self.save_scan(record("OLDNAME", "BUY", "OK", 98.0))
        self.own_it_as("OLDNAME")
        self.check_page()

    def test_checked_after_the_change(self):
        self.save_scan(record("NEWNAME", "BUY", "OK", 98.0))
        self.own_it_as("OLDNAME")
        self.check_page()

    def test_buying_and_saving_use_the_new_name(self):
        self.save_scan(record("OLDNAME", "BUY", "OK", 98.0))
        lot = self.post("buy", **{**BUY, "symbol": "OLDNAME"})["lot"]
        self.assertEqual((lot["symbol"], lot["snapshot"]["verdict"]), ("NEWNAME", "BUY"))
        self.post("save", symbol="OLDNAME")
        self.assertEqual(self.holdings.kept, ["NEWNAME"])
        self.holdings.kept = ["OLDNAME"]                   # saved before the change
        self.post("unsave", symbol="NEWNAME")
        self.assertEqual(self.holdings.kept, [])


class WhenWebsitesRefuse(CoreTest):
    """NSE and Yahoo limit how often they are asked. That is normal, not a bug, and must
    never look like "there is no news" or "you own nothing"."""

    def functions(self):
        """Every function of the invented core, one at a time."""
        for name, module in self.fakes.items():
            for function in dir(module):
                if not function.startswith("_") and callable(getattr(module, function)) and function not in ("Mock", "day_text"):
                    yield name, function

    def call_everything(self):
        """Every address, on a StockBot that owns and saved something."""
        for method, addresses in (("GET", READ), ("POST", CHANGE)):
            for address, sent in addresses:
                self.holdings.all = [{"id": "lot1", "symbol": "GOOD", "qty": 5, "price": 400.0, "on": FRIDAY}]
                self.holdings.kept, self.holdings.sold = ["GOOD"], []
                with contextlib.suppress(FileNotFoundError):
                    os.remove(paths.run("web.log"))
                yield method, address, sent

    def test_a_refusal_anywhere_is_told_and_never_a_crash(self):
        self.save_scan()
        for refusal in (net.Blocked("Yahoo is limiting us (too many requests)", 429), net.Unavailable("no answer")):
            for name, function in self.functions():
                with mock.patch.object(self.fakes[name], function, side_effect=refusal):
                    for method, address, sent in self.call_everything():
                        with self.subTest(core=f"{name}.{function}", address=address, refusal=type(refusal).__name__):
                            api._trial.cache_clear()
                            asked = getattr(self.fakes[name], function)
                            asked.reset_mock()
                            status, body = api.answer(method, address, sent)
                            if status != 200:
                                self.assertEqual(status, 503)
                                self.assertIn("again", body["error"])
                                self.assertNotIn("429", body["error"])
                            elif asked.called and method == "GET" and address != "mine":
                                self.assertTrue(body["problems"], "a missing piece was not mentioned")
                            self.assertEqual(self.log(), "")

    def test_slowing_down_and_no_internet_are_told_apart(self):
        self.save_scan()
        for refusal, words in ((net.Blocked("429"), "Wait about 10 minutes"), (net.Unavailable("x"), "Check your internet connection")):
            self.scan.one = mock.Mock(side_effect=refusal)
            status, sentence = self.refused("POST", "check", symbol="GOOD")
            self.assertEqual(status, 503)
            self.assertIn(words, sentence)

    def test_my_stocks_fall_back_to_closing_prices(self):
        self.post("buy", **BUY)
        real = self.fakes["my_stocks"].overview

        def overview(live=True):
            if live:
                raise net.Blocked("no live prices")
            return real(live=False)

        self.fakes["my_stocks"].overview = overview
        page = self.get("mine")
        self.assertEqual((page["positions"][0]["qty"], page["live_source"]), (5, "last close"))

    def test_an_unreadable_purchase_file_is_not_shown_as_owning_nothing(self):
        self.save_scan()
        self.fakes["my_stocks"].overview = mock.Mock(side_effect=ValueError("holdings.json is damaged"))
        page = self.get("stock", symbol="GOOD")
        self.assertIsNone(page["mine"])
        self.assertIn("StockBot could not load your stocks just now.", page["problems"])
        home = self.get("home")
        self.assertEqual((home["counts"]["mine"], home["counts"]["needs_look"]), (None, None))
        self.assertIn("holdings.json is damaged", self.log())


class Changing(CoreTest):
    def setUp(self):
        super().setUp()
        self.save_scan()

    def test_a_purchase_remembers_what_stockbot_said(self):
        lot = self.post("buy", **BUY, note="  I like it ", charges="20")["lot"]
        self.assertEqual((lot["qty"], lot["price"], lot["on"], lot["note"], lot["charges"]), (5, 398.5, FRIDAY, "I like it", 20.0))
        self.assertEqual((lot["snapshot"]["verdict"], lot["snapshot"]["rank"], lot["snapshot"]["price_date"]), ("BUY", 98.0, FRIDAY))
        self.assertEqual(lot["snapshot"]["pillars"]["company"]["rank"], 98.0)

    def test_checking_one_stock_again(self):
        """The new answer is what the page, the search and a purchase use from then on."""
        self.assertEqual(self.get("stock", symbol="POOR")["stock"]["verdict"], "DON'T BUY")
        self.assertEqual(self.post("check", symbol="POOR")["stock"]["verdict"], "BUY")
        self.assertEqual(self.get("stock", symbol="POOR")["stock"]["verdict"], "BUY")
        self.assertEqual(self.get("search", q="poor")["results"][0]["verdict"], "BUY")
        self.assertEqual(self.post("buy", **{**BUY, "symbol": "POOR"})["lot"]["snapshot"]["verdict"], "BUY")
        self.save_scan(finished_at="2026-12-28T19:50:00+05:30")          # a new update knows better
        self.assertEqual(self.get("stock", symbol="POOR")["stock"]["verdict"], "DON'T BUY")
        self.assertIn("no longer on NSE's list", self.refused("POST", "check", symbol="GONE")[1])

    def test_a_check_with_old_facts_is_not_called_new(self):
        self.scan.one = lambda symbol: record(symbol, facts_date=MONDAY)
        self.assertEqual(self.post("check", symbol="POOR")["problems"], [])
        self.scan.one = lambda symbol: record(symbol, facts_date="2026-12-20")          # Yahoo refused this time
        self.assertIn("uses older ones", self.post("check", symbol="POOR")["problems"][0])

    def test_numbers_as_people_type_them(self):
        lot = self.post("buy", symbol="GOOD", qty=" 1,000 ", price="₹1,398.50", on=FRIDAY)["lot"]
        self.assertEqual((lot["qty"], lot["price"], lot["charges"]), (1000, 1398.5, 0.0))

    def test_what_cannot_be_a_purchase_is_refused(self):
        wrong = [("qty", v) for v in (None, 0, -5, 2.5, "five", "", True, "nan", "inf", [5], {}, 10**400, "1e999")]
        wrong += [("price", v) for v in (None, 0, -1, "", "NaN", False, float("inf"), [])]
        wrong += [("charges", v) for v in (-1, "free", True, float("nan"))]
        wrong += [("on", v) for v in (None, "", "24-12-2026", "2026-02-30", "2026-12-29", 20261224, "yesterday")]
        wrong += [("note", "x" * 501), ("symbol", "NOPE"), ("symbol", None)]
        for key, value in wrong:
            with self.subTest(key=key, value=str(value)[:20]):
                self.assertIn(self.refused("POST", "buy", **{**BUY, key: value})[0], (400, 404))
        self.assertEqual(self.holdings.all, [])

    def test_a_typing_mistake_is_questioned(self):
        """₹39 instead of ₹398 would later raise a false alarm, so it is asked about at once.
        ``holdings`` finds the mistakes, the page only has to pass them on."""
        self.assertEqual(self.post("buy", **BUY)["warnings"], [])
        self.holdings.odd = ["You wrote ₹39.85 for one share, but on 24 December 2026 it traded between ₹398 and ₹402."]
        self.assertEqual(self.post("buy", **{**BUY, "price": 39.85})["warnings"], self.holdings.odd)
        both = self.post("buy", **BUY)["warnings"]
        self.assertEqual(both[0], self.holdings.odd[0])
        self.assertIn("already written down exactly the same purchase", both[1])

    def test_a_purchase_is_kept_when_the_check_after_it_fails(self):
        self.prices.panel = mock.Mock(side_effect=RuntimeError("boom"))
        self.assertEqual(self.post("buy", **BUY)["warnings"], [])
        self.assertEqual(len(self.holdings.all), 1)

    def test_selling(self):
        self.post("buy", **BUY)
        self.assertEqual(self.refused("POST", "sell", **{**BUY, "qty": 6}),
                         (400, "You own 5 shares of GOOD, so you can't sell 6."))
        done = self.post("sell", **{**BUY, "qty": 2, "reason": "Needed the money"})
        self.assertEqual((done["ok"], done["sales"][0]["gain"], done["tax"]), (True, 10.0, {"tax_now": 68.0}))
        self.assertEqual(self.holdings.sold[0]["reason"], "Needed the money")

    def test_a_sale_is_kept_when_the_tax_is_not_known(self):
        self.post("buy", **BUY)
        self.fakes["tax"].estimate = mock.Mock(side_effect=ValueError("no tax rates for 2031"))
        self.assertIsNone(self.post("sell", **{**BUY, "qty": 1})["tax"])
        self.assertEqual(len(self.holdings.sold), 1)

    def test_correcting_and_removing(self):
        lot = self.post("buy", **BUY)["lot"]
        changed = self.post("lot/edit", id=lot["id"], qty="7", price=401, on="2026-12-23", surprise="x")["lot"]
        self.assertEqual((changed["qty"], changed["price"], changed["on"]), (7, 401.0, "2026-12-23"))
        self.assertNotIn("surprise", changed)
        for sent in ({"id": "nope", "qty": 5}, {"qty": 5}, {"id": lot["id"]}, {"id": lot["id"], "qty": 0}, {"id": 7, "qty": 5}):
            self.assertEqual(self.refused("POST", "lot/edit", **sent)[0], 400)
        self.assertEqual(self.refused("POST", "lot/delete", id="nope")[0], 400)
        self.assertEqual(self.post("lot/delete", id=lot["id"]), {"ok": True})
        self.assertEqual(self.holdings.all, [])

    def test_a_full_disk_is_told(self):
        for address, function in (("buy", "buy"), ("save", "save")):
            with mock.patch.object(self.holdings, function, side_effect=OSError(28, "No space left on device")):
                status, sentence = self.refused("POST", address, **BUY)
                self.assertEqual(status, 500)
                self.assertIn("disk is not full", sentence)
        self.assertIn("No space left on device", self.log())

    def test_an_update_that_is_running_is_told(self):
        self.scan.one = mock.Mock(side_effect=paths.AlreadyRunning("busy"))
        status, sentence = self.refused("POST", "check", symbol="GOOD")
        self.assertEqual(status, 409)
        self.assertIn("updating right now", sentence)


if __name__ == "__main__":
    unittest.main()
