"""
Prices that can be compared over time.

NSE's files hold each price as it was printed on the day. After a 1:1 bonus the
price halves while everyone owns twice as many shares, so an uncorrected chart
shows a 50% crash that nobody suffered. This module corrects for that, follows
stocks that changed their symbol, and hands out price tables. Everything is in
*today's* shares: price times shares owned now is right, also on the morning of
a split.

Older prices are corrected for
- splits, bonuses and mergers of shares (the number of shares changes),
- demergers, rights issues and dividends above a tenth of the price (part of the
  value left the company that day, and its owners got it separately).
Ordinary dividends are not corrected for, so prices match what a chart shows.

It reads what ``core/nse_daily.py`` saved. Only ``live()`` uses the internet.
"days" are trading days (rows), turnover is in ₹ crore, and a value that does not
exist is NaN. Safe to call from several threads: every table handed out is a copy.
"""

from __future__ import annotations

import os
import threading
from datetime import datetime, time, timedelta
from functools import cached_property

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc

from core import nse_daily, paths
from core.net import Unavailable

FIELDS = ("open", "high", "low", "close", "volume", "turnover", "delivery")

# Ordinary stocks may not move more than 20% in a day on NSE. Beyond these two
# limits something other than trading is usually behind the move.
JUMP_DOWN_PCT, JUMP_UP_PCT = -30.0, 45.0

_MORE_SHARES = ("split", "bonus")
_BIG_DIVIDEND = 0.10                       # share of the price
_LOAD_AT_LEAST = 400                       # trading days kept in memory
_LIVE_PATIENCE = 12                        # seconds before live() stops waiting for Yahoo
_OPENS, _CLOSES = time(9, 15), time(15, 30)

_lock = threading.Lock()
_held: _Book | None = None


# ── tables of prices ─────────────────────────────────────────────────────────
def last_date() -> str | None:
    """Newest saved trading day, ``YYYY-MM-DD``. None when nothing is saved."""
    dates = _book().dates
    return f"{dates[-1]:%Y-%m-%d}" if len(dates) else None


def panel(field: str = "close", days: int = 260, adjusted: bool = True) -> pd.DataFrame:
    """One field for every stock: a row per trading day (oldest first), a column per
    symbol, NaN where a stock did not trade. ``delivery`` is a percentage.

    Exchange-traded funds and rights entitlements are in here too, so pick the columns
    of ``universe.scan_list()`` before comparing stocks with each other.
    """
    book = _book(days)
    traded = ~np.isnan(book.raw["close"][-days:]).all(axis=0)
    return pd.DataFrame(book.values(field, adjusted)[-days:][:, traded], index=book.dates[-days:],
                        columns=pd.Index([s for s, yes in zip(book.symbols, traded) if yes], dtype="str"))


def history(symbol: str, days: int = 400) -> pd.DataFrame:
    """One stock's daily Open High Low Close Volume Turnover Delivery, corrected, only
    for days it traded. Empty when the stock is unknown."""
    book = _book(days)
    column = book.at.get(_current(symbol))
    if column is None:
        return pd.DataFrame(columns=[f.title() for f in FIELDS], index=pd.DatetimeIndex([]), dtype=float)
    traded = np.flatnonzero(~np.isnan(book.raw["close"][:, column]))[-days:]
    return pd.DataFrame({f.title(): book.values(f, True, column)[traded] for f in FIELDS},
                        index=book.dates[traded])


def latest() -> pd.DataFrame:
    """Every stock's newest day: close, prev_close, change_pct, volume, turnover_cr and
    date (text). A date older than ``last_date()`` means it did not trade that day."""
    return _book().latest.copy()


def index(name: str = "Nifty 500", days: int = 400) -> pd.Series:
    """Daily closing value of an NSE index. Empty when the name is unknown."""
    table = nse_daily.read_table(paths.market("index.parquet"))
    if table is None:
        return _series([], [], name)
    wanted = "".join(name.lower().split())
    names = [n for n in table["name"].unique().to_pylist() if "".join(n.lower().split()) == wanted]
    rows = table.filter(pc.is_in(table["name"], pa.array(names, pa.string()))).sort_by("date")
    return _series(rows["date"].to_pylist(), rows["close"].to_pylist(), name).iloc[-days:]


def fund(days: int = 800) -> pd.Series:
    """Daily price of UTI Nifty 50 Index Fund (direct plan, growth), a fund a person can
    really buy. It answers "what if the same money had gone into an index fund?"."""
    nav = paths.read_json(paths.market("fund.json"), {}).get("nav", {})
    return _series(list(nav), list(nav.values()), "UTI Nifty 50 Index Fund").sort_index().iloc[-days:]


# ── what happened to a company's shares ──────────────────────────────────────
def actions(symbol: str | None = None) -> list[dict]:
    """Splits, bonuses, demergers, rights issues, dividends and buybacks, oldest first,
    announced ones included. ``text`` is plain English.

    ``factor`` is what older prices are divided by, 1.0 when they are left alone.
    ``estimated`` is True where it was worked out from prices because NSE does not say.
    It is None when it cannot be known: the day lies ahead, or before the saved prices.
    """
    found = _book().actions
    if symbol is not None:
        return [dict(a) for a in found.get(_current(symbol), [])]
    return sorted((dict(a) for some in found.values() for a in some),
                  key=lambda a: (a["ex_date"], a["symbol"]))


def split_factor(symbol: str, since: str) -> float:
    """Shares owned now for each share owned on ``since``: 2.0 after a 1:1 bonus.

    Someone who bought on the ex-date itself already paid the lower price, so that day
    does not count. A demerger does not change how many shares someone owns.
    """
    factor = 1.0
    for action in _since(symbol, since):
        if action["kind"] in _MORE_SHARES:
            factor *= action["factor"]
    return factor


def price_factor(symbol: str, since: str) -> float | None:
    """Divide a price paid on ``since`` by this to compare it with today's price.

    Unlike ``split_factor`` it also counts value that left the company, so a demerger
    does not look like a loss. None when the company was split up on a day StockBot has
    no prices for: then the two prices cannot be compared at all.
    """
    factor = 1.0
    for action in _since(symbol, since):
        if action["factor"] is None and action["kind"] == "demerger":
            return None
        factor *= action["factor"] or 1.0
    return factor


def _since(symbol: str, since: str) -> list[dict]:
    today = paths.today_ist().isoformat()
    return [a for a in actions(symbol) if str(since)[:10] < a["ex_date"] <= today]


def jumps(symbol: str) -> list[dict]:
    """Big one-day moves that nothing NSE lists explains: ``{"date", "move_pct"}``.

    Either real news, or an event NSE left out. Prices from before such a day may not be
    comparable with prices after it, so a loss that depends on one should be checked by a
    person before anyone acts on it.
    """
    moves = history(symbol)["Close"].pct_change() * 100
    return [{"date": f"{day:%Y-%m-%d}", "move_pct": round(float(move), 1)}
            for day, move in moves.items() if move <= JUMP_DOWN_PCT or move >= JUMP_UP_PCT]


# ── the price right now ──────────────────────────────────────────────────────
def live(symbols) -> dict[str, dict]:
    """The newest price of each stock: ``price``, ``change_pct`` (since the close before),
    ``at`` (when it was traded), ``source`` and ``stale``.

    Yahoo is asked once for all of them, and only when it can know more than NSE's saved
    files. Where it refuses or does not know a stock, the saved closing price is used.
    ``source`` says what the number *is*: "live" while the market is open, otherwise "last
    close". ``stale`` is True when the market has traded since. A stock that nobody has a
    price for is left out.
    """
    from core import nse_calendar

    asked = {s: _current(s) for s in symbols}
    now, book = paths.now_ist(), _book()
    newest, is_open = _newest_session(now), nse_calendar.market_status(now)["open"]
    up_to_date = not is_open and last_date() == newest
    quotes = _ask_yahoo([s for s in dict.fromkeys(asked.values()) if not up_to_date or s not in book.at])
    out = {}
    for symbol, current in asked.items():
        found = _from_yahoo(quotes.get(current), current, book) or _from_nse(current, book)
        if found:
            day = found["at"][:10]
            out[symbol] = {**found, "source": "live" if is_open and day == newest else "last close",
                           "stale": day < newest}
    return out


def _newest_session(now: datetime) -> str:
    """The newest day on which the market has opened."""
    from core import nse_calendar

    day = now.date() if now.time() >= _OPENS else now.date() - timedelta(days=1)
    while not nse_calendar.is_trading_day(day):
        day -= timedelta(days=1)
    return day.isoformat()


def _ask_yahoo(symbols: list[str]) -> dict[str, dict]:
    """Yahoo's answers, as far as it gives any. The rest of StockBot may have been told to
    wait for minutes, but a person looking at a page should not be."""
    from core import yahoo

    quotes: dict[str, dict] = {}
    give_up = threading.Event()
    timer = threading.Timer(_LIVE_PATIENCE, give_up.set)
    timer.daemon = True
    timer.start()
    try:
        for i in range(0, len(symbols), 100):      # so a refusal keeps the answers before it
            quotes |= yahoo.quotes(symbols[i:i + 100], stop=give_up, timeout=_LIVE_PATIENCE / 2 - 1)
    except Unavailable:
        pass
    finally:
        timer.cancel()
    return quotes


def _from_yahoo(quote: dict | None, symbol: str, book: _Book) -> dict | None:
    """Yahoo's price, if it is from a day NSE's saved files do not have yet."""
    quote = quote or {}
    price, seconds = quote.get("regularMarketPrice"), quote.get("regularMarketTime")
    if not price or not seconds:
        return None
    at = datetime.fromtimestamp(seconds, paths.IST)
    day, before = at.date().isoformat(), quote.get("regularMarketPreviousClose")
    if symbol in book.at:
        saved = book.latest.loc[symbol]
        if day <= saved["date"]:
            return None
        if before and abs(before / book.last_printed(symbol) - 1) < 0.002:
            before = saved["close"]                # Yahoo does not correct it on the day of a split
        if any(a["kind"] == "demerger" and a["ex_date"] == day for a in book.actions.get(symbol, [])):
            before = quote.get("regularMarketOpen") or before
    return {"price": round(float(price), 2), "change_pct": _two((price / before - 1) * 100) if before else None,
            "at": at.isoformat(timespec="seconds")}


def _from_nse(symbol: str, book: _Book) -> dict | None:
    if symbol not in book.at:
        return None
    saved = book.latest.loc[symbol]
    return {"price": _two(saved["close"]), "change_pct": _two(saved["change_pct"]),
            "at": f"{saved['date']}T{_CLOSES:%H:%M:%S}+05:30"}


# ── the prices held in memory ────────────────────────────────────────────────
class _Book:
    """The saved files lined up as one table per field, trading days by stocks, with what
    is needed to correct them. ``raw`` holds the numbers as NSE printed them."""

    def __init__(self, days: int):
        self.stamp = _stamp()
        files = nse_daily.month_files()
        tables, seen = [], 0
        while files and seen < days:
            table = nse_daily.read_table(files.pop())
            if table is not None:
                tables.append(table)
                seen += len(table["date"].unique())
        self.has_all = not files
        self.dates = pd.DatetimeIndex([]).as_unit("ns")
        self.symbols: list[str] = []
        self.raw = {f: np.empty((0, 0)) for f in (*FIELDS, "prev_close")}
        if tables:
            self._line_up(pa.concat_tables(tables, promote_options="permissive"))
            for field in ("open", "high", "low", "close", "prev_close"):       # a price of 0 is a mistake in NSE's file
                self.raw[field] = np.where(self.raw[field] > 0, self.raw[field], np.nan)
        self._follow_renames()
        self.at = {s: i for i, s in enumerate(self.symbols)}
        self.actions = _saved_actions()
        self._find_unlisted_splits()
        # Older prices are divided by the first, older volumes multiplied by the second.
        self.price_by = np.ones((len(self.dates), len(self.symbols)))
        self.shares_by = np.ones_like(self.price_by)
        for symbol, found in self.actions.items():
            if symbol in self.at:
                self._correct(self.at[symbol], found)

    def _line_up(self, table: pa.Table) -> None:
        dates, row = np.unique(table["date"].to_numpy(), return_inverse=True)
        names = table["symbol"].combine_chunks().dictionary_encode()
        column = names.indices.to_numpy()
        self.dates = pd.DatetimeIndex(dates).as_unit("ns")
        self.symbols = names.dictionary.to_pylist()
        for field in self.raw:
            self.raw[field] = np.full((len(dates), len(self.symbols)), np.nan)
            self.raw[field][row, column] = table[field].to_numpy()

    def _follow_renames(self) -> None:
        """Give a stock the days it traded under earlier symbols."""
        at = {s: i for i, s in enumerate(self.symbols)}
        for new, former in _renames(self.symbols).items():
            if new not in at:
                at[new] = len(self.symbols)
                self.symbols.append(new)
                self.raw = {f: np.column_stack([grid, np.full(len(grid), np.nan)]) for f, grid in self.raw.items()}
            for old in former:
                until = self._carries_on(at[old], at[new])
                for grid in self.raw.values():
                    grid[:until, at[new]] = grid[:until, at[old]]
                    grid[:until, at[old]] = np.nan
        used = ~np.isnan(self.raw["close"]).all(axis=0)
        self.symbols = [s for s, yes in zip(self.symbols, used) if yes]
        self.raw = {f: grid[:, used] for f, grid in self.raw.items()}

    def _carries_on(self, old: int, new: int) -> int:
        """How many days of the old symbol belong to the new one: all of them, or none.

        NSE can give a free symbol to another company. When both symbols have prices from
        the same time, only the next close NSE prints can tell: the new symbol carries on
        if that is the old one's last price. What it had before then is somebody else's.
        """
        close = self.raw["close"]
        traded = np.flatnonzero(~np.isnan(close[:, old]))
        until = traded[-1] + 1 if len(traded) else 0
        if np.isnan(close[:until, new]).all():
            return until
        after = np.flatnonzero(~np.isnan(close[until:, new]))
        same = len(after) and abs(self.raw["prev_close"][until + after[0], new] - close[until - 1, old]) < 0.006
        return until if same else 0

    def _find_unlisted_splits(self) -> None:
        """NSE's list leaves out most mergers of shares, where ten old shares become one.
        The daily file gives them away: the previous close it prints is suddenly ten times
        the price the stock last traded at."""
        printed = self.raw["prev_close"]
        last = pd.DataFrame(self.raw["close"]).ffill().shift().to_numpy()
        with np.errstate(divide="ignore"):
            grew = printed / last
        self.raw["prev_close"] = np.where(np.isnan(last), printed, last)
        for row, column in np.argwhere((grew > 1.6) | (grew < 0.6)):
            symbol, day = self.symbols[column], f"{self.dates[row]:%Y-%m-%d}"
            merged = grew[row, column] > 1
            times = grew[row, column] if merged else 1 / grew[row, column]
            whole = round(times)
            traded = np.flatnonzero(~np.isnan(self.raw["close"][:row, column]))
            since = f"{self.dates[traded[-1]]:%Y-%m-%d}"
            known = self.actions.setdefault(symbol, [])
            if abs(times / whole - 1) > 0.005 or any(
                    a["kind"] in _MORE_SHARES and since < a["ex_date"] <= day for a in known):
                continue
            known.append({
                "symbol": symbol, "ex_date": day, "kind": "split", "estimated": True, "nse_text": None,
                "factor": 1 / whole if merged else float(whole),
                "text": f"Shares combined: every {whole} shares became 1" if merged
                        else f"Share split: every 1 share became {whole}"})
            known.sort(key=lambda a: a["ex_date"])

    def _correct(self, column: int, found: list[dict]) -> None:
        """Work one stock's actions into the corrections. Splits go first, because value lost
        on the same day is measured in the new, smaller shares."""
        today = paths.today_ist().isoformat()
        traded = np.flatnonzero(~np.isnan(self.raw["close"][:, column]))
        before = self.raw["prev_close"][:, column]
        for action in sorted(found, key=lambda a: a["kind"] not in _MORE_SHARES):
            day = pd.Timestamp(action["ex_date"])
            if action["ex_date"] > today:
                continue
            start = int(self.dates.searchsorted(day))
            first = next(iter(traded[traded >= start]), None)      # its first day at the new price
            if first is not None and first == traded[0] and self.dates[first] > day:
                continue                                           # it happened before the saved prices
            if first is not None and action["kind"] not in _MORE_SHARES:
                self._measure(action, was=before[first], opened=self.raw["open"][first, column])
            factor = action["factor"]
            if factor is None or factor == 1:
                continue
            self.price_by[:start, column] *= factor
            if action["kind"] in _MORE_SHARES:
                self.shares_by[:start, column] *= factor
            if first is not None:
                before[first] /= factor

    @staticmethod
    def _measure(action: dict, was: float, opened: float) -> None:
        """Set ``factor`` for value that left the company: the price before, divided by what
        the rest is worth."""
        if action["kind"] == "demerger":
            left = opened                          # NSE finds it in a special session before the market opens
        elif action["kind"] == "rights" and action.get("price"):
            new, held = action["new"], action["held"]
            left = (was * held + action["price"] * new) / (held + new)
        elif action["kind"] == "dividend" and _BIG_DIVIDEND * was <= (action.get("amount") or 0) < was:
            left = was - action["amount"]
        else:
            return
        if left > 0 and np.isfinite(was):
            action.update(factor=max(1.0, float(was / left)), estimated=True)

    def values(self, field: str, adjusted: bool, column=slice(None)) -> np.ndarray:
        if field not in FIELDS:
            raise ValueError(f"unknown price field {field!r}, choose one of {', '.join(FIELDS)}")
        raw = self.raw[field][:, column]
        if adjusted and field in ("open", "high", "low", "close"):
            return raw / self.price_by[:, column]
        if adjusted and field == "volume":
            return raw * self.shares_by[:, column]
        return raw.copy()

    def last_printed(self, symbol: str) -> float:
        close = self.raw["close"][:, self.at[symbol]]
        return float(close[~np.isnan(close)][-1])

    @cached_property
    def latest(self) -> pd.DataFrame:
        columns = ["close", "prev_close", "change_pct", "volume", "turnover_cr", "date"]
        if not self.symbols:
            return pd.DataFrame(columns=columns)
        rows, every = np.arange(len(self.dates))[:, None], np.arange(len(self.symbols))
        last = np.where(np.isnan(self.raw["close"]), -1, rows).max(axis=0)
        close = self.raw["close"][last, every] / self.price_by[last, every]
        # On a stock's first day this is its issue price, which NSE compares with too.
        before = self.raw["prev_close"][last, every] / self.price_by[last, every]
        before = np.where(before > 0, before, np.nan)
        return pd.DataFrame({
            "close": close, "prev_close": before, "change_pct": (close / before - 1) * 100,
            "volume": self.raw["volume"][last, every] * self.shares_by[last, every],
            "turnover_cr": self.raw["turnover"][last, every], "date": self.dates[last].strftime("%Y-%m-%d"),
        }, index=pd.Index(self.symbols, name="symbol", dtype="str"), columns=columns)


def _book(days: int = _LOAD_AT_LEAST) -> _Book:
    """The prices in memory, loaded again when a saved file or the date changed."""
    global _held
    with _lock:
        if _held is None or _held.stamp != _stamp() or (len(_held.dates) < days and not _held.has_all):
            _held = _Book(max(days, _LOAD_AT_LEAST))
        return _held


def _stamp() -> tuple:
    found: list = [paths.today_ist()]              # a split counts from the morning of its day
    for path in (*nse_daily.month_files(), paths.market("actions.json"), paths.data("universe.json")):
        try:
            info = os.stat(path)
            found.append((path, info.st_mtime_ns, info.st_size))
        except OSError:
            found.append(path)
    return tuple(found)


def _saved_actions() -> dict[str, list[dict]]:
    """Company actions by today's symbol, each one once, oldest first."""
    out: dict[str, dict[tuple, dict]] = {}
    for a in paths.read_json(paths.market("actions.json"), {}).get("actions", []):
        symbol = _current(a["symbol"])
        out.setdefault(symbol, {})[a["ex_date"], a["kind"], a["text"]] = {**a, "symbol": symbol, "estimated": False}
    return {s: sorted(found.values(), key=lambda a: a["ex_date"]) for s, found in out.items()}


# ── symbols and small helpers ────────────────────────────────────────────────
def _current(symbol: str) -> str:
    """The symbol a stock has today."""
    from core import universe

    return universe.resolve(paths.bare(symbol))


def _renames(symbols: list[str]) -> dict[str, list[str]]:
    """Today's symbol -> its earlier symbols that have saved prices, newest first."""
    from core import universe

    have = set(symbols)
    renamed = {now for s in symbols if (now := _current(s)) != s}
    return {new: [old for old in universe.former_names(new) if old in have] for new in renamed}


def _series(days: list, values: list, name: str) -> pd.Series:
    return pd.Series(values, index=pd.DatetimeIndex(days).as_unit("ns"), name=name, dtype=float)


def _two(value: float) -> float | None:
    """Rounded to two decimals, None when there is no number."""
    return round(float(value), 2) if np.isfinite(value) else None
