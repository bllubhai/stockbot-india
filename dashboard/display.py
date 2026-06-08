"""
Terminal Dashboard - Rich-based CLI display for StockBot India
"""

from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich.columns import Columns
from rich.text import Text
from rich.rule import Rule
from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn
from rich import box
from datetime import datetime
import pytz

console = Console()
IST = pytz.timezone("Asia/Kolkata")


def header_banner():
    now = datetime.now(IST).strftime("%d %b %Y  %I:%M:%S %p IST")
    console.print()
    console.print(Panel.fit(
        f"[bold yellow]₹ STOCKBOT INDIA[/bold yellow]  [dim]|[/dim]  [cyan]Smart Market Intelligence[/cyan]\n"
        f"[dim]{now}[/dim]",
        border_style="yellow",
        padding=(0, 4),
    ))


def show_market_status(status: dict):
    color = status["color"]
    label = status["label"]
    console.print(f"\n  Market Status: [{color} bold]{label}[/{color} bold]\n")


def show_scanning_progress(tickers: list):
    with Progress(
        SpinnerColumn(spinner_name="dots", style="yellow"),
        TextColumn("[yellow]{task.description}"),
        BarColumn(bar_width=30, style="green"),
        TextColumn("[dim]{task.completed}/{task.total}[/dim]"),
        console=console,
        transient=True,
    ) as progress:
        task = progress.add_task("Scanning stocks...", total=len(tickers))
        return task, progress


def render_results_table(results: list) -> None:
    """Main summary table of all scanned stocks"""
    table = Table(
        title="[bold yellow]📊 Full Market Scan Results[/bold yellow]",
        box=box.ROUNDED,
        border_style="dim",
        header_style="bold cyan",
        show_lines=True,
    )

    table.add_column("Signal", width=14, justify="center")
    table.add_column("Company", width=18)
    table.add_column("Score", width=7, justify="right")
    table.add_column("Trend", width=10, justify="center")
    table.add_column("Data %", width=7, justify="center")
    table.add_column("Price ₹", width=9, justify="right")
    table.add_column("1D %", width=7, justify="right")
    table.add_column("P/E", width=6, justify="right")
    table.add_column("ROE %", width=7, justify="right")
    table.add_column("D/E", width=6, justify="right")
    table.add_column("Sector", width=16)

    signal_styles = {
        "STRONG BUY":  ("bold green",   "🟢🟢"),
        "BUY":         ("green",         "🟢"),
        "HOLD":        ("yellow",        "🟡"),
        "SELL":        ("red",           "🔴"),
        "STRONG SELL": ("bold red",      "🔴🔴"),
    }

    sorted_results = sorted(results, key=lambda x: x.get("score", 0), reverse=True)

    for r in sorted_results:
        if "error" in r:
            continue
        signal = r.get("signal", "HOLD")
        style, icon = signal_styles.get(signal, ("white", "⚪"))
        change = r.get("change_1d", 0)
        change_str = f"[green]+{change:.2f}%[/green]" if change >= 0 else f"[red]{change:.2f}%[/red]"

        conf = r.get("confidence", 100)
        conf_color = "green" if conf >= 80 else "yellow" if conf >= 50 else "red"
        conf_str = f"[{conf_color}]{conf}%[/{conf_color}]"

        hist = r.get("history") or {}
        trend_str = "[dim]new[/dim]"
        if hist.get("scans_recorded", 0) > 0:
            arrow  = hist.get("trend", "→")
            delta  = hist.get("score_delta")
            arrow_color = "green" if arrow == "↑" else "red" if arrow == "↓" else "yellow"
            if delta is None:
                trend_str = f"[{arrow_color}]{arrow}[/{arrow_color}]"
            else:
                sign = "+" if delta >= 0 else ""
                trend_str = f"[{arrow_color}]{arrow} {sign}{delta:.1f}[/{arrow_color}]"

        table.add_row(
            f"[{style}]{icon} {signal}[/{style}]",
            r.get("name", r["ticker"])[:18],
            f"[bold]{r.get('score', 0):.1f}[/bold]",
            trend_str,
            conf_str,
            f"₹{r.get('current_price', 0):,.0f}",
            change_str,
            f"{r.get('pe', 0):.1f}" if r.get('pe') else "—",
            f"{r.get('roe', 0):.1f}%" if r.get('roe') else "—",
            f"{r.get('de_ratio', 0):.0f}" if r.get('de_ratio') else "—",
            r.get("sector", "")[:16],
        )

    console.print(table)


_VERDICT_GLYPH = {
    "bullish": ("[green]▶[/green]",  "green"),
    "bearish": ("[red]▶[/red]",      "red"),
    "caution": ("[yellow]▶[/yellow]", "yellow"),
    "neutral": ("[dim]▶[/dim]",       "dim"),
}


def _format_chart_read(chart: dict | None, limit: int = 6) -> str:
    """Render technical_analysis output as bullets. Empty string if no signals."""
    if not chart or not chart.get("signals"):
        return ""
    out = ""
    for s in chart["signals"][:limit]:
        glyph, color = _VERDICT_GLYPH.get(s["verdict"], ("▶", "white"))
        label_color = color if color != "dim" else "white"
        out += f"  {glyph} [{label_color}]{s['name']}[/{label_color}]: {s['message']}\n"
    return out


def render_buy_recommendations(results: list) -> None:
    """Detailed BUY signal cards"""
    buys = [r for r in results if r.get("signal") in ("STRONG BUY", "BUY")]
    if not buys:
        console.print("[yellow]  No BUY signals found in this scan.[/yellow]")
        return

    console.print(Rule("[bold green]✅ BUY RECOMMENDATIONS[/bold green]", style="green"))

    for r in sorted(buys, key=lambda x: x["score"], reverse=True):
        target = r.get("target_price")
        upside = ""
        if target and r.get("current_price"):
            pct = (target - r["current_price"]) / r["current_price"] * 100
            upside = f"  Target: ₹{target:,.0f}  ([green]+{pct:.1f}% upside[/green])"

        # Data confidence line
        conf = r.get("confidence", 100)
        conf_color = "green" if conf >= 80 else "yellow" if conf >= 50 else "red"
        missing = r.get("missing_data", [])
        conf_line = f"Data confidence: [{conf_color}]{conf}%[/{conf_color}]"
        if missing:
            conf_line += f"  [dim]— missing: {', '.join(missing)}[/dim]"

        # History badge — visible only after a stock has been scanned before
        hist = r.get("history") or {}
        history_line = ""
        if hist.get("scans_recorded", 0) > 0:
            arrow  = hist.get("trend", "→")
            delta  = hist.get("score_delta")
            consec = hist.get("consecutive_signal", 1)
            first  = hist.get("first_seen")
            price_pct = hist.get("price_change_pct")
            arrow_color = "green" if arrow == "↑" else "red" if arrow == "↓" else "yellow"

            parts = [f"[{arrow_color}]Trend {arrow}[/{arrow_color}]"]
            if delta is not None:
                sign = "+" if delta >= 0 else ""
                parts.append(f"{sign}{delta:.1f} score")
            if consec >= 2:
                parts.append(f"[bold]{consec} consecutive {r['signal']}[/bold]")
            if price_pct is not None:
                pcolor = "green" if price_pct >= 0 else "red"
                psign = "+" if price_pct >= 0 else ""
                parts.append(f"price [{pcolor}]{psign}{price_pct:.1f}%[/{pcolor}] since last scan")
            if first:
                parts.append(f"[dim]first BUY {first}[/dim]")
            history_line = "[cyan]History:[/cyan] " + "  •  ".join(parts) + "\n"
        else:
            history_line = "[dim]History: first time on the BUY list[/dim]\n"

        # Factor breakdown
        factor_lines = ""
        for fname, fdata in r.get("factors", {}).items():
            top_reason = fdata["reasons"][0] if fdata["reasons"] else ""
            fmissing   = fdata.get("missing", [])
            miss_note  = f" [dim](no data: {', '.join(fmissing)})[/dim]" if fmissing else ""
            factor_lines += f"  [dim]• {fname}:[/dim] {top_reason}{miss_note}\n"

        news_lines = ""
        for headline in r.get("news", [])[:3]:
            news_lines += f"  {headline[:90]}\n"

        filing_lines = ""
        for headline in r.get("announcements", [])[:3]:
            filing_lines += f"  {headline[:90]}\n"

        chart_lines = _format_chart_read(r.get("chart_analysis"))

        content = (
            f"[bold yellow]₹{r['current_price']:,.2f}[/bold yellow]{upside}\n"
            f"Score: [bold]{r['score']:.1f}/100[/bold]  •  {conf_line}  •  Sector: {r.get('sector','')}\n"
            f"{history_line}\n"
            f"[cyan]Key Signals:[/cyan]\n{factor_lines}"
            + (f"\n[cyan]Chart Read:[/cyan]\n{chart_lines}" if chart_lines else "")
            + (f"\n[cyan]NSE Filings:[/cyan]\n{filing_lines}" if filing_lines else "")
            + (f"\n[cyan]Recent News:[/cyan]\n{news_lines}" if news_lines else "")
        )

        console.print(Panel(
            content,
            title=f"[bold green]{r['emoji']} {r['signal']} — {r['name']} ({r['ticker']})[/bold green]",
            border_style="green",
            padding=(0, 2),
        ))


def render_sell_warnings(results: list) -> None:
    sells = [r for r in results if r.get("signal") in ("STRONG SELL", "SELL")]
    if not sells:
        return

    console.print(Rule("[bold red]⚠️  SELL / AVOID[/bold red]", style="red"))
    for r in sorted(sells, key=lambda x: x["score"]):
        reasons_text = ""
        for fname, fdata in r.get("factors", {}).items():
            bad = [x for x in fdata["reasons"] if any(w in x.lower() for w in ["risk", "decline", "negative", "high", "weak", "below"])]
            if bad:
                reasons_text += f"  [dim]• {bad[0][:70]}[/dim]\n"

        chart_lines = _format_chart_read(r.get("chart_analysis"), limit=4)
        body = f"Score: [bold red]{r['score']:.1f}[/bold red]  •  Price: ₹{r['current_price']:,.2f}\n{reasons_text}"
        if chart_lines:
            body += f"\n[cyan]Chart Read:[/cyan]\n{chart_lines}"
        filing_lines = "".join(f"  {h[:90]}\n" for h in r.get("announcements", [])[:3])
        if filing_lines:
            body += f"\n[cyan]NSE Filings:[/cyan]\n{filing_lines}"

        console.print(Panel(
            body,
            title=f"[bold red]{r['emoji']} {r['signal']} — {r['name']}[/bold red]",
            border_style="red",
            padding=(0, 2),
        ))


def render_portfolio(allocations: list, summary: dict) -> None:
    """Portfolio allocation table"""
    if not allocations:
        console.print("[yellow]No allocations generated (no BUY signals).[/yellow]")
        return

    budget_label = f"₹{summary.get('budget', 0):,.0f}"
    console.print(Rule(f"[bold yellow]PORTFOLIO ALLOCATION — {budget_label}[/bold yellow]", style="yellow"))

    table = Table(box=box.SIMPLE, header_style="bold cyan")
    table.add_column("Company", width=18)
    table.add_column("Signal", width=13)
    table.add_column("Price ₹", justify="right", width=9)
    table.add_column("Shares", justify="right", width=7)
    table.add_column("Invest ₹", justify="right", width=10)
    table.add_column("Portfolio %", justify="right", width=11)
    table.add_column("Analyst Target", justify="right", width=14)

    for a in allocations:
        upside = f"[green]+{a['upside_pct']:.1f}%[/green]" if a.get("upside_pct") and a["upside_pct"] > 0 else "—"
        table.add_row(
            a["name"][:18],
            f"[green]{a['signal']}[/green]",
            f"₹{a['price']:,.0f}",
            str(a["shares"]),
            f"₹{a['invest']:,.0f}",
            f"{a['portfolio_pct']}%",
            upside,
        )

    console.print(table)

    upside_line = (
        f"\n  📈 Avg Analyst Upside: [bold green]{summary['avg_analyst_upside']}%[/bold green]"
        if summary.get("avg_analyst_upside") else ""
    )
    console.print(Panel(
        f"  💼 Stocks Selected:  [bold]{summary['stocks_count']}[/bold]\n"
        f"  💸 Total Invested:   [bold yellow]₹{summary['total_invested']:,.0f}[/bold yellow]\n"
        f"  🏦 Cash Reserve:     [bold cyan]₹{summary['remaining_cash']:,.0f}[/bold cyan]"
        + upside_line,
        title="[yellow]Portfolio Summary[/yellow]",
        border_style="yellow",
        padding=(0, 2),
    ))


def render_backtest_summary(stats: dict) -> None:
    """One-panel summary of how past BUYs are doing today.

    `stats` is whatever HistoryStore.backtest returns — empty dict means
    we don't have enough history yet, so we say so quietly and exit.
    """
    if not stats:
        console.print("\n  [dim]Backtest: not enough history yet — keep running scans.[/dim]")
        return

    days  = stats.get("days_back", 30)
    n     = stats.get("evaluated", 0)
    wins  = stats.get("winners", 0)
    rate  = stats.get("win_rate", 0)
    avg   = stats.get("avg_return", 0)
    best  = stats.get("best", {})
    worst = stats.get("worst", {})

    rate_color   = "green" if rate >= 60 else "yellow" if rate >= 45 else "red"
    avg_color    = "green" if avg  > 0  else "red"
    avg_sign     = "+" if avg >= 0 else ""

    body = (
        f"  Window:     [bold]~{days} days ago[/bold]\n"
        f"  Evaluated:  [bold]{n}[/bold] historical BUY{'s' if n != 1 else ''}\n"
        f"  Winners:    [bold]{wins}[/bold] / {n}   ([{rate_color}]{rate}% hit rate[/{rate_color}])\n"
        f"  Avg return: [{avg_color}]{avg_sign}{avg:.2f}%[/{avg_color}] in the window"
    )
    if best:
        body += f"\n  Best:       {best.get('ticker')} [green]+{best.get('return'):.1f}%[/green]"
    if worst:
        body += f"\n  Worst:      {worst.get('ticker')} [red]{worst.get('return'):.1f}%[/red]"

    console.print(Rule("[bold cyan]📈 BACKTEST — How yesterday's calls aged[/bold cyan]", style="cyan"))
    console.print(Panel(
        body,
        title="[cyan]Past BUY Performance[/cyan]",
        border_style="cyan",
        padding=(0, 2),
    ))


def render_simple_advice(results: list) -> None:
    """Super simple BUY/SELL advice in plain English"""
    console.print(Rule("[bold white]📣 SIMPLE ADVICE (Plain English)[/bold white]"))

    buys = sorted([r for r in results if r.get("signal") in ("STRONG BUY", "BUY")],
                  key=lambda x: x["score"], reverse=True)
    sells = sorted([r for r in results if r.get("signal") in ("STRONG SELL", "SELL")],
                   key=lambda x: x["score"])
    holds = [r for r in results if r.get("signal") == "HOLD"]

    if buys:
        buy_names = ", ".join(r["name"] for r in buys[:5])
        console.print(Panel(
            f"[bold green]BUY THESE:[/bold green]\n{buy_names}\n\n"
            f"[dim]These stocks have strong fundamentals, good valuations, positive news and technical momentum right now.[/dim]",
            border_style="green",
        ))

    if sells:
        sell_names = ", ".join(r["name"] for r in sells[:5])
        console.print(Panel(
            f"[bold red]SELL / AVOID THESE:[/bold red]\n{sell_names}\n\n"
            f"[dim]These stocks have weak fundamentals, high debt, poor sentiment or are overvalued.[/dim]",
            border_style="red",
        ))

    if holds:
        hold_names = ", ".join(r["name"] for r in holds[:5])
        console.print(Panel(
            f"[yellow]HOLD / WATCH:[/yellow]\n{hold_names}\n\n[dim]Neutral signals — wait for clearer trend.[/dim]",
            border_style="yellow",
        ))

    console.print()
    console.print("[dim]⚠️  This is algorithmic analysis for educational purposes. Always do your own research before investing.[/dim]")
    console.print()
