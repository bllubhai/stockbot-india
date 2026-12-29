"""
One update, from start to finish: the list of stocks, their prices, the facts
about every company, and a final answer for each.

Everything that is downloaded is kept as it arrives, so an update that is stopped
or blocked halfway loses nothing: the next one carries on where it left off. An
update that reached too few companies never replaces a good one.

``python -m core.scan`` runs an update on its own and writes its progress to
``data/run/progress.json``, which the page reads.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
import time
from datetime import date, timedelta

from core import paths, rules
from core.net import Unavailable

SCHEMA = 3
ENOUGH = 0.9                               # share of the list that must have an answer
_CLOSER_LOOK_FROM = 88                     # rank from which a stock could become a BUY
_DAYS = 300                                # sessions of prices read; a year is about 248

# step -> (what the owner reads, share of the whole bar)
_STEPS = {
    "list": ("Checking NSE's list for new stocks", 2),
    "prices": ("Getting the latest prices", 8),
    "facts": ("Reading company facts", 40),
    "years": ("Reading yearly accounts", 33),
    "judge": ("Comparing every stock", 3),
    "gaps": ("Looking for missing facts", 5),
    "owners": ("Checking pledged shares", 9),
}


# ── progress ─────────────────────────────────────────────────────────────────
class _Progress:
    """Turns "120 of 2,400" into a bar, a sentence and a guess at the time left."""

    def __init__(self, tell=None):
        self.tell = tell
        self.started_at = paths.stamp()
        self._saved = 0.0
        self.step("list")

    def step(self, key: str) -> None:
        names = list(_STEPS)
        self.key = key
        self.before = sum(_STEPS[n][1] for n in names[:names.index(key)])
        self.began = time.monotonic()
        self.first = None
        self(0, 1)

    def __call__(self, done: int, total: int, text: str | None = None) -> None:
        name, share = _STEPS[self.key]
        total = max(int(total or 1), 1)
        done = min(int(done or 0), total)
        self._show({"running": True, "step": text or name, "done": done, "total": total,
                    "pct": round(self.before + share * done / total, 1),
                    "seconds_left": self._left(done, total, share), "message": None, "ok": None,
                    "started_at": self.started_at, "finished_at": None}, force=done in (0, total))

    def _left(self, done, total, share):
        # Work that was already done (saved from last time) is skipped at once, so the
        # speed is measured from the first real step, not from the start.
        now = time.monotonic()
        if self.first is None:
            self.first = (done, now)
        did, took = done - self.first[0], now - self.first[1]
        if did < 5 or took < 5:
            return None
        rest = (total - done) * took / did
        later = 100 - self.before - share
        return int(rest + later * 1.5)

    def finish(self, ok: bool, message: str) -> None:
        self._show({"running": False, "step": "", "done": 1, "total": 1, "pct": 100,
                    "seconds_left": 0, "message": message, "ok": ok,
                    "started_at": self.started_at, "finished_at": paths.stamp()}, force=True)

    def _show(self, state: dict, force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - self._saved < 0.25:
            return
        self._saved = now
        try:
            paths.write_json(paths.run("progress.json"), state)
        except OSError:
            pass                            # a progress bar must never stop an update
        if self.tell:
            self.tell(state)


def progress_now() -> dict:
    """How the running update is doing, or how the last one ended."""
    state = paths.read_json(paths.run("progress.json")) or {
        "running": False, "step": "", "done": 0, "total": 0, "pct": 0, "seconds_left": None,
        "message": None, "ok": None, "started_at": None, "finished_at": None}
    if state["running"] and not paths.is_running():
        state |= {"running": False, "ok": False, "seconds_left": None,
                  "message": "The last update stopped early. What it had read is kept."}
    return state


# ── the update ───────────────────────────────────────────────────────────────
def run(progress=None, stop=None) -> dict:
    """Update everything and return the new scan.

    ``progress(state)`` is called as it goes, ``stop`` is a ``threading.Event``:
    once set, no more is downloaded and the answers are worked out from what
    there is. Raises ``paths.AlreadyRunning`` when an update is under way.
    """
    with paths.only_one("scan"):
        bar = _Progress(progress)
        try:
            scan, message = _update(bar, stop or threading.Event())
        except Unavailable as e:
            bar.finish(False, str(e))
            raise
        except BaseException:
            bar.finish(False, "The update stopped early. What it had read is kept.")
            raise
        bar.finish(scan["complete"], message)
        return scan


def _update(bar: _Progress, stop: threading.Event) -> tuple[dict, str]:
    from core import (bank_quality, decide, factors, fundamentals, nse_announcements, nse_calendar,
                      nse_daily, prices, surveillance, track, universe)

    started, old, problems = paths.stamp(), latest(), _Problems()
    attempt = problems.attempt

    # 1. The list
    changes = attempt(universe.refresh) or {}
    for i, module in enumerate((surveillance, nse_calendar, nse_announcements), 1):
        bar(i, 4)
        if not stop.is_set():
            attempt(module.refresh)
    listed = universe.all_stocks()
    if not listed:
        raise Unavailable("NSE's list of stocks could not be loaded. Check your internet and try again.")

    # 2. Prices
    bar.step("prices")
    attempt(nse_daily.catch_up, progress=bar, stop=stop)
    if not prices.last_date():
        raise Unavailable("No share prices could be downloaded. Check your internet and try again.")

    # 3. Facts, the most important companies first in case we are cut off
    bar.step("facts")
    owned = _followed(listed)
    symbols = _in_order(set(universe.scan_list()) | owned, listed, owned)
    if not stop.is_set():
        attempt(fundamentals.refresh, symbols, progress=bar, stop=stop)
    bar.step("years")
    if not stop.is_set():
        attempt(fundamentals.refresh_years, symbols, progress=bar, stop=stop)

    # 4. A first answer for everyone
    bar.step("judge")
    lend = [s for s, record in fundamentals.get_many(symbols).items() if factors.kind(record["fields"]) in ("bank", "lender")]
    if not stop.is_set():
        attempt(bank_quality.refresh, lend, progress=bar, stop=stop)
    market = _Market()
    rows = {s: market.row(listed[s], record) for s, record in _with_facts(symbols)}
    judged = decide.judge(list(rows.values()))

    # 5. What costs more time is only asked where it can change the answer, and for owned stocks
    def look_closer(step: str, ask, codes: set[str]) -> None:
        nonlocal judged
        bar.step(step)
        wanted = [r["symbol"] for r in judged if r["symbol"] in owned
                  or (r["rank"] or 0) >= _CLOSER_LOOK_FROM and r["code"] in codes]
        if wanted and not stop.is_set():
            attempt(ask, wanted, progress=bar, stop=stop)
            rows.update((s, market.row(listed[s], record)) for s, record in _with_facts(wanted))
            judged = decide.judge(list(rows.values()))

    look_closer("gaps", fundamentals.fill_gaps, {"OK", "NOT_BEST", "NO_DATA", "LENDER"})
    look_closer("owners", fundamentals.refresh_pledges, {"OK"})

    scan = _scan(judged, changes, old, problems, started, stopped=stop.is_set())
    kept = _save(scan, old)
    if scan["complete"]:
        track.log(scan)
    return scan, _message(scan, kept)


class _Problems:
    """Downloads that failed. They are told to the owner, and never stop an update."""

    def __init__(self):
        self.notes: list[str] = []
        self.blocked = False

    def attempt(self, work, *args, **kw):
        try:
            answer = work(*args, **kw)
        except Unavailable as e:
            self.notes.append(str(e))
            return None
        self.blocked |= bool(answer.get("blocked"))
        if answer.get("note"):
            self.notes.append(answer["note"])
        return answer


def _followed(listed) -> set[str]:
    """Stocks the owner has or saved. They are always checked, and looked at closely."""
    from core import holdings, universe
    names = {lot["symbol"] for lot in holdings.lots()} | set(holdings.saved())
    return {universe.resolve(n) for n in names} & set(listed)


def _in_order(symbols, listed, owned) -> list[str]:
    """Owned and saved first, then the Nifty 500, then by money traded."""
    from core import prices
    traded = prices.latest()["turnover_cr"].fillna(0).to_dict()
    return sorted(symbols, key=lambda s: (s not in owned, not listed[s].get("nifty500"), -traded.get(s, 0), s))


def _with_facts(symbols):
    """Each symbol with what is known about the company, or None."""
    from core import fundamentals
    facts = fundamentals.get_many(symbols)
    return [(s, facts.get(s)) for s in symbols]


# ── one record per stock ─────────────────────────────────────────────────────
class _Market:
    """The prices of all stocks, loaded once, and the record of each stock made from them."""

    def __init__(self):
        from core import decide, prices, surveillance
        self.frames = {f: prices.panel(f, _DAYS) for f in ("open", "high", "low", "close", "volume", "turnover")}
        closes, traded = self.frames["close"], self.frames["volume"].gt(0)
        self.newest = closes.index[-1]
        self.trend = decide.trend_inputs(closes).to_dict("index")
        self.traded_newest = traded.iloc[-1].to_dict()
        self.traded_lately = traded.iloc[-rules.section("buy")["min_sessions"]:].sum().to_dict()
        self.normal_day = self.frames["turnover"].iloc[-60:].median().to_dict()
        self.flags_checked = surveillance.checked_at() is not None

    def row(self, entry: dict, record: dict | None) -> dict:
        """Everything known about one stock, ready to be judged."""
        from core import bank_quality, decide, factors, fundamentals, nse_announcements, plain_names, surveillance
        symbol, record = entry["symbol"], record or {}
        fields, hist = record.get("fields") or {}, self._history(symbol)
        kind = factors.kind(fields)
        bank = bank_quality.get(symbol) if kind in ("bank", "lender") else None
        price = float(hist["Close"].iloc[-1]) if len(hist) else None
        shares = fields.get("shares")
        worth = shares * price if shares and price else fields.get("market_cap")
        worth = worth / 1e7 if worth else None
        turnover = _number(self.normal_day.get(symbol))
        return {
            "symbol": symbol, "name": entry["name"], "series": entry["series"], "isin": entry.get("isin"),
            "sector": plain_names.sector(fields.get("sector")), "kind": kind,
            "industry": plain_names.industry(fields.get("industry") or entry.get("industry")),
            "listed_on": entry.get("listed_on"), "nifty500": bool(entry.get("nifty500")),
            "price": price, "price_date": f"{hist.index[-1]:%Y-%m-%d}" if len(hist) else None,
            "change_1d": _change(hist), **paths.plain(self.trend.get(symbol, {})),
            "traded_today": bool(self.traded_newest.get(symbol)), "traded_126": int(self.traded_lately.get(symbol, 0)),
            "market_cap_cr": worth, "size": decide.size(worth), "turnover_cr": turnover, "selling": decide.selling(turnover),
            "fields": fields, "completeness": record.get("completeness", 0), "missing": record.get("missing", []),
            "facts_date": (record.get("fetched_at") or "")[:10] or None, "figures_to": record.get("figures_to"),
            "factors": factors.score_all(fields, hist, bank) if record else {},
            "years": fundamentals.years(symbol), "pledge": fundamentals.pledge(symbol), "bank": bank,
            "flags": surveillance.flags(symbol), "flags_checked": self.flags_checked,
            "serious": nse_announcements.serious(symbol),
        }

    def _history(self, symbol: str):
        import pandas as pd
        names = ("open", "high", "low", "close", "volume")
        if symbol not in self.frames["close"]:
            return pd.DataFrame(columns=[n.title() for n in names])
        return pd.DataFrame({n.title(): self.frames[n][symbol] for n in names}).dropna(subset=["Close"])


def _number(value):
    return None if value is None or value != value else float(value)


def _change(hist):
    if len(hist) < 2:
        return None
    return float((hist["Close"].iloc[-1] / hist["Close"].iloc[-2] - 1) * 100)


# ── saving ───────────────────────────────────────────────────────────────────
def _scan(judged, changes, old, problems, started, stopped) -> dict:
    from core import prices, universe
    without = [r["symbol"] for r in judged if not r["facts_date"] or r["price"] is None]
    share = 1 - len(without) / max(len(judged), 1)
    complete = share >= ENOUGH
    note = None
    if not complete:
        why = " before it was stopped" if stopped else ", because Yahoo limited the requests" if problems.blocked else ""
        note = f"StockBot could only check {share:.0%} of the stocks{why}. Update again: it carries on where it stopped."
    elif problems.notes:
        note = " ".join(dict.fromkeys(problems.notes))
    since = (old or {}).get("price_date")
    joined = universe.added_since((date.fromisoformat(since) + timedelta(days=1)).isoformat()) if since else []
    moves = [r["change_1d"] for r in judged if r["nifty500"] and r["change_1d"] is not None]
    return {
        "schema": SCHEMA, "rules": rules.name(), "started_at": started, "finished_at": paths.stamp(),
        "price_date": prices.last_date(), "complete": complete,
        "coverage": {"listed": changes.get("count") or len(judged), "judged": len(judged) - len(without),
                     "no_answer": without, "note": note},
        "universe": {"added": [s["symbol"] for s in joined], "renamed": changes.get("renamed", []),
                     "removed": changes.get("removed", [])},
        "market": _market(moves),
        "stocks": judged,
    }


def _market(moves) -> dict:
    """The market in one sentence, so a bad day is not mistaken for a bad stock."""
    from core import prices
    index = prices.index("Nifty 500", 10).dropna()
    change = float((index.iloc[-1] / index.iloc[-2] - 1) * 100) if len(index) > 1 else None
    rising = round(100 * sum(m > 0 for m in moves) / len(moves)) if moves else None
    if change is None or rising is None:
        return {"nifty500_1d": change, "rising_pct": rising, "text": None}
    way = "rose" if change > 0.05 else "fell" if change < -0.05 else "barely moved"
    size = f" {abs(change):.1f}%" if way != "barely moved" else ""
    return {"nifty500_1d": change, "rising_pct": rising,
            "text": f"The 500 biggest companies together {way}{size} that day, and {rising}% of them went up."}


def _save(scan: dict, old: dict | None) -> bool:
    """Keep the scan, unless it reached too few companies and a good one exists."""
    if not scan["complete"] and old and old["complete"]:
        paths.write_json(paths.run("incomplete_scan.json"), scan)
        return False
    paths.write_json(paths.data("last_scan.json"), scan)
    return True


def _message(scan: dict, kept: bool) -> str:
    buys = sum(r["verdict"] == "BUY" for r in scan["stocks"])
    if not kept:
        return f"{scan['coverage']['note']} Until then you see the last full check."
    if not scan["complete"]:
        return scan["coverage"]["note"]
    return f"Up to date. {scan['coverage']['judged']:,} stocks checked, {buys} say BUY."


# ── reading the newest scan ──────────────────────────────────────────────────
_cache: dict = {"stamp": None, "scan": None, "stocks": {}}
_cache_lock = threading.Lock()


def latest() -> dict | None:
    """The newest saved scan, or None before the first one."""
    path = paths.data("last_scan.json")
    try:
        info = os.stat(path)
    except OSError:
        return None
    mark = (path, info.st_mtime_ns, info.st_size)
    with _cache_lock:
        if _cache["stamp"] != mark:
            scan = paths.read_json(path)
            good = isinstance(scan, dict) and scan.get("schema") == SCHEMA
            _cache.update(stamp=mark, scan=scan if good else None,
                          stocks={r["symbol"]: r for r in scan["stocks"]} if good else {})
        return _cache["scan"]


def stocks() -> dict[str, dict]:
    """Every stock of the newest scan, by symbol."""
    latest()
    return _cache["stocks"]


def is_due() -> bool:
    """True when NSE has published prices that the newest scan does not have."""
    from core import nse_calendar
    scan = latest()
    return scan is None or not scan["complete"] or scan["price_date"] < nse_calendar.last_session().isoformat()


def one(symbol: str) -> dict:
    """Judge one stock again now, with fresh facts, against everyone in the newest scan."""
    from core import bank_quality, decide, factors, fundamentals, nse_announcements, surveillance, universe

    symbol = universe.resolve(paths.bare(symbol))
    entry = universe.get(symbol)
    if entry is None:
        raise LookupError(f"NSE has no stock called {symbol}.")
    problems = _Problems()
    for refresh in (surveillance.refresh, nse_announcements.refresh):
        problems.attempt(refresh)
    problems.attempt(fundamentals.refresh, [symbol], max_age_days=0)
    for refresh in (fundamentals.refresh_years, fundamentals.fill_gaps, fundamentals.refresh_pledges):
        problems.attempt(refresh, [symbol])
    record = fundamentals.get(symbol)
    if record is None:
        raise Unavailable("The facts about this company could not be read just now. Try again in a few minutes.")
    if factors.kind(record["fields"]) in ("bank", "lender"):
        problems.attempt(bank_quality.refresh, [symbol])
    row = _Market().row(entry, fundamentals.get(symbol))
    others = [r for s, r in stocks().items() if s != symbol]
    answer = next(r for r in decide.judge([*others, row]) if r["symbol"] == symbol)

    scan = latest()
    if scan and not paths.is_running():
        kept = [r for r in scan["stocks"] if r["symbol"] != symbol]
        paths.write_json(paths.data("last_scan.json"), {**scan, "stocks": [*kept, answer]})
    return answer


# ── updating in its own process, for the page ────────────────────────────────
_child: subprocess.Popen | None = None


def start_in_background() -> bool:
    """Start an update next to the page. False when one is already running."""
    global _child
    if paths.is_running():
        return False
    with open(paths.run("scan.log"), "w", encoding="utf-8") as log:
        _child = subprocess.Popen([sys.executable, "-m", "core.scan"], cwd=paths.ROOT, stdin=subprocess.DEVNULL,
                                  stdout=log, stderr=log, env={**os.environ, "STOCKBOT_DATA": paths.data()})
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and _child.poll() is None and not paths.is_running():
        time.sleep(0.05)
    return True


def stop_background() -> None:
    """Ask the update started from the page to finish with what it has."""
    if _child is not None and _child.poll() is None:
        _child.terminate()
        try:
            _child.wait(timeout=60)
        except subprocess.TimeoutExpired:
            _child.kill()


def main() -> int:
    stop = threading.Event()
    for name in (signal.SIGINT, signal.SIGTERM):
        signal.signal(name, lambda *_: stop.set())
    try:
        run(stop=stop)
    except paths.AlreadyRunning as e:
        print(e, file=sys.stderr)
        return 1
    except Unavailable as e:
        print(e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
