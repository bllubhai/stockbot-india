"""
What the owner bought and sold, and what it is worth now.

"Buy" in StockBot only writes down a purchase made in the broker's app. Nobody else keeps
this list, so two things matter more here than anywhere else.

It must never get lost. ``data/private/holdings.json`` is replaced in one step, and
``data/private/log.jsonl`` gets a line for every change and is only ever added to. A damaged
list is moved aside, never overwritten, and built again from the log. The page and a Terminal
window may save at the same moment: changes are made one at a time.

It must never count wrongly. Purchases and sales are kept exactly as they were typed. What is
owned now is worked out on every look, by going through purchases, splits, bonus shares and
sales in the order they happened: 10 shares bought at ₹1,000 are 20 shares at ₹500 after a
1:1 bonus. So a split that NSE lists late, or a mistake that is corrected later, cannot leave
wrong numbers behind. "Today's shares" below means: counted after all splits so far.
"""

from __future__ import annotations

import contextlib
import json
import os
import threading
import time
import uuid
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from datetime import date, timedelta

from core import paths
from core.factors import grouped, number

_PATIENCE = 10                             # seconds to wait while another window saves
_NOTICE_DAYS = 14                          # how long the owner is told about a repaired list
_OLDEST = date(1990, 1, 1)                 # an earlier purchase is a mistyped year
_IPO_DAYS = 14                             # shares from an IPO arrive this long before the first trading day
_MAY_DIFFER = 0.10                         # how far beyond a day's prices a typed price is still believed ...
_MAY_DIFFER_LATER = 0.30                   # ... and when only an earlier day's prices are known
_FUND_TOO_OLD = 7                          # days without a new fund price until it says nothing about today
_YEAR = 365

_MORE_SHARES = ("split", "bonus")
_TABLES = ("lots", "sales", "saved")

_writing = threading.Lock()


# ── writing down ─────────────────────────────────────────────────────────────
def buy(symbol: str, qty, price, on, note: str = "", charges: float = 0.0, snapshot: dict | None = None) -> dict:
    """Write down one purchase. ``snapshot`` is what StockBot said about the stock that day.

    What cannot be true (half a share, a day that has not come yet) raises ValueError with a
    sentence for the owner. What only looks odd is saved, and told under ``warnings``.
    """
    lot_id = _new_id("lot")
    lot = {"symbol": _symbol(symbol), "qty": _whole(qty), "price": _above_zero(price), "on": _day(on),
           "charges": _charges(charges), "note": str(note or "").strip(), "snapshot": snapshot, "written_at": paths.stamp()}
    return _change(lambda state: _line("buy", "lots", lot_id, lot),
                   lambda before, after: _checked_lot(after, lot_id))


def sell(symbol: str, qty, price, on, reason: str = "", charges: float = 0.0) -> list[dict]:
    """Write down one sale. The oldest purchases are used up first.

    Returns one row for each purchase the shares came from, as ``sales()`` shows them, each with
    the same ``warnings``. More shares than were owned on that day raises ValueError.
    """
    sale_id = _new_id("sale")
    sale = {"symbol": _symbol(symbol), "qty": _whole(qty), "price": _above_zero(price), "on": _day(on),
            "charges": _charges(charges), "reason": str(reason or "").strip(), "written_at": paths.stamp()}

    def rows(before: dict, after: dict) -> list[dict]:
        if short := _newly_short(before, after, sale["symbol"]):
            raise ValueError(_cannot_sell(sale, *short, sale_id))
        odd = _doubts(sale["symbol"], sale["price"], sale["on"])
        return [{**row, "warnings": odd} for row in _sales(_books(after, sale["symbol"])) if row["id"] == sale_id]

    return _change(lambda state: _line("sell", "sales", sale_id, sale), rows)


def edit(lot_id: str, **changes) -> dict:
    """Correct a purchase that was typed wrongly: ``qty``, ``price`` and ``on`` as they were on
    the day of the purchase, ``charges`` or ``note``."""
    read = {"qty": _whole, "price": _above_zero, "on": _day, "charges": _charges, "note": lambda text: str(text or "").strip()}
    if not changes or set(changes) - set(read):
        raise ValueError("You can correct the number of shares, the price, the day, the charges and the note.")
    changes = {key: read[key](value) for key, value in changes.items()}

    def plan(state: dict) -> dict:
        before = state["lots"].get(lot_id)
        if before is None:
            raise LookupError("That purchase is no longer in My stocks. Load the page again.")
        return _line("edit", "lots", lot_id, {**before, **changes}, before)

    def answer(before: dict, after: dict) -> dict:
        _refuse_if_short(before, after, before["lots"][lot_id]["symbol"])
        return _checked_lot(after, lot_id)

    return _change(plan, answer)


def delete(lot_id: str) -> None:
    """Remove a purchase that never happened. The id of a sale works too: then its shares are
    back. The log still knows what was removed."""
    def plan(state: dict) -> dict:
        table = next((t for t in ("lots", "sales") if lot_id in state[t]), None)
        if table is None:
            raise LookupError("That is no longer in My stocks. Load the page again.")
        return _line("delete", table, lot_id, None, state[table][lot_id])

    _change(plan, lambda before, after: _refuse_if_short(before, after, (before["lots"] | before["sales"])[lot_id]["symbol"]))


def save(symbol: str) -> None:
    """Keep a stock under "Saved for later"."""
    symbol = _symbol(symbol)
    if symbol not in saved():
        _change(lambda state: _line("save", "saved", symbol, {"at": paths.stamp()}))


def unsave(symbol: str) -> None:
    from core import universe
    symbol = _symbol(symbol)
    # It may have been saved under the symbol the stock had then.
    for name in [s for s in _load()["saved"] if universe.resolve(s) == symbol]:
        _change(lambda state: _line("unsave", "saved", name, None))


def saved() -> list[str]:
    """Stocks saved for later, by today's symbols, in the order they were saved."""
    from core import universe
    return list(dict.fromkeys(universe.resolve(s) for s in _load()["saved"]))


# ── what the owner typed ─────────────────────────────────────────────────────
def _symbol(symbol) -> str:
    from core import universe
    symbol = paths.bare(symbol) if isinstance(symbol, str) else ""
    if not symbol:
        raise ValueError("Which stock is it? Use its NSE symbol, for example TCS.")
    return universe.resolve(symbol)


def _whole(qty) -> int:
    value = number(qty)
    if value is None or value <= 0 or value != int(value):
        raise ValueError("How many shares? It has to be a whole number above 0, for example 5.")
    return int(value)


def _above_zero(price) -> float:
    value = number(price)
    if value is None or value <= 0:
        raise ValueError("What was the price of one share, in rupees? It has to be above 0.")
    return value


def _charges(charges) -> float:
    value = number(charges or 0)
    if value is None or value < 0:
        raise ValueError("Write the broker's charges in rupees, or leave them empty.")
    return value


def _day(on) -> str:
    try:
        day = date.fromisoformat(str(on)[:10])
    except ValueError:
        raise ValueError("Which day was it? Write it like 2026-12-24.") from None
    if day > paths.today_ist():
        raise ValueError("That day hasn't happened yet.")
    if day < _OLDEST:
        raise ValueError(f"Check the year: you wrote {day.year}.")
    return day.isoformat()


def _doubts(symbol: str, price: float, on: str) -> list[str]:
    """What looks like a typing mistake. A wrong price would later raise a false SELL alarm."""
    try:
        return doubts(symbol, price, on)
    except Exception:                      # damaged price files must not stop anyone from saving a purchase
        return []


def doubts(symbol: str, price: float, on: str) -> list[str]:
    """What looks like a typing mistake in a purchase or a sale: a day NSE was closed, or a price
    far from the real one. Questions for the owner, never a reason to refuse."""
    from core import nse_calendar, prices, universe
    symbol, day = _symbol(symbol), _day(on)
    entry = universe.get(symbol)
    if entry is None:
        return [f"NSE has no stock called {symbol}. Is the symbol right?"] if universe.all_stocks() else []
    listed, written = entry.get("listed_on"), universe.day_text(day)
    if listed and day < listed:
        return [] if _days(day, listed) <= _IPO_DAYS else [
            f"{entry.get('name') or symbol} joined NSE on {universe.day_text(listed)}, but you wrote {written}. Is the day right?"]
    odd = [] if nse_calendar.is_trading_day(date.fromisoformat(day)) else [f"NSE was closed on {written}. Is the day right?"]
    return odd + _price_doubts(symbol, price, day, prices.price_factor(symbol, day), _RealPrices(symbol))


class _RealPrices:
    """What one stock really cost on each day, in today's shares."""

    def __init__(self, symbol: str):
        from core import prices
        table = prices.history(symbol).dropna(subset=["Low", "High"])
        self.days = [f"{day:%Y-%m-%d}" for day in table.index]
        self.low, self.high = table["Low"].tolist(), table["High"].tolist()

    def on(self, day: str) -> tuple[float, float, float, str] | None:
        """The lowest and highest price, how far beyond them a typed price is still believed, and
        which day they are from: the last one with trades. None when that was long before."""
        at = bisect_right(self.days, day) - 1
        if at < 0 or _days(self.days[at], day) > 10:
            return None
        return self.low[at], self.high[at], _MAY_DIFFER if self.days[at] == day else _MAY_DIFFER_LATER, self.days[at]


def _price_doubts(symbol: str, price: float, day: str, factor: float | None, real: _RealPrices) -> list[str]:
    """``factor`` turns a price of that day into today's shares, None when nobody knows it."""
    from core import prices, universe
    found = real.on(day)
    if factor is None or found is None:
        return []
    low, high, room, seen_on = found
    low, high = low * factor, high * factor           # as they were printed on that day
    if low * (1 - room) <= price <= high * (1 + room):
        return []
    cost, seen = f"{_exact(low)} and {_exact(high)}", universe.day_text(seen_on)
    split = prices.split_factor(symbol, day)
    if split != 1 and low / split * (1 - room) <= price <= high / split * (1 + room):
        return [f"{_exact(price)} is the price after a split or bonus. On {seen} one share cost between {cost}. Write down what you "
                "paid then and how many shares you got then. StockBot adds the extra shares itself."]
    return [f"You wrote {_exact(price)} for one share, but on {seen} it traded between {cost}."]


# ── making a change ──────────────────────────────────────────────────────────
def _new_id(kind: str) -> str:
    return f"{kind}-{uuid.uuid4().hex[:10]}"


def _line(did: str, table: str, key: str, entry: dict | None, before: dict | None = None) -> dict:
    """One line of the log: from now on ``table`` holds ``entry`` under ``key``. None removes it."""
    return {"did": did, "table": table, "id": key, "entry": entry, "before": before}


def _apply(state: dict, line: dict) -> dict:
    """The list after one line of the log. Saving and repairing both use this, so the log can
    always tell what the list says."""
    table = dict(state[line["table"]])
    if line["entry"] is None:
        table.pop(line["id"], None)
    else:
        table[line["id"]] = line["entry"]
    return {**state, line["table"]: table, "changes": state["changes"] + 1}


def _change(plan, answer=lambda before, after: None):
    """Make one change: read the list, work out the new one, save it, add a line to the log.

    ``plan(list)`` gives the line, ``answer(before, after)`` what to return, or it refuses.
    Everything that can fail happens before saving, so an error means that nothing was changed.
    """
    with _alone():
        before = _load_alone()
        line = paths.plain({"at": paths.stamp(), **plan(before)})
        after = _apply(before, line)
        result = answer(before, after)
        paths.write_json(_file(), after, indent=1)
        try:
            _add_to_log(before, {"n": after["changes"], **line})
        except OSError:
            # Without its line in the log a later repair would forget this change.
            paths.write_json(_file(), before, indent=1)
            raise
        return result


@contextlib.contextmanager
def _alone():
    """Hold off every other thread, and every other StockBot window on this computer."""
    with _writing, contextlib.ExitStack() as held:
        until = time.monotonic() + _PATIENCE
        while True:
            try:
                held.enter_context(paths.only_one("holdings"))
                break
            except paths.AlreadyRunning:
                if time.monotonic() > until:
                    raise
                time.sleep(0.02)
        yield


# ── the two files ────────────────────────────────────────────────────────────
def _file() -> str:
    return paths.private("holdings.json")


def _log_file() -> str:
    return paths.private("log.jsonl")


def _nothing() -> dict:
    return {"changes": 0, "repaired": None, **{table: {} for table in _TABLES}}


def _load() -> dict:
    """The saved list. If it is damaged or gone, it is repaired first, and ``notice()`` says so."""
    try:
        return _read()
    except (FileNotFoundError, ValueError):
        if not os.path.exists(_file()) and not os.path.exists(_log_file()):
            return _nothing()              # the first day
    with _alone():
        return _load_alone()


def _load_alone() -> dict:
    with contextlib.suppress(FileNotFoundError, ValueError):
        return _read()                     # it was fine, or somebody else repaired it while we waited
    return _repair()


def _read() -> dict:
    """What is saved. Raises FileNotFoundError, or ValueError when it cannot be trusted."""
    with open(_file(), encoding="utf-8") as f:
        return _sound(json.load(f))


def _sound(state) -> dict:
    """The same list, if every number in it can be used. Otherwise ValueError."""
    try:
        for table in ("lots", "sales"):
            for entry in state[table].values():
                _whole(entry["qty"]), _above_zero(entry["price"]), _charges(entry["charges"])
                if not paths.bare(entry["symbol"]) or date.fromisoformat(entry["on"]) < _OLDEST:
                    raise ValueError("a purchase without a stock or a day")
        repaired = state.get("repaired")
        return {"changes": int(state["changes"]), "repaired": repaired if isinstance(repaired, dict) else None,
                **{table: dict(state[table]) for table in _TABLES}}
    except (AttributeError, KeyError, TypeError) as e:
        raise ValueError(f"the list of stocks is not complete: {e!r}") from e


def _repair() -> dict:
    """Build the list again from the log, as far as there is one. The damaged list is kept, because
    it may hold something the log does not."""
    from core import universe
    state, whole = _from_log()
    if not state["changes"] and not os.path.exists(_file()):
        return state
    today, kept = universe.day_text(paths.stamp()), None
    if os.path.exists(_file()):
        kept = f"holdings.damaged-{paths.now_ist():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:4]}.json"
        os.replace(_file(), paths.private(kept))
    text = f"The file with your stocks was {'damaged' if kept else 'gone'} on {today}. "
    if not state["changes"]:
        text += "There was no log to repair it from, so only what you write down from now on is here."
    elif whole:
        text += "StockBot built it again from its log. Please check that everything is there."
    else:
        text += "StockBot built it again from its log, but a part of the log was damaged too. Please check what is missing."
    if kept:
        text += f" The damaged file is kept as data/private/{kept}."
    state["repaired"] = {"at": paths.stamp(), "text": text}
    paths.write_json(_file(), state, indent=1)
    return state


def notice() -> str | None:
    """What the owner has to know after the list was damaged. None when all is well."""
    repaired = _load()["repaired"] or {}
    age = paths.age_hours(repaired.get("at"))
    return repaired.get("text") if age is not None and age < _NOTICE_DAYS * 24 else None


def _from_log() -> tuple[dict, bool]:
    """The list as the log tells it, and whether the log is complete."""
    state, whole = _nothing(), True
    for line in paths.read_jsonl(_log_file()):
        try:
            if line["did"] == "copy":
                state, whole = _sound(line["list"]), True
            else:
                whole &= line["n"] == state["changes"] + 1
                state = _sound({**_apply(state, line), "changes": line["n"]})
        except (AttributeError, KeyError, TypeError, ValueError):
            whole = False
    return state, whole


def _add_to_log(before: dict, line: dict) -> None:
    """Add a line. If the log does not end where the list stood, a copy of the whole list goes
    in first: the log may have been deleted, or its last line cut off by a crash."""
    path, lines = _log_file(), [line]
    logged = paths.read_jsonl(path)
    last = logged[-1].get("n") if logged and isinstance(logged[-1], dict) else 0
    if last != before["changes"]:
        lines.insert(0, {"n": before["changes"], "at": line["at"], "did": "copy", "list": before})
    if os.path.exists(path) and os.path.getsize(path):
        with open(path, "rb+") as f:
            f.seek(-1, os.SEEK_END)
            if f.read(1) != b"\n":         # or the new line would be glued to half a one and lost with it
                f.write(b"\n")
    paths.append_jsonl(path, lines)
    os.chmod(path, 0o600)                  # for the owner's eyes only, like the list itself


# ── going through what happened ──────────────────────────────────────────────
@dataclass
class _Held:
    """What is left of one purchase, on the day the story has reached."""
    lot: dict                              # the purchase as it was typed
    qty: int
    paid: float                            # for the shares that are left, without charges
    charges: float
    like: float | None                     # what one share cost, made comparable with today's price
    parts: list[list]                      # [shares, what they cost, since when], as the tax office sees them

    @property
    def cost(self) -> float:
        return self.paid + self.charges


@dataclass
class _Book:
    """One stock: what is left of each purchase, oldest first, and every sale."""
    held: list[_Held]
    sold: list[dict]
    # Sales of more shares than there were on that day, each with how many there were. A new one is
    # refused. One that was fine before must not hide everything the owner has: it happens when the
    # downloaded market data, and with it a bonus the sale depended on, was deleted.
    short: list[tuple[dict, int]]


def _books(state: dict, only: str | None = None) -> dict[str, _Book]:
    """Every stock that was ever bought or sold, by the symbol it has today."""
    from core import prices, universe
    found: dict[str, dict[str, list]] = {}
    for table in ("lots", "sales"):
        for key, entry in state[table].items():
            symbol = universe.resolve(entry["symbol"])
            if only is None or symbol == only:
                found.setdefault(symbol, {"lots": [], "sales": []})[table].append({**entry, "id": key})
    return {symbol: _go_through(f["lots"], f["sales"], prices.actions(symbol)) for symbol, f in found.items()}


def _go_through(lots: list[dict], sales: list[dict], actions: list[dict]) -> _Book:
    today, book = paths.today_ist().isoformat(), _Book([], [], [])
    # On one day: the split first, because it happens before trading starts, then purchases, then sales.
    story = [(a["ex_date"], 0, a) for a in actions if a["ex_date"] <= today]
    story += [(lot["on"], 1, lot) for lot in lots] + [(sale["on"], 2, sale) for sale in sales]
    for _, kind, what in sorted(story, key=lambda event: event[:2]):
        if kind == 0:
            _adjust(book.held, what)
        elif kind == 1:
            paid = what["qty"] * what["price"]
            book.held.append(_Held(what, what["qty"], paid, what["charges"], what["price"],
                                   [[what["qty"], paid + what["charges"], what["on"]]]))
        else:
            owned = sum(h.qty for h in book.held)
            if what["qty"] > owned:
                book.short.append((what, owned))
            book.sold += _take(book.held, what)
    return book


def _adjust(held: list[_Held], action: dict) -> None:
    """One company action, for everything that was owned when it happened.

    A split or bonus changes how many shares there are, not what was paid. In a demerger the
    owner gets shares of the new company, so a part of the money belongs to those. A very large
    dividend gives a part of the money back. A rights issue lowers the price of every share, but
    what the owner paid stays what it was.
    """
    kind, factor = action["kind"], action["factor"]
    if kind in _MORE_SHARES:
        exact, whole = 0.0, 0
        for h in held:
            # Only whole shares exist. The owner's shares are rounded together, not purchase by purchase.
            exact += h.qty * factor
            now = int(exact + 1e-6) - whole
            whole += now
            if not h.qty:
                continue
            if kind == "bonus":
                h.parts.append([now - h.qty, 0.0, action["ex_date"]])
            else:
                for part in h.parts:
                    part[0] *= now / h.qty
            h.qty, h.like = now, h.like and h.like / factor
    elif kind == "demerger" and factor is None:
        for h in held:
            h.like = None                  # nobody can say how much of the price went to the new company
    elif factor and factor != 1:
        for h in held:
            h.like = h.like and h.like / factor
            if kind != "rights":
                h.paid /= factor
            if kind == "demerger":
                for part in h.parts:
                    part[1] /= factor


def _take(held: list[_Held], sale: dict) -> list[dict]:
    """Use up the oldest purchases for one sale."""
    left, rows = sale["qty"], []
    for h in held:
        qty = min(h.qty, left)
        if not qty:
            continue
        paid, charges = h.paid * qty / h.qty, h.charges * qty / h.qty
        gain = qty * sale["price"] - sale["charges"] * qty / sale["qty"] - paid - charges
        rows.append({"id": sale["id"], "lot": h.lot["id"], "qty": qty, "buy_price": paid / qty, "bought_on": h.lot["on"],
                     "price": sale["price"], "on": sale["on"], "gain": gain, "gain_pct": 100 * gain / (paid + charges),
                     "days_held": _days(h.lot["on"], sale["on"]), "reason": sale["reason"]})
        rest = qty
        for part in h.parts:               # the shares that arrived first leave first
            gone = min(part[0], rest)
            if gone:
                part[1] -= part[1] * gone / part[0]
                part[0] -= gone
                rest -= gone
        h.parts = [part for part in h.parts if part[0] > 1e-6]
        h.qty, h.paid, h.charges = h.qty - qty, h.paid - paid, h.charges - charges
        left -= qty
    return rows


def _newly_short(before: dict, after: dict, symbol: str) -> tuple[dict, int] | None:
    """The first sale that a change would leave without enough shares, and how many there were."""
    from core import universe
    symbol = universe.resolve(symbol)
    fine = {sale["id"] for book in _books(before, symbol).values() for sale, _ in book.short}
    return next((short for book in _books(after, symbol).values() for short in book.short if short[0]["id"] not in fine), None)


def _refuse_if_short(before: dict, after: dict, symbol: str) -> None:
    from core import universe
    if short := _newly_short(before, after, symbol):
        sale, owned = short
        raise ValueError(f"On {universe.day_text(sale['on'])} you sold {_shares(sale['qty'])} of {sale['symbol']}. With this change "
                         f"you would have had only {owned} that day. If the sale is wrong, remove it first.")


def _cannot_sell(new: dict, short: dict, owned: int, new_id: str) -> str:
    from core import universe
    symbol, qty = new["symbol"], new["qty"]
    if short["id"] != new_id:
        return (f"You already wrote down that you sold {_shares(short['qty'])} of {symbol} on {universe.day_text(short['on'])}. "
                f"Before that day you did not have {qty} more to sell.")
    if new["on"] == paths.today_ist().isoformat():
        if not owned:
            return f"You have no shares of {symbol} in My stocks."
        return f"You own {_shares(owned)} of {symbol}, so you can't sell {qty}."
    return f"On {universe.day_text(new['on'])} you owned {_shares(owned)} of {symbol}, so you can't have sold {qty}."


# ── what is owned ────────────────────────────────────────────────────────────
def lots(symbol: str | None = None, open_only: bool = True) -> list[dict]:
    """Purchases, oldest first.

    ``qty`` is what is left, in today's shares. ``qty_bought``, ``price`` and ``charges`` are what
    was typed. ``price_now_terms`` is the price in today's shares, to compare with a chart (None
    when that is not possible), and ``cost`` what was paid for the shares that are left.
    """
    from core import universe
    books = _books(_load(), None if symbol is None else universe.resolve(paths.bare(symbol)))
    found = [_lot(h, name) for name, book in books.items() for h in book.held if h.qty or not open_only]
    return sorted(found, key=lambda lot: lot["on"])


def _lot(h: _Held, symbol: str) -> dict:
    typed = h.lot
    return {
        "id": typed["id"], "symbol": symbol, "on": typed["on"], "qty": h.qty, "qty_bought": typed["qty"],
        "price": typed["price"], "price_now_terms": h.like, "cost": h.cost, "charges": typed["charges"],
        "note": typed.get("note") or "", "snapshot": typed.get("snapshot"), "written_at": typed.get("written_at"),
        "shares": [{"qty": qty, "cost": cost, "since": since} for qty, cost, since in h.parts],
    }


def _checked_lot(state: dict, lot_id: str) -> dict:
    """One purchase after a change, with what looks odd about it."""
    from core import prices
    name, h = next((name, h) for name, book in _books(state).items() for h in book.held if h.lot["id"] == lot_id)
    typed, odd = h.lot, _doubts(name, h.lot["price"], h.lot["on"])
    times = prices.split_factor(name, typed["on"])
    if times != 1 and not any("after a split" in text for text in odd):
        now = int(typed["qty"] * times + 1e-6)
        odd.append(f"There was a split or bonus since then: your {_shares(typed['qty'])} became {now}"
                   + (f", at {_exact(typed['price'] / times)} each" if now else "")
                   + ". Your broker app should show the same number.")
    return {**_lot(h, name), "warnings": odd}


def positions(live: dict, stocks: dict) -> list[dict]:
    """One entry for each stock that is owned, the biggest first.

    ``live`` holds prices as ``prices.live()`` gives them. A stock without one gets NSE's last
    close. ``stocks`` are the records of the newest scan, used for the name. What cannot be
    known is None: a price nobody has, or the yearly return before a year is over.
    """
    fund = _Fund()
    owned = {name: [h for h in book.held if h.qty] for name, book in _books(_load()).items()}
    out = [_position(name, held, live.get(name), stocks.get(name) or {}, fund) for name, held in owned.items() if held]
    # Where no price is known, what was paid is the best guess of how big a part of the money it is.
    worth = sum(p["invested"] if p["value"] is None else p["value"] for p in out)
    for p in out:
        p["weight_pct"] = 100 * p["value"] / worth if p["value"] is not None and worth else None
        p["stocks_owned"] = len(out)
    return sorted(out, key=lambda p: (p["symbol"] not in live, -(p["value"] or 0), p["symbol"]))


def _position(symbol: str, held: list[_Held], quote: dict | None, record: dict, fund: _Fund) -> dict:
    from core import prices, universe
    today, newest = paths.today_ist().isoformat(), prices.last_date() or ""
    entry = universe.get(symbol) or {}
    if number((quote or {}).get("price")) is None:
        quote = _last_close(symbol)
    price, change, seen = number(quote.get("price")), number(quote.get("change_pct")), str(quote.get("at") or "")[:10]
    old = bool(quote.get("stale")) or seen < newest
    first, qty = held[0].lot["on"], sum(h.qty for h in held)
    invested = sum(h.cost for h in held)
    value = None if price is None else price * qty
    gain = None if value is None else value - invested
    became = [fund.became(h.cost, h.lot["on"]) for h in held]
    comparable = all(h.like is not None for h in held)
    odd, at_most = _checked_prices(symbol, held) if comparable else ([], None)
    return {
        "symbol": symbol, "name": record.get("name") or entry.get("name") or symbol,
        "qty": qty, "avg_price": sum(h.paid for h in held) / qty, "invested": invested,
        "avg_now_terms": sum(h.like * h.qty for h in held) / qty if comparable else None,
        "price": price, "price_date": seen or None, "price_is_old": price is not None and old,
        "value": value, "gain": gain, "gain_pct": None if gain is None else 100 * gain / invested,
        "day_change_pct": None if old else change,
        "gain_today": _gain_today(held, price, change) if seen == today and change is not None else None,
        "first_buy": first, "days_held": _days(first, today), "yearly_pct": _yearly(held, value, today),
        "index_value": None if None in became else sum(became),
        "days_without_trade": _days(seen, newest) if price is not None and seen < newest else 0,
        "left_nse": entry.get("last_seen") if entry and not entry.get("active", True) else None,
        # A big loss may not be real when a fall cannot be explained or a price was mistyped.
        # ``avg_at_most`` is what one share can have cost, going by the real prices of those days.
        "falls": [j for j in prices.jumps(symbol) if j["date"] > first and j["move_pct"] < 0],
        "doubts": odd, "avg_at_most": at_most,
        "notes": _notes(symbol, held), "lots": [_lot(h, symbol) for h in held],
    }


def _checked_prices(symbol: str, held: list[_Held]) -> tuple[list[str], float]:
    """The typed prices next to the real ones of those days: what looks wrong, and what one share
    can have cost at most, in today's shares."""
    real, odd, most = _RealPrices(symbol), [], 0.0
    for h in held:
        typed, day = h.lot["price"], h.lot["on"]
        odd += _price_doubts(symbol, typed, day, typed / h.like, real)
        found = real.on(day)
        most += h.qty * (h.like if found is None else min(h.like, found[1] * (1 + found[2])))
    return odd, most / sum(h.qty for h in held)


def _last_close(symbol: str) -> dict:
    from core import prices
    newest = prices.latest()
    if symbol not in newest.index:
        return {}
    return {"price": newest.at[symbol, "close"], "change_pct": newest.at[symbol, "change_pct"], "at": newest.at[symbol, "date"]}


def _gain_today(held: list[_Held], price: float, change: float) -> float:
    """Rupees won or lost today. Shares bought today only count from what was paid for them."""
    today, before = paths.today_ist().isoformat(), price / (1 + change / 100)
    return sum(h.qty * (price - (before if h.lot["on"] < today else h.paid / h.qty)) for h in held)


def _yearly(held: list[_Held], value: float | None, today: str) -> float | None:
    """The yearly return in percent that would have turned every purchase into today's value.
    None in the first year: a good month is not a good year."""
    if value is None or _days(held[0].lot["on"], today) < _YEAR:
        return None
    low, high = -0.999, 100.0
    for _ in range(60):
        rate = (low + high) / 2
        grown = sum(h.cost * (1 + rate) ** (_days(h.lot["on"], today) / _YEAR) for h in held)
        low, high = (rate, high) if grown < value else (low, rate)
    return 100 * low


def _notes(symbol: str, held: list[_Held]) -> list[dict]:
    """Why the numbers can differ from what the owner remembers. ``counts`` is True where a part of
    the money or of the fall in price is explained by it."""
    from core import prices, universe
    today, first = paths.today_ist(), held[0].lot["on"]
    lately, notes = (today - timedelta(days=_YEAR)).isoformat(), []

    def note(text: str, counts: bool = True) -> None:
        notes.append({"text": text, "counts": counts})

    old_names = dict.fromkeys(h.lot["symbol"] for h in held if h.lot["symbol"] != symbol)
    if old_names:
        note(f"Its symbol was {universe.in_words(list(old_names))} when you bought it.", counts=False)
    for a in prices.actions(symbol):
        if not first < a["ex_date"] <= today.isoformat():
            continue
        day, kind, factor = universe.day_text(a["ex_date"]), a["kind"], a["factor"]
        if kind in _MORE_SHARES and a["ex_date"] >= lately:
            note(f"{a['text']}, on {day}. StockBot has counted that.", counts=False)
        elif kind == "demerger" and factor is None:
            note(f"On {day} a part of this company became a separate one, and you got shares of it. StockBot does not know what those "
                 "were worth, so your real result is better than it looks here.")
        elif kind == "demerger":
            note(f"On {day} a part of this company became a separate one, and you got shares of it. The part of your money that "
                 "belongs to those is not counted here.")
        elif kind == "dividend" and (factor or 1) != 1:
            note(f"On {day} it paid a very large dividend: ₹{a['amount']:g} a share. That is part of your money back, so it is taken "
                 "off what you paid.")
        elif kind == "rights" and (factor or 1) > 1.05:
            note(f"On {day} owners could buy new shares cheaply, which made every share worth less. If you bought some, add them as "
                 "a purchase.")
    return notes


def totals(positions: list[dict]) -> dict:
    """All owned stocks together. A sum is None as soon as one part of it is not known.
    ``today`` counts the stocks that have a price from today."""
    def add(key: str) -> float | None:
        values = [p.get(key) for p in positions]
        return None if None in values else sum(values)

    invested, value, gain, index_value = (add(key) for key in ("invested", "value", "gain", "index_value"))
    moved = [p["gain_today"] for p in positions if p.get("gain_today") is not None]
    return {
        "invested": invested, "value": value, "gain": gain, "gain_pct": 100 * gain / invested if gain is not None and invested else None,
        "today": sum(moved) if moved else None, "index_value": index_value,
        "vs_index": None if value is None or index_value is None else value - index_value,
    }


# ── what was sold ────────────────────────────────────────────────────────────
def sales() -> list[dict]:
    """Past sales, newest first: one row for each purchase the shares came from. Prices are for
    the shares of that day. ``index_pct`` is what the index fund did between the two days."""
    return _sales(_books(_load()))


def _sales(books: dict[str, _Book]) -> list[dict]:
    from core import universe
    fund, rows = _Fund(), []
    for symbol, book in books.items():
        name = (universe.get(symbol) or {}).get("name") or symbol
        for row in book.sold:
            became = fund.became(1, row["bought_on"], row["on"])
            rows.append({**row, "symbol": symbol, "name": name, "index_pct": None if became is None else 100 * (became - 1)})
    return sorted(rows, key=lambda row: row["on"], reverse=True)


# ── the same money in an index fund ──────────────────────────────────────────
class _Fund:
    """What money would have become in one real index fund. Brokers' charges are left out, and
    dividends of the owner's shares too, so the fund, which keeps its dividends, has a small
    advantage in this comparison."""

    def __init__(self):
        from core import prices
        series = prices.fund(days=100_000)
        self.days, self.prices = [f"{day:%Y-%m-%d}" for day in series.index], series.tolist()

    def became(self, money: float, since: str, until: str | None = None) -> float | None:
        bought, sold = self._on(since), self._on(until or paths.today_ist().isoformat())
        return money * sold / bought if bought and sold else None

    def _on(self, day: str) -> float | None:
        """The price on that day, or on the next one that has a price: that is what an order gets.
        The newest price stands in for the few days that have none yet."""
        at = bisect_left(self.days, day)
        if at < len(self.days):
            return self.prices[at] if at or self.days[0] == day else None
        return self.prices[-1] if self.days and _days(self.days[-1], day) <= _FUND_TOO_OLD else None


# ── small helpers ────────────────────────────────────────────────────────────
def _days(since: str, until: str) -> int:
    return (date.fromisoformat(until) - date.fromisoformat(since)).days


def _shares(qty: int) -> str:
    return f"{qty:,} share{'' if qty == 1 else 's'}"


def _exact(price: float) -> str:
    """A price as people write it: '₹2,900', '₹39.85'."""
    whole, _, paise = f"{price:.2f}".partition(".")
    return f"₹{grouped(int(whole))}" + ("" if paise == "00" else f".{paise}")
