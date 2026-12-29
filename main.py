#!/usr/bin/env python3
"""
StockBot in the Terminal.

Type ``stockbot``: it updates prices and company facts, says which stocks are a BUY
today, and opens the page. It gives answers and keeps notes. It never places orders and
never logs in to a broker.

This file decides what happens and in which order. Every answer comes from ``core/`` and
everything on the screen is drawn by ``dashboard/display.py``. The parts that take long
to load are imported where they are used, so ``--help`` answers at once.
"""

from __future__ import annotations

import argparse
import contextlib
import math
import os
import re
import sys
import threading
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta

try:
    from rich.console import Console

    from dashboard import display
except ModuleNotFoundError as missing:
    sys.exit(f"StockBot's own Python is not switched on ({missing.name} is missing). Type: stockbot\n"
             "or, in the project folder: source venv/bin/activate")

SHOWN = 5                                  # picks in a normal run
MOST_SHOWN = 15                            # more would not fit on one screen
STOPPING_TAKES = 60                        # seconds to work out answers after Ctrl+C
PRICE_MAY_DIFFER = 0.10                    # a typed price further from the real one is questioned

ABOUT = """\
StockBot checks every company on NSE and gives a final answer: BUY or DON'T BUY.
Write down what you buy, and it tells you KEEP, WATCH or SELL.
It never places orders and never logs in to your broker.

  stockbot                                  update, show the best, open the page
  stockbot-quick                            the same without updating first
  stockbot --ticker TCS                     the answer for one company
  stockbot --mine                           your stocks: keep or sell, and why
  stockbot --buy TCS --qty 5 --price 2900   write down what you bought
  stockbot --sold TCS --qty 5 --price 3100  write down what you sold
  stockbot --new                            companies that joined NSE lately
  stockbot --terminal                       the best stocks one by one, here"""


# ── what the owner typed ─────────────────────────────────────────────────────
class _Help(argparse.RawDescriptionHelpFormatter):
    def __init__(self, prog):
        super().__init__(prog, max_help_position=22, width=80)

    def _format_args(self, action, default_metavar):
        return action.metavar              # "NAME", not "NAME [NAME ...]"


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, f"StockBot did not understand that: {message}\n"
                     "Type  stockbot --help  to see everything you can type.\n")


def _number(text: str) -> float:
    """'₹2,900.50' -> 2900.5"""
    try:
        value = float(re.sub(r"₹|rs\.?|inr|/-|[,\s]", "", str(text), flags=re.I))
    except ValueError:
        value = math.nan
    if not 0 < value < math.inf:
        raise argparse.ArgumentTypeError(f"{str(text)!r} is not a number above 0")
    return value


def _whole(text: str) -> int:
    value = _number(text)
    if value != int(value):
        raise argparse.ArgumentTypeError(f"{str(text)!r} is not a whole number, like 5")
    return int(value)


def _day(text: str) -> date:
    """2026-12-24, and the ways people in India write it: 24-12-2026, 24/12/2026, 24 Dec 2026."""
    from core import paths
    for form in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d %b %Y", "%d %B %Y", "%d-%b-%Y"):
        with contextlib.suppress(ValueError):
            found = datetime.strptime(str(text).strip(), form).date()
            if found > paths.today_ist():
                raise argparse.ArgumentTypeError(f"{display.day(found)} hasn't happened yet")
            return found
    raise argparse.ArgumentTypeError(f"{str(text)!r} is not a day. Write it like 2026-12-24")


def _read_command(argv) -> argparse.Namespace:
    p = _Parser(prog="stockbot", usage="stockbot [options]", description=ABOUT, allow_abbrev=False,
                formatter_class=_Help, epilog="Without the stockbot shortcut: open the project folder and type python3 main.py")
    screen = p.add_mutually_exclusive_group()
    screen.add_argument("--ticker", nargs="+", metavar="NAME", help="the answer for one company: its symbol or its name")
    screen.add_argument("--mine", action="store_true", help="your stocks with KEEP, WATCH or SELL")
    screen.add_argument("--buy", nargs="+", metavar="NAME", help="write down a purchase, with --qty and --price")
    screen.add_argument("--sold", nargs="+", metavar="NAME", help="write down a sale, with --qty and --price")
    screen.add_argument("--new", action="store_true", help="companies that joined NSE lately")
    screen.add_argument("--terminal", action="store_true", help="the best stocks one by one, here in the Terminal")
    p.add_argument("--qty", type=_whole, metavar="5", help="how many shares")
    p.add_argument("--price", type=_number, metavar="2900", help="the price of one share")
    p.add_argument("--date", type=_day, metavar="2026-12-24", help="the day, if it was not the last trading day")
    p.add_argument("--yes", action="store_true", help="write it down without asking if it looks wrong")
    p.add_argument("--all", action="store_true", help="look for newer prices first, as stockbot does")
    p.add_argument("--top", type=_whole, metavar="10", help=f"show this many stocks instead of {SHOWN} (at most {MOST_SHOWN})")
    p.add_argument("--no-page", action="store_true", help="do everything, but don't open the browser")
    p.add_argument("--no-prompt", action="store_true", help="update and print only: no page and no questions")
    args = p.parse_args(argv)
    if not (args.buy or args.sold) and (args.qty or args.price or args.date or args.yes):
        p.error("--qty, --price, --date and --yes only go with --buy or --sold")
    return args


# ── talking with the owner ───────────────────────────────────────────────────
class Talk:
    """Prints, and asks. Without a keyboard, or once the input is closed, every question
    is answered with None at once, so StockBot can never wait or repeat itself forever."""

    def __init__(self, console: Console, keyboard: bool, read_line=None, read_key=None):
        self.console = console
        self.keyboard = keyboard
        self._read_line = read_line or input
        self._read_key = read_key or _one_key

    def say(self, markup: str = "") -> None:
        display.say(self.console, markup)

    def ask(self, question: str) -> str | None:
        """What was typed, '' for only Enter. None after Ctrl+C or when nobody can answer."""
        if not self.keyboard:
            return None
        self.say(question)
        try:
            return self._read_line("  > ").strip()
        except EOFError:
            self.keyboard = False
        except KeyboardInterrupt:
            pass
        self.console.print()
        return None

    def sure(self, question: str) -> bool:
        return (self.ask(f"{question} [dim](y or n)[/dim]") or "").lower() in ("y", "yes")

    def key(self, wanted: str) -> str | None:
        """Wait for one of the wanted keys, without Enter. Other keys do nothing."""
        while self.keyboard:
            pressed = self._read_key()
            if pressed is None:
                self.keyboard = False
            elif pressed and pressed.lower() in wanted:
                return pressed.lower()
        return None

    def busy(self, doing: str):
        """A small moving sign while something loads."""
        if not self.console.is_terminal:
            return contextlib.nullcontext()
        return self.console.status(f"  {doing}…", spinner_style="yellow")


def _has_keyboard() -> bool:
    try:
        return sys.stdin is not None and sys.stdin.isatty()
    except ValueError:                     # the input was closed
        return False


def _one_key() -> str | None:
    """One key press. '' is a key without a letter, None means the input was closed."""
    if os.name == "nt":
        import msvcrt
        key = msvcrt.getwch()
        if key == "\x03":
            raise KeyboardInterrupt
        if key in "\x00\xe0":              # arrows and function keys send a second code
            msvcrt.getwch()
            return ""
        return key
    import termios
    import tty
    keyboard = sys.stdin.fileno()
    before = termios.tcgetattr(keyboard)
    try:
        tty.setcbreak(keyboard)
        sent = os.read(keyboard, 32)
    finally:
        termios.tcsetattr(keyboard, termios.TCSADRAIN, before)
    if sent in (b"", b"\x04"):
        return None
    # An arrow key arrives as several codes, and one of them can be the letter B.
    return "" if sent.startswith(b"\x1b") else sent.decode(errors="ignore")[:1]


# ── when something goes wrong ────────────────────────────────────────────────
def _attempt(talk: Talk, doing: str, work, otherwise=None):
    """One part of a screen. If it fails, say so and carry on with the rest."""
    from core.net import Unavailable
    try:
        return work()
    except Unavailable as e:
        talk.say(f"[yellow]StockBot could not finish {doing}.[/yellow] {display.safe(e).rstrip('.')}.")
    except Exception:
        _log_problem(doing)
        talk.say(f"[red]Something went wrong while {doing}.[/red] The details are in data/run/terminal.log")
    return otherwise


def _log_problem(doing: str) -> None:
    """Keep the technical details of an error. Must be called while handling it."""
    import traceback

    from core import paths
    with contextlib.suppress(OSError):
        file = paths.run("terminal.log")
        start_again = os.path.exists(file) and os.path.getsize(file) > 500_000
        with open(file, "w" if start_again else "a", encoding="utf-8") as log:
            log.write(f"{paths.stamp()}  while {doing}\n{traceback.format_exc()}\n")


# ── updating ─────────────────────────────────────────────────────────────────
@dataclass
class Update:
    """How the update went. The first lines on the screen depend on it."""
    how: str                               # done, current (nothing newer), skipped, elsewhere, failed
    scan: dict | None = None               # what a finished update brought back, also when incomplete
    stopped: bool = False                  # the owner pressed Ctrl+C
    why: str | None = None                 # a plain sentence when it did not work


def bring_up_to_date(talk: Talk) -> Update:
    from core import scan

    if not _attempt(talk, "looking for newer prices", scan.is_due, otherwise=True):
        return Update("current")
    if scan.latest() is None:
        talk.say("[bold]This is the first check of the market.[/bold] It reads the prices and accounts of every "
                 "company on NSE, which takes about 25 minutes. Later updates take a minute or two.")
    talk.say("[dim]Updating. Ctrl+C stops it, and nothing that was read is lost.[/dim]")
    update = _run_update(talk)
    if update.how == "elsewhere" and talk.keyboard and not update.stopped:
        update = _watch_other_window(talk)
    return update


def _run_update(talk: Talk) -> Update:
    """The update works in its own thread, so Ctrl+C never cuts it off in the middle of
    saving something. It is asked to stop, and then gives answers from what it has."""
    from core import paths, scan
    from core.net import Unavailable

    stop, ended, state, update = threading.Event(), threading.Event(), {}, Update("failed")

    def work():
        try:
            update.scan = scan.run(progress=state.update, stop=stop)
            update.how = "done"
        except paths.AlreadyRunning:
            update.how = "elsewhere"
        except Unavailable as e:
            update.why = str(e)
        except Exception:
            _log_problem("updating")
            update.why = "Something went wrong. The details are in data/run/terminal.log"
        finally:
            ended.set()

    def follow(until: float) -> None:
        # Not worker.join(): when Ctrl+C lands in it, Python 3.11 takes the thread for
        # finished while it is still working, and its answers would be lost.
        with display.UpdateBar(talk.console) as bar:
            while not ended.is_set() and time.monotonic() < until:
                bar.show(state)
                ended.wait(0.2)

    try:
        threading.Thread(target=work, name="update", daemon=True).start()
        follow(math.inf)
    except KeyboardInterrupt:
        stop.set()
        talk.say("Stopping. StockBot now works out the answers from what it has read. Ctrl+C again skips that.")
        with contextlib.suppress(KeyboardInterrupt):
            follow(time.monotonic() + STOPPING_TAKES)
    return Update(update.how, update.scan, stop.is_set(), update.why)


def _watch_other_window(talk: Talk) -> Update:
    from core import scan

    talk.say("StockBot is already updating in another window. Ctrl+C stops watching, not that update.")
    try:
        with display.UpdateBar(talk.console) as bar:
            while (state := scan.progress_now())["running"]:
                bar.show(state)
                time.sleep(0.5)
    except KeyboardInterrupt:
        return Update("elsewhere", stopped=True)
    return Update("done", scan.latest()) if state["ok"] else Update("failed", why=state["message"])


# ── the result on one screen ─────────────────────────────────────────────────
def report(talk: Talk, update: Update, count: int) -> None:
    """My stocks first, then the best BUY stocks."""
    from core import scan

    console, shown = talk.console, scan.latest() or update.scan
    old = bool(shown and _attempt(talk, "looking for newer prices", scan.is_due, otherwise=False))
    console.print()
    _say_how_it_went(talk, update, shown, old)
    console.print()
    mine = _attempt(talk, "checking My stocks", lambda: _my_stocks(talk))
    positions = (mine or {}).get("positions") or []
    display.show_attention(console, positions)
    if positions or mine is None:
        console.print()
    if not shown:
        return

    display.show_picks(console, _ranked(shown, "verdict", "BUY"), count, _ranked(shown, "code", "NOT_BEST"),
                       {p.get("symbol") for p in positions}, shown.get("price_date") if old else None)
    console.print()
    added = ((update.scan or {}).get("universe") or {}).get("added")
    _attempt(talk, "reading the new listings", lambda: display.show_joined(console, _recent_listings(), len(added or [])))
    display.show_trial(console, _attempt(talk, "reading the track record", _scoreboard))


def _say_how_it_went(talk: Talk, update: Update, shown: dict | None, old: bool) -> None:
    """What was updated, and which day the answers that follow are for."""
    from core import paths

    result = update.scan
    complete = bool(result and result.get("complete"))
    if update.how == "done" and not complete:
        talk.say(f"[bold yellow]This update is not complete.[/bold yellow] {display.safe(_note(result))}")
    elif update.how == "failed" and update.stopped:
        talk.say("[bold yellow]You stopped the update.[/bold yellow] What was read is kept, and the next one carries on from there.")
    elif update.how == "failed":
        talk.say(f"[bold yellow]The update did not work.[/bold yellow] {display.safe(update.why)}")
    elif update.how == "elsewhere":
        talk.say("[yellow]StockBot is updating in another window. These are the answers from before that.[/yellow]")

    if not shown:
        talk.say("There are no answers yet. To check the market, type [bold]stockbot[/bold]")
    elif update.how == "done" and complete:
        display.show_checked(talk.console, shown, "Updated.")
        if _note(result):
            talk.say(f"[dim]{display.safe(_note(result))}[/dim]")
    elif update.how == "current":
        display.show_checked(talk.console, shown, "Up to date.")
    else:
        tried = update.how != "skipped"
        display.show_checked(talk.console, shown, "Last full check." if tried and shown.get("complete") else "")
        if not shown.get("complete"):
            if shown is not result:
                talk.say(f"[yellow]{display.safe(_note(shown))}[/yellow]")
            talk.say("[yellow]Better stocks may be missing from this list.[/yellow]")
        elif old:
            display.show_old(talk.console, shown, paths.today_ist(), tried)


def _note(scan: dict) -> str:
    return (scan.get("coverage") or {}).get("note") or ""


def _ranked(scan: dict, field: str, value: str) -> list[dict]:
    found = [s for s in scan.get("stocks") or [] if s.get(field) == value]
    return sorted(found, key=lambda s: -(s.get("rank") or 0))


def _my_stocks(talk: Talk) -> dict:
    from core import my_stocks
    with talk.busy("Checking your stocks"):
        return my_stocks.overview(live=True)


def _recent_listings() -> list[dict]:
    from core import universe
    return universe.recent_listings(180)


def _scoreboard() -> dict:
    from core import track
    return track.scoreboard()


# ── the page ─────────────────────────────────────────────────────────────────
def open_page(talk: Talk, browser: bool) -> int:
    """Keep the page running until Ctrl+C. Nothing stays behind afterwards."""
    from web import server

    server.serve(open_browser=browser, say=lambda text: talk.say(f"[bold]Page[/bold]  {display.escape(text)}"))
    return 0


# ── one by one, in the Terminal ──────────────────────────────────────────────
def discover(talk: Talk) -> int:
    """Every BUY stock, best first, with a key for each thing the owner can do."""
    from core import holdings, scan

    picks = _ranked(scan.latest() or {}, "verdict", "BUY")
    for i, stock in enumerate(picks, 1):
        saved = stock["symbol"] in holdings.saved()
        talk.console.print()
        display.show_stock(talk.console, stock, _position(talk, stock["symbol"]), place=f"{i} of {len(picks)}")
        talk.say(f"[bold]B[/bold] I bought it   [bold]S[/bold] {'saved already' if saved else 'save for later'}   "
                 "[bold]N[/bold] next   [bold]Q[/bold] quit")
        key = talk.key("bsnq")
        if key in (None, "q"):
            return 0
        if key == "b":
            write_down(talk, "buy", stock["symbol"])
        elif key == "s" and not saved:
            holdings.save(stock["symbol"])
            talk.say(f"Saved. You find it again with {display.command('--mine')} and on the page.")
    if picks:
        talk.say("That was the last one.")
    return 0


# ── one stock ────────────────────────────────────────────────────────────────
def one_stock(talk: Talk, typed: str) -> int:
    from core import scan

    entry = find_stock(talk, typed)
    if not entry:
        return 1
    symbol = entry["symbol"]
    if entry.get("active") is False:
        talk.say(f"[bold]{display.safe(entry['name'])} is no longer on NSE's list[/bold], so it can't be bought there.")
        position = _position(talk, symbol)
        if position:
            display.show_owned(talk.console, {}, position)
        return 0
    if scan.latest() is None:
        talk.say("StockBot hasn't checked the market yet, so it cannot compare this company with the others. "
                 "Type [bold]stockbot[/bold] first.")
        return 1
    stock = scan.stocks().get(symbol)
    if not (stock and stock.get("facts_date") and stock.get("price")):
        with talk.busy(f"Checking {display.safe(symbol)}"):
            stock = _attempt(talk, f"checking {display.safe(symbol)}", lambda: scan.one(symbol), otherwise=stock)
        if not stock:
            return 1
    position = _position(talk, symbol)
    talk.console.print()
    display.show_stock(talk.console, stock, position, full=True)
    _say_if_old(talk)
    if not position:
        talk.say(f"If you buy it in your broker app, write it down: [bold]{display.escape(display.command('--buy', symbol))}[/bold]")
    return 0


def _position(talk: Talk, symbol: str) -> dict | None:
    """What the owner has of one stock, with its KEEP, WATCH or SELL."""
    def look():
        from core import holdings, universe
        if not holdings.lots(symbol):
            return None
        return next((p for p in _my_stocks(talk).get("positions") or [] if universe.resolve(p["symbol"]) == symbol), None)
    return _attempt(talk, "checking My stocks", look)


def _say_if_old(talk: Talk) -> None:
    from core import paths, scan
    newest = scan.latest()
    if newest and not newest.get("complete"):
        talk.say(f"[yellow]{display.safe(_note(newest))}[/yellow]")
    elif newest and _attempt(talk, "looking for newer prices", scan.is_due, otherwise=False):
        display.show_old(talk.console, newest, paths.today_ist())


def find_stock(talk: Talk, typed: str, careful: bool = False, among=None) -> dict | None:
    """The company behind what was typed: a symbol in any form, or (part of) a name.

    ``careful`` asks even when only one company fits: a guess is good enough to look at
    a stock, but not to write down a purchase. ``among`` limits it to these symbols.
    """
    from core import universe

    if not universe.all_stocks():
        with talk.busy("Loading NSE's list of stocks"):
            note = universe.refresh().get("note")
        if not universe.all_stocks():
            talk.say(f"[yellow]{display.safe(note)}[/yellow]")
            return None
    entry = universe.get(typed)
    if entry and (among is None or entry["symbol"] in among):
        return entry
    wanted = _bare_name(typed)
    found = [s for s in universe.search(wanted, limit=500 if among else 10) if among is None or s["symbol"] in among]
    same = [s for s in found if _bare_name(s["name"]) == wanted]
    if len(same) == 1:
        return same[0]
    if len(found) == 1 and not careful:
        return found[0]

    if found:
        fits = "1 company fits" if len(found) == 1 else f"{len(found)} companies fit" if len(found) < 10 else "Many companies fit"
        display.show_choices(talk.console, f'{fits} "{typed}".', found[:9])
    else:
        talk.say(f'[bold]NSE has no company called "{display.safe(typed)}".[/bold]')
        found = [] if among else _similar(typed)
        if found:
            display.show_choices(talk.console, "Did you mean one of these?", found)
    if not found:
        return None
    number = talk.ask("Which one? Type its number, or press Enter to stop.")
    if number is None:
        talk.say("Type its symbol, the short name on the right, to say which one you mean.")
    elif number.isdecimal() and 1 <= int(number) <= min(len(found), 9):
        return found[int(number) - 1]
    return None


def _bare_name(text: str) -> str:
    """'Tata Steel Ltd.' and 'tata steel limited' are the same company."""
    words = re.sub(r"[^a-z0-9]+", " ", text.lower()).split()
    return " ".join(w for i, w in enumerate(words) if not (i and i == len(words) - 1 and w in ("limited", "ltd")))


def _similar(typed: str) -> list[dict]:
    """Companies whose symbol or name is spelled almost like what was typed."""
    from difflib import get_close_matches

    from core import universe
    spelled = {}
    for stock in universe.all_stocks().values():
        if stock.get("active"):
            spelled.setdefault(stock["symbol"].lower(), stock)
            spelled.setdefault(_bare_name(stock["name"]), stock)
    near = [spelled[text] for text in get_close_matches(_bare_name(typed), spelled, n=5, cutoff=0.75)]
    return list({s["symbol"]: s for s in near}.values())


# ── writing down what was bought and sold ────────────────────────────────────
def write_down(talk: Talk, side: str, typed: str, qty: int | None = None, price: float | None = None,
               on: date | None = None, yes: bool = False) -> int:
    """Record a purchase ("buy") or a sale ("sold") the owner made in their broker app."""
    from core import holdings, universe

    owned = {universe.resolve(lot["symbol"]) for lot in holdings.lots()}
    if side == "sold" and not owned:
        talk.say(f"My stocks is empty, so there is nothing to sell. Write down what you own first: "
                 f"{display.command('--buy TCS --qty 5 --price 2900')}")
        return 1
    entry = find_stock(talk, typed, careful=True, among=owned if side == "sold" else None)
    if not entry:
        if side == "sold":
            talk.say(f"You own: {display.safe(', '.join(sorted(owned)))}.")
        return _nothing_saved(talk)

    symbol, name = entry["symbol"], display.safe(display.short_name(entry))
    if qty and price:
        on = on or _last_open_day()
    else:
        qty, price, on = _ask_the_rest(talk, side, symbol, name, qty, price, on)
    if not (qty and price and on):
        if not talk.keyboard:
            talk.say(f"Say how many and at what price, like this: "
                     f"{display.command('--' + side, symbol)} --qty 5 --price 2900")
        return _nothing_saved(talk)

    doubts = _attempt(talk, "checking this against real prices",
                      lambda: _doubts(entry, side, qty, price, on), otherwise=[])
    for doubt in doubts:
        talk.say(f"[yellow]{display.safe(doubt)}[/yellow]")
    if doubts and not yes and not talk.sure("Write it down anyway?"):
        if not talk.keyboard:
            talk.say("If it is right, type the same again with --yes at the end.")
        return _nothing_saved(talk)
    save = _save_purchase if side == "buy" else _save_sale
    try:
        save(talk, symbol, name, qty, price, on)
    except (ValueError, LookupError) as e:
        talk.say(f"[red]{display.safe(e)}[/red]")
        return _nothing_saved(talk)
    except Exception:
        _log_problem("writing that down")
        talk.say(f"[red]Something went wrong while saving.[/red] Look in {display.command('--mine')} if it is there "
                 "before you type it again. The details are in data/run/terminal.log")
        return 1
    return 0


def _nothing_saved(talk: Talk) -> int:
    talk.say("[bold]Nothing was written down.[/bold]")
    return 1


def _ask_the_rest(talk: Talk, side: str, symbol: str, name: str, qty, price, on) -> tuple:
    """Ask for what was not typed in the command. A None in the answer means: stop."""
    if not talk.keyboard:
        return qty, price, on
    did = "buy" if side == "buy" else "sell"
    talk.say(f"First {did} {name} in your broker app. Then write down here what you {'paid' if side == 'buy' else 'got'}.")
    if side == "buy" and not qty:
        tip = _attempt(talk, "working out a sensible amount", lambda: _sensible_amount(symbol))
        if tip:
            talk.say(f"[dim]{display.safe(tip)}[/dim]")
    qty = qty or _ask(talk, f"How many shares did you {did}?", _whole)
    price = price or (qty and _ask(talk, "What was the price of one share, in ₹?", _number))
    day = _last_open_day()
    on = on or (price and _ask(talk, f"Which day was it? Press Enter for {display.day(day)}.", _day, day))
    return qty, price, on


def _sensible_amount(symbol: str) -> str:
    """The same tip the page gives: how much of this stock would be careful."""
    from core import money_profile, my_stocks, portfolio, scan
    stock = scan.stocks().get(symbol)
    if not stock:
        return ""
    tip = portfolio.suggest_amount(stock, money_profile.load(), my_stocks.overview(live=False)["positions"])
    return " ".join(display.texts([tip.get("why"), *(tip.get("warnings") or [])]))


def _ask(talk: Talk, question: str, read, for_enter=None):
    """Ask up to three times, then give up. ``for_enter`` is the answer for only Enter."""
    for _ in range(3):
        typed = talk.ask(question)
        if not typed:
            return for_enter if typed == "" else None
        try:
            return read(typed)
        except argparse.ArgumentTypeError as e:
            talk.say(f"[yellow]{display.safe(e)}[/yellow]")
    return None


def _last_open_day() -> date:
    """Today, or the last day NSE was open: a purchase cannot have happened on a Sunday."""
    from core import nse_calendar, paths
    now = paths.now_ist()
    day = now.date() - timedelta(days=now.hour < 9)
    for _ in range(15):
        if nse_calendar.is_trading_day(day):
            return day
        day -= timedelta(days=1)
    return now.date()


def _doubts(entry: dict, side: str, qty: int, price: float, on: date) -> list[str]:
    """What looks like a typing mistake. A wrong price would later raise a false SELL alarm."""
    from core import holdings, nse_calendar

    doubts = []
    real = _real_price(entry["symbol"], on)
    if real:
        low, high, when = real
        if not low * (1 - PRICE_MAY_DIFFER) <= price <= high * (1 + PRICE_MAY_DIFFER):
            cost = f"was {display.rupees(low)}" if low == high else f"was between {display.rupees(low)} and {display.rupees(high)}"
            doubts.append(f"You typed {_exact(price)} for one share, but the real price {cost} on {when}.")
    if side == "buy" and entry.get("active") is False:
        doubts.append("This company is no longer on NSE's list.")
    if (entry.get("listed_on") or "") > on.isoformat():
        doubts.append(f"This company joined NSE on {display.day(entry['listed_on'])}, after {display.day(on)}.")
    elif not nse_calendar.is_trading_day(on):
        doubts.append(f"NSE was closed on {display.day(on)}.")
    same = {"qty": qty, "price": price, "on": on.isoformat()}
    if side == "buy" and any(all(lot.get(k) == v for k, v in same.items()) for lot in holdings.lots(entry["symbol"])):
        doubts.append("You already wrote down exactly this purchase.")
    return doubts


def _exact(price: float) -> str:
    """The price as it was typed: ₹2,900 or ₹2,900.50."""
    return display.rupees(price, paise=price != int(price))


def _real_price(symbol: str, on: date) -> tuple[float, float, str] | None:
    """The lowest and highest price of that day as it was printed then, or the newest price
    for a day NSE has not published yet. None when there is nothing to compare with."""
    from core import prices

    if on.isoformat() <= (prices.last_date() or ""):
        low, high = (prices.panel(field, 400, adjusted=False) for field in ("low", "high"))
        if symbol not in low:
            return None
        days = low[symbol].loc[(on - timedelta(days=10)).isoformat():on.isoformat()].dropna()
        if days.empty:
            return None
        when = days.index[-1]
        return float(days.iloc[-1]), float(high.at[when, symbol]), display.day(when)
    now = prices.live([symbol]).get(symbol)
    return (now["price"], now["price"], display.day(now["at"])) if now else None


def _save_purchase(talk: Talk, symbol: str, name: str, qty: int, price: float, on: date) -> None:
    from core import holdings, scan

    stock = _attempt(talk, "reading StockBot's answer for it", lambda: scan.stocks().get(symbol))
    holdings.buy(symbol, qty, price, on.isoformat(), snapshot=_snapshot(stock))
    talk.say(f"[bold green]Written down:[/bold green] {display.many(qty, 'share')} of {name} at {_exact(price)} "
             f"on {display.day(on)}, {display.rupees(qty * price)} in all.")
    talk.say(f"StockBot watches it now and tells you if it is time to sell: {display.command('--mine')}")
    if stock and stock.get("verdict") != "BUY":
        talk.say(f"[yellow]StockBot says DON'T BUY for this one:[/yellow] {display.safe(stock.get('headline'))}")


def _snapshot(stock: dict | None) -> dict | None:
    """StockBot's answer on the day of the purchase, to look back at later."""
    if not stock:
        return None
    return {key: stock.get(key) for key in ("verdict", "code", "rank", "pillars", "price_date")}


def _save_sale(talk: Talk, symbol: str, name: str, qty: int, price: float, on: date) -> None:
    from core import holdings, tax

    lots = holdings.lots(symbol)
    sales = holdings.sell(symbol, qty, price, on.isoformat())
    talk.say(f"[bold green]Written down:[/bold green] you sold {display.many(qty, 'share')} of {name} at "
             f"{_exact(price)} on {display.day(on)}, {display.rupees(qty * price)} in all.")
    gain = sum(sale.get("gain") or 0 for sale in sales)
    line = f"You {'made' if gain >= 0 else 'lost'} {display.rupees(abs(gain))} on it."
    owed = _attempt(talk, "working out the tax", lambda: tax.estimate(lots, price, qty, on.isoformat())) or {}
    if (owed.get("tax_now") or 0) > 0:
        line += f" Keep about {display.rupees(owed['tax_now'])} aside for tax."
    talk.say(line)


# ── new on NSE ───────────────────────────────────────────────────────────────
def new_on_nse(talk: Talk) -> int:
    from core import scan, universe
    with talk.busy("Asking NSE for new companies"):
        checked = universe.refresh()
    talk.console.print()
    display.show_new(talk.console, universe.recent_listings(180), scan.stocks(), MOST_SHOWN, checked.get("note"))
    return 0


def mine(talk: Talk) -> int:
    from core import scan
    owned = _my_stocks(talk)
    talk.console.print()
    display.show_mine(talk.console, owned)
    if owned.get("positions"):
        if scan.latest() is None:
            talk.say("[yellow]StockBot hasn't checked the market yet.[/yellow] Type [bold]stockbot[/bold] "
                     "to get an answer for each stock.")
        else:
            _say_if_old(talk)
    return 0


# ── start ────────────────────────────────────────────────────────────────────
def run(talk: Talk, args: argparse.Namespace) -> int:
    """The normal run: update, show the result, then the page or one stock at a time."""
    # stockbot-quick runs --top 100. Nobody can want 100 on one screen, so that is how a
    # quick look without updating is recognised.
    quick = (args.top or 0) > MOST_SHOWN and not args.all
    update = Update("skipped") if quick else bring_up_to_date(talk)
    report(talk, update, min(args.top or SHOWN, MOST_SHOWN))
    if update.stopped:
        talk.say("To open the page with these answers, type [bold]stockbot-quick[/bold]")
        return 0
    if args.no_prompt or not talk.keyboard:
        return 1 if update.how == "failed" else 0
    if args.terminal:
        return discover(talk)
    return open_page(talk, browser=not args.no_page)


def main(argv: list[str] | None = None, talk: Talk | None = None) -> int:
    args = _read_command(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")     # a window that cannot show ₹ must not stop StockBot
    talk = talk or Talk(Console(highlight=False, emoji=False), _has_keyboard())
    if args.no_prompt:
        talk.keyboard = False
    if args.ticker:
        doing, work = "looking up that company", lambda: one_stock(talk, " ".join(args.ticker))
    elif args.mine:
        doing, work = "checking My stocks", lambda: mine(talk)
    elif args.buy or args.sold:
        doing, work = "writing that down", lambda: write_down(
            talk, "buy" if args.buy else "sold", " ".join(args.buy or args.sold), args.qty, args.price, args.date, args.yes)
    elif args.new:
        doing, work = "reading the new listings", lambda: new_on_nse(talk)
    else:
        doing, work = "getting the results ready", lambda: run(talk, args)
    try:
        return _attempt(talk, doing, work, otherwise=1)
    except KeyboardInterrupt:
        talk.console.print()
        talk.say("Stopped.")
        return 130


if __name__ == "__main__":
    code = main()
    if any(thread.name == "update" for thread in threading.enumerate()):
        # A download that still waits for a website would keep this window busy. Every
        # file is saved in one step, so leaving now cannot damage anything.
        sys.stdout.flush()
        os._exit(code)
    sys.exit(code)
