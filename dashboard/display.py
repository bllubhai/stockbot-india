"""
Everything StockBot prints in the Terminal.

Each function gets a rich Console and plain data. It prints and decides nothing, so a
test can turn any screen into text. The words are the ones the page uses.

Names, reasons and headlines come from websites. They always pass through ``safe()``:
square brackets stay square brackets instead of becoming colours, and control codes
cannot move the cursor. A number nobody knows is a dash, never a 0.
"""

from __future__ import annotations

import re
import shlex
from datetime import date

from rich import box
from rich.console import Console, Group
from rich.markup import escape
from rich.padding import Padding
from rich.panel import Panel
from rich.progress import BarColumn, Progress, TextColumn
from rich.table import Column, Table
from rich.text import Text

WIDEST = 100                               # longer lines are hard to read
UNKNOWN = "–"

COLOUR = {"BUY": "bold green", "KEEP": "bold green", "WATCH": "bold yellow",
          "SELL": "bold red", "DON'T BUY": "bold red"}
URGENCY = {"SELL": 0, "WATCH": 1, "KEEP": 2}
SIZE = {"Big": "Big company", "Medium": "Medium-size company", "Small": "Small company", "Tiny": "Tiny company"}
SELLING = {"Easy": "easy to sell", "OK": "fairly easy to sell", "Hard": "hard to sell quickly"}
PARTS = (("company", "Company", "Healthier than {}% of similar companies"),
         ("price", "Price", "Cheaper than {}% of similar companies"),
         ("trend", "Trend", "Rising more steadily than {}% of stocks"))


# ── words and numbers ────────────────────────────────────────────────────────
def plain(text) -> str:
    """Outside text on one line, without control codes."""
    text = "" if text is None else str(text)
    return " ".join("".join(c if c.isprintable() else " " for c in text).split())


def safe(text) -> str:
    """Outside text, ready to be put between rich's [colour] marks."""
    return escape(plain(text))


def texts(items) -> list[str]:
    """Reasons arrive as sentences or as {"text": sentence}."""
    found = (item.get("text") if isinstance(item, dict) else item for item in items or [])
    return [plain(text) for text in found if plain(text)]


def name_of(stock: dict) -> str:
    return plain(stock.get("name")) or plain(stock.get("symbol")) or "Unknown company"


def short_name(stock: dict) -> str:
    """'Tata Steel Limited' -> 'Tata Steel', to fit a narrow window."""
    return re.sub(r"[ ,]+(limited|ltd\.?)$", "", name_of(stock), flags=re.I)


def rupees(amount, paise: bool | None = None) -> str:
    """₹1,23,456 for big amounts, ₹350.50 for small ones, unless ``paise`` decides."""
    if not _known(amount):
        return UNKNOWN
    if paise is None:
        paise = abs(amount) < 1000
    whole, _, rest = f"{abs(amount):.{2 if paise else 0}f}".partition(".")
    whole = re.sub(r"(?<=\d)(?=(\d\d)*\d{3}$)", ",", whole)
    return f"{'-' if amount < 0 else ''}₹{whole}{'.' + rest if rest else ''}"


def moved(pct) -> str:
    """'up 4.1%', 'down 38.2%', 'no change', or nothing when it is not known."""
    if not _known(pct):
        return ""
    return "no change" if abs(pct) < 0.05 else f"{'up' if pct > 0 else 'down'} {abs(pct):.1f}%"


def day(iso) -> str:
    """'2026-12-24' or a full time stamp -> '24 Dec 2026'."""
    try:
        d = date.fromisoformat(str(iso)[:10])
    except ValueError:
        return UNKNOWN
    return f"{d.day} {d:%b %Y}"


def many(n: int, one: str, more: str | None = None) -> str:
    """'1 stock', '2,300 stocks'."""
    return f"{n:,} {one if n == 1 else more or one + 's'}"


def held(days) -> str:
    if not _known(days):
        return ""
    if days < 1:
        return "bought today"
    if days < 45:
        return f"held {many(int(days), 'day')}"
    if days < 365:
        return f"held {many(round(days / 30.4), 'month')}"
    years = f"{days / 365.25:.1f}".removesuffix(".0")
    return f"held {years} {'year' if years == '1' else 'years'}"


def command(options: str, symbol: str = "") -> str:
    """What to type, as it can be copied. M&M needs quotes, or the shell cuts it in two."""
    return f"stockbot {options}" + (f" {shlex.quote(symbol)}" if symbol else "")


def _known(n) -> bool:
    return isinstance(n, (int, float)) and not isinstance(n, bool) and n == n and abs(n) != float("inf")


# ── printing ─────────────────────────────────────────────────────────────────
def say(console: Console, markup: str = "", indent: int = 2) -> None:
    """One paragraph. Lines that do not fit continue under its first word."""
    console.print(Padding(_text(markup), (0, 0, 0, indent), expand=False), width=_width(console))


def _text(markup: str, **more) -> Text:
    # rich would turn ":fire:" in a company name into a picture.
    return Text.from_markup(markup, emoji=False, **more)


def _width(console: Console) -> int:
    return min(console.width, WIDEST)


def _points(items, mark: str, colour: str) -> Table:
    """A list with a coloured mark in front of every line."""
    table = Table.grid(padding=(0, 1))
    table.add_column(width=1)
    table.add_column()
    for text in texts(items):
        table.add_row(Text(mark, style=colour), Text(text))
    return table


def _stamp(answer) -> Text:
    answer = plain(answer) or UNKNOWN
    return Text(answer, style=COLOUR.get(answer, "bold"))


# ── a run ────────────────────────────────────────────────────────────────────
def show_checked(console: Console, scan: dict, start: str) -> None:
    """Which day the answers are for, and how many stocks were reached."""
    covered = scan.get("coverage") or {}
    missed = len(covered.get("no_answer") or [])
    say(console, f"{f'[bold]{start}[/bold] ' if start else ''}Prices of {day(scan.get('price_date'))}, "
                 f"{many(covered.get('judged') or 0, 'stock')} checked{f', {missed:,} could not be' if missed else ''}.")


def show_old(console: Console, scan: dict, today: date, tried: bool = False) -> None:
    """For answers that NSE has newer prices than. ``tried`` means an update was tried just
    now and said what to do, so only answers that are really old need another warning."""
    try:
        age = (today - date.fromisoformat(scan["price_date"])).days
    except (KeyError, TypeError, ValueError):
        age = 0
    if age > 7:
        say(console, f"[bold yellow]These answers are {age} days old.[/bold yellow] Prices have moved since. "
                     "Type [bold]stockbot[/bold] to update before you act on them.")
    elif not tried:
        say(console, "[yellow]NSE has newer prices than these.[/yellow] Type [bold]stockbot[/bold] to get them.")


def show_attention(console: Console, positions: list[dict]) -> None:
    """Owned stocks that say SELL or WATCH. Every SELL is shown, however many there are."""
    if not positions:
        return
    ranked = _by_urgency(positions)
    look = [p for p in ranked if _answer(p) != "KEEP"]
    if not look:
        say(console, f"[bold]My stocks[/bold]  Nothing to do. {many(len(positions), 'stock')}, "
                     f"{'it says' if len(positions) == 1 else 'all say'} [bold green]KEEP[/bold green].")
        return
    sells = sum(_answer(p) == "SELL" for p in look)
    shown = look[:max(4, sells)]
    say(console, f"[bold]My stocks: look at these first[/bold]  [dim]What to do: {command('--mine')}[/dim]")
    table = Table.grid(padding=(0, 2))
    table.add_column(width=5)
    table.add_column()
    for p in shown:
        table.add_row(_stamp(_answer(p)), _text(
            f"[bold]{safe(short_name(p))}[/bold]{_after_comma(moved(p.get('gain_pct')))}. {_headline(p)}"))
    console.print(Padding(table, (0, 0, 0, 2), expand=False), width=_width(console), highlight=False)
    if len(look) > len(shown):
        say(console, f"[dim]and {len(look) - len(shown)} more to watch[/dim]", indent=9)


def show_picks(console: Console, picks: list[dict], count: int, near: list[dict], owned=(), old_day: str | None = None) -> None:
    """The best BUY stocks: name, price, size and the reason in one line. A window that is
    high enough also gets the worst risk of each. ``old_day`` is set when the answers are
    not of NSE's newest day, so that an old answer is never called today's."""
    when = f"on {day(old_day)}" if old_day else "today"
    if not picks:
        say(console, f"[bold]No stock {'passed' if old_day else 'passes'} every check {when}.[/bold] "
                     "That happens, and waiting costs nothing.")
        if near:
            names = ", ".join(safe(short_name(s)) for s in near[:3])
            say(console, f"Closest, but still [bold red]DON'T BUY[/bold red]: {names}.")
        return
    shown, high = picks[:count], console.height >= 30 or not console.is_terminal
    passes = many(len(picks), "stock") + (" passed" if old_day else " passes" if len(picks) == 1 else " pass")
    best = "" if len(picks) == len(shown) else f" The {len(shown)} best:" if len(shown) > 1 else " The best one:"
    say(console, f"[bold green]BUY[/bold green]  [bold]{passes} every check {when}.{best}[/bold]")
    for i, stock in enumerate(shown, 1):
        row = Table.grid(padding=(0, 1), expand=True)
        row.add_column(width=2, justify="right")
        row.add_column(ratio=1, no_wrap=True, overflow="ellipsis")
        row.add_column(no_wrap=True)
        row.add_column(width=10, justify="right", no_wrap=True)
        row.add_column(width=6, no_wrap=True)
        yours = "  [cyan]yours[/cyan]" if stock.get("symbol") in owned else ""
        row.add_row(str(i), _text(f"[bold]{safe(short_name(stock))}[/bold]{yours}"),
                    _text(f"[dim]{safe(stock.get('symbol'))}[/dim]"), rupees(stock.get("price")), Text(plain(stock.get("size"))))
        console.print(Padding(row, (0, 0, 0, 2)), width=_width(console), highlight=False)
        risk = _first_sentence(texts(stock.get("risks"))[0]) if high and texts(stock.get("risks")) else ""
        warnings = ["Read the warning first."] if stock.get("serious") else []
        if stock.get("selling") == "Hard" and "hard to sell" not in risk.lower():
            warnings.append("Hard to sell quickly.")
        room = _width(console) - 5 - sum(len(w) + 1 for w in warnings)
        say(console, " ".join([safe(_reason(stock, room)), *(f"[yellow]{w}[/yellow]" for w in warnings)]), indent=5)
        if risk:
            line = _text(f"[red]![/red] {safe(risk)}", overflow="ellipsis")
            line.no_wrap = True
            console.print(Padding(line, (0, 0, 0, 5)), width=_width(console))
    say(console, f"[dim]Every pick has risks. More about one: {command('--ticker', 'NAME')}[/dim]")


def _reason(stock: dict, room: int) -> str:
    """The best fact about the business and about the price, in the stock's own numbers.
    The headline would be the same sentence for most picks."""
    pillars = stock.get("pillars") or {}
    good = [texts((pillars.get(part) or {}).get("good")) for part in ("company", "price")]
    facts = [_first_sentence(found[0]) for found in good if found]
    if len(" ".join(facts)) > room:
        facts = facts[:1]
    return " ".join(facts) or plain(stock.get("headline")) or _labels(stock)


def _first_sentence(text: str) -> str:
    return re.split(r"(?<=[.!?]) ", text)[0]


def show_joined(console: Console, listings: list[dict], added: int) -> None:
    """How many companies joined NSE, so the owner sees the list grow by itself."""
    joined, since = (added, "since the last update") if added else (_joined_lately(listings), "in the last month")
    line = f"{many(joined, 'company', 'companies') if joined else 'No company'} joined {since}."
    say(console, f"[bold]New on NSE[/bold]  {line}" + (f" Details: {command('--new')}" if joined else ""))


def _joined_lately(listings: list[dict]) -> int:
    return sum(s.get("days_listed") is not None and s["days_listed"] <= 31 for s in listings)


def show_trial(console: Console, board: dict | None) -> None:
    """What is known about the BUY rule's record. Never sounds better than the record."""
    buy = (board or {}).get("buy") or {}
    said = texts(buy.get("text"))
    unproven = "Nobody knows yet if BUY picks do better than a simple index fund."
    if buy.get("finished"):
        line = " ".join(said[:2])
    else:
        line = f"{said[0]} {unproven}" if said else f"On trial. {unproven}"
    say(console, f"[bold]Track record[/bold]  {safe(line)}")


def _answer(position: dict) -> str:
    return plain((position.get("answer") or {}).get("answer")) or UNKNOWN


def _headline(position: dict) -> str:
    return safe((position.get("answer") or {}).get("headline") or "StockBot has no answer for it yet.")


def _by_urgency(positions: list[dict]) -> list[dict]:
    return sorted(positions, key=lambda p: (URGENCY.get(_answer(p), 1), not (p.get("answer") or {}).get("urgent"),
                                            -(p.get("value") or 0)))


def _after_comma(words: str) -> str:
    return f", {words}" if words else ""


def _labels(stock: dict) -> str:
    """'Company: Strong. Price: Fair.' for a stock without a headline."""
    pillars = stock.get("pillars") or {}
    return " ".join(f"{title}: {(pillars.get(key) or {}).get('label') or 'Not known'}." for key, title, _ in PARTS)


# ── one stock ────────────────────────────────────────────────────────────────
def show_stock(console: Console, stock: dict, position: dict | None = None, place: str = "", full: bool = False) -> None:
    """The certificate: the final answer first, then what it is based on. ``full`` leaves
    no weak point out; without it only the worst ones are shown."""
    buy = stock.get("verdict") == "BUY"
    top = Table.grid(expand=True, padding=(0, 2))
    top.add_column(ratio=1)
    top.add_column(justify="right", no_wrap=True)
    word = _stamp(stock.get("verdict"))
    top.add_row(_text(f"[bold]{safe(name_of(stock))}[/bold]  [dim]{safe(stock.get('symbol'))}[/dim]"),
                Padding(word, (0, 1), style=f"{word.style} reverse"))

    kind = [stock.get("industry") or stock.get("sector"),
            ", ".join(filter(None, [SIZE.get(stock.get("size")), SELLING.get(stock.get("selling"))]))]
    change = moved(stock.get("change_1d"))
    price = f"[bold]{rupees(stock.get('price'))}[/bold]" if _known(stock.get("price")) else "Price not known"
    if stock.get("price_date"):
        price += f"{_after_comma(change)} on {day(stock['price_date'])}"

    parts: list = [top]
    if any(kind):
        parts.append(_text(". ".join(safe(k) for k in kind if k) + "."))
    parts += [_text(price), "", _text(f"[bold]{safe(stock.get('headline') or _labels(stock))}[/bold]")]
    if stock.get("pillars"):
        parts += ["", _pillars(stock["pillars"])]
    risks = _weak_points(stock) if full else stock.get("risks")
    lists = ([("Why", stock.get("why"), "+", "green"), ("Watch out", risks, "!", "red")] if buy else
             [("Why not", stock.get("blockers"), "x", "red"), ("On the good side", stock.get("why"), "+", "green"),
              ("Watch out", risks, "!", "red")])
    for title, items, mark, colour in lists:
        if texts(items):
            parts += ["", _text(f"[bold]{title}[/bold]"), _points(items, mark, colour)]
    if plain(stock.get("flip")):
        change_it = "This would become DON'T BUY if:" if buy else "What would change this:"
        parts += ["", _text(f"[bold]{change_it}[/bold] {safe(stock['flip'])}")]

    if position:
        show_owned(console, stock, position)
    console.print(Panel(Group(*parts), box=box.DOUBLE, border_style="yellow", padding=(0, 2),
                        subtitle=_text(safe(place)) if place else None, subtitle_align="right"),
                  width=_width(console), highlight=False)


def _weak_points(stock: dict) -> list[str]:
    """The four worst risks, then everything else that speaks against the stock, once."""
    found = texts(stock.get("risks"))
    for part in (stock.get("pillars") or {}).values():
        for text in texts(part.get("bad")):
            if not any(text in said for said in found + texts(stock.get("blockers"))):
                found.append(text)
    return found


def show_owned(console: Console, stock: dict, position: dict) -> None:
    """For a stock the owner has: whether to keep it. DON'T BUY alone could scare them into selling."""
    word = _answer(position)
    line = (f"You own {_shares(position.get('qty'))}{_after_comma(moved(position.get('gain_pct')))}. "
            f"[{COLOUR.get(word, 'bold')}]{word}[/]: {_headline(position)}")
    if stock.get("verdict") == "DON'T BUY" and word in ("KEEP", "WATCH"):
        line += " [dim](DON'T BUY only means: don't buy more now.)[/dim]"
    say(console, line)


def _pillars(pillars: dict) -> Table:
    table = Table.grid(padding=(0, 2))
    for column in ({"width": 7}, {"width": 10}, {"no_wrap": True}, {"ratio": 1}):
        table.add_column(**column)
    for key, title, sentence in PARTS:
        part = pillars.get(key) or {}
        rank = part.get("rank")
        known = _known(rank)
        full = max(0, min(10, round(rank / 10))) if known else 0
        # Rounded down: 99.7 must not become "healthier than 100% of companies".
        table.add_row(title, _text(f"[yellow]{'█' * full}[/yellow][dim]{'░' * (10 - full)}[/dim]"),
                      Text(plain(part.get("label")) or "Not known", style="bold"),
                      sentence.format(int(rank)) if known else "StockBot has no answer for this part yet")
    return table


def _shares(qty) -> str:
    return "shares" if not _known(qty) else f"{qty:,.0f} share{'' if qty == 1 else 's'}"


# ── my stocks ────────────────────────────────────────────────────────────────
def show_mine(console: Console, mine: dict) -> None:
    """Every owned stock with KEEP, WATCH or SELL, the most urgent first."""
    positions = mine.get("positions") or []
    if mine.get("notice"):
        say(console, f"[yellow]{safe(mine['notice'])}[/yellow]")
    if not positions:
        say(console, "[bold]You haven't added any stocks yet.[/bold]")
        say(console, "When you buy a stock in your broker app, write it down here, and StockBot will tell you "
                     f"if it is time to sell it: {command('--buy TCS --qty 5 --price 2900')}")
    else:
        week = mine.get("week") or {}
        say(console, f"[bold]{safe(week.get('todo') or 'My stocks')}[/bold]")
        if mine.get("live_at"):
            live = mine.get("live_source") == "live"
            say(console, f"[dim]{'Live prices of' if live else 'Closing prices of'} {day(mine['live_at'])}[/dim]")
        for position in _by_urgency(positions):
            console.print()
            _show_position(console, position)
        console.print()
        _show_totals(console, mine.get("totals") or {})
        if week.get("dates"):
            console.print()
            say(console, "[bold]Coming up for your stocks[/bold]")
        for event in (week.get("dates") or [])[:4]:
            say(console, f"{day(event.get('date'))}  {safe(event.get('name') or event.get('symbol'))}: "
                         f"{safe(event.get('text'))}")
    saved = [plain(s) for s in mine.get("saved") or []]
    if saved:
        console.print()
        say(console, f"[bold]Saved for later[/bold]  {escape(', '.join(saved))}")


def _show_position(console: Console, position: dict) -> None:
    answer, word = position.get("answer") or {}, _answer(position)
    result = _result(position)
    old = ", an older price" if position.get("price_is_old") else ""
    lines = [
        _text(f"[bold]{safe(name_of(position))}[/bold]  [dim]{safe(position.get('symbol'))}[/dim]{_after_comma(result)}"),
        _text(f"[dim]{_shares(position.get('qty'))} bought at {rupees(position.get('avg_price'))}"
              f"{_after_comma(held(position.get('days_held')))}. Now {rupees(position.get('price'))}{old}.[/dim]"),
        _text(_headline(position)),
    ]
    if word != "KEEP" and texts(answer.get("why")):
        lines.append(_points(answer["why"], "!", COLOUR.get(word, "")))
    if texts(answer.get("sell_if")):
        title = "More about this:" if word == "SELL" else "StockBot would say SELL if:"
        lines += [_text(f"[dim]{title}[/dim]"), _points(answer["sell_if"], "-", "dim")]
    note = plain((answer.get("tax") or {}).get("note"))
    if note:
        lines.append(Text(note, style="dim"))
    if word == "SELL":
        lines.append(_text(f"After you sell it in your broker app, type: [bold]{escape(command('--sold', plain(position.get('symbol'))))}[/bold]"))
    table = Table.grid(padding=(0, 2))
    table.add_column(width=5)
    table.add_column()
    table.add_row(_stamp(word), Group(*lines))
    console.print(Padding(table, (0, 0, 0, 2), expand=False), width=_width(console), highlight=False)


def _result(owned: dict) -> str:
    """'up ₹750 (5.2%)'"""
    words, gain = moved(owned.get("gain_pct")), owned.get("gain")
    if not _known(gain) or words in ("", "no change"):
        return words
    way, pct = words.split()
    return f"{way} {rupees(abs(gain), paise=False)} ({pct})"


def _show_totals(console: Console, totals: dict) -> None:
    say(console, f"[bold]In all[/bold]  You paid {rupees(totals.get('invested'))}, worth {rupees(totals.get('value'))} now"
                 f"{_after_comma(_result(totals))}.")
    index, against = totals.get("index_value"), totals.get("vs_index")
    if _known(index) and _known(against):
        better = "You did better." if against > 0 else "The fund did better." if against < 0 else "The same."
        say(console, f"The same money in an index fund would be {rupees(index)}. {better}")


# ── new on NSE ───────────────────────────────────────────────────────────────
def show_new(console: Console, listings: list[dict], stocks: dict, count: int, note: str | None = None) -> None:
    """Companies that joined NSE, newest first."""
    month = _joined_lately(listings)
    joined = many(month, "company", "companies") if month else "No company"
    say(console, f"[bold]{joined} joined NSE in the last month.[/bold]")
    say(console, "StockBot adds every new company to its list by itself. It needs about 6 months of prices "
                 "before it can say BUY.")
    if note:
        say(console, f"[yellow]{safe(note)}[/yellow]")
    if not listings:
        return
    console.print()
    table = Table(box=box.SIMPLE_HEAD, header_style="dim", expand=True, padding=(0, 1), show_edge=False)
    table.add_column("Joined", no_wrap=True)
    table.add_column("Company", ratio=1, no_wrap=True, overflow="ellipsis")
    table.add_column("Symbol", no_wrap=True)
    table.add_column("Price", justify="right", no_wrap=True)
    table.add_column("Answer", no_wrap=True)
    for listing in listings[:count]:
        stock = stocks.get(listing.get("symbol")) or {}
        early = stock.get("code") == "TOO_NEW" or not stock.get("verdict")
        table.add_row(day(listing.get("listed_on")), Text(short_name(listing)), Text(plain(listing.get("symbol"))),
                      rupees(stock.get("price")), Text("Too new", style="dim") if early else _stamp(stock["verdict"]))
    console.print(Padding(table, (0, 0, 0, 1)), width=_width(console), highlight=False)
    if len(listings) > count:
        say(console, f"[dim]{len(listings) - count:,} more joined in the last 6 months. The page shows all of them.[/dim]")


# ── which company? ───────────────────────────────────────────────────────────
def show_choices(console: Console, heading: str, found: list[dict]) -> None:
    """A numbered list to choose from, with the symbol that can be typed instead."""
    say(console, f"[bold]{safe(heading)}[/bold]")
    table = Table.grid(padding=(0, 2))
    table.add_column(justify="right", width=2)
    table.add_column()
    table.add_column(no_wrap=True)
    for i, stock in enumerate(found, 1):
        gone = " [dim](no longer on NSE)[/dim]" if stock.get("active") is False else ""
        table.add_row(str(i), _text(f"{safe(name_of(stock))}{gone}"), Text(plain(stock.get("symbol")), style="bold"))
    console.print(Padding(table, (0, 0, 0, 2), expand=False), width=_width(console), highlight=False)


# ── while updating ───────────────────────────────────────────────────────────
class UpdateBar:
    """One line while StockBot updates: the step in plain words, a bar and the time left.

    Draws nothing when the output is not a Terminal, for example a file.
    """

    def __init__(self, console: Console):
        self._bar = Progress(
            TextColumn("  {task.description}", markup=False,
                       table_column=Column(ratio=1, no_wrap=True, overflow="ellipsis")),
            BarColumn(bar_width=16, complete_style="yellow", finished_style="yellow"),
            TextColumn("{task.fields[left]}", style="dim", markup=False, table_column=Column(width=23, no_wrap=True)),
            console=console, transient=True, expand=True, disable=not console.is_terminal)
        self._task = self._bar.add_task("Starting", total=100, left="")

    def __enter__(self) -> "UpdateBar":
        self._bar.start()
        return self

    def __exit__(self, *_) -> None:
        self._bar.stop()

    def show(self, state: dict) -> None:
        """``state`` is what ``scan.progress_now()`` returns."""
        pct = state.get("pct") if _known(state.get("pct")) else 0
        self._bar.update(self._task, completed=pct, description=plain(state.get("step")) or "Starting",
                         left=f"{pct:3.0f}%  {time_left(state.get('seconds_left'))}")


def time_left(seconds) -> str:
    if not _known(seconds):
        return ""
    if seconds < 90:
        return "under 2 min left"
    return f"about {round(seconds / 60)} min left"
