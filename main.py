#!/usr/bin/env python3
"""
STOCKBOT INDIA — Buy / Sell Research Tool
==========================================
Scans NSE stocks across 7 factors + live news and gives clear BUY / SELL / HOLD advice.

Usage:
  python main.py                    # Scan Nifty 500 stocks (fast, ~5 min)
  python main.py --all              # Scan ALL NSE listed stocks (~1900 stocks, 30-40 min)
  python main.py --top 50           # Scan top N stocks from the list
  python main.py --ticker RELIANCE  # Deep dive into one stock
"""

import sys
import os
import argparse
import time
import json
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed

from rich.console import Console
from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn
from rich.panel import Panel
from rich.rule import Rule
from rich import box
from rich.table import Table

sys.path.insert(0, os.path.dirname(__file__))

from core.analyzer import StockAnalyzer
from core.nse_loader import fetch_all_nse_stocks, fetch_nifty500
from core.market_timer import market_status, get_ist_now
from core.history import HistoryStore
from dashboard.display import (
    console, header_banner, show_market_status,
    render_results_table, render_buy_recommendations,
    render_sell_warnings, render_simple_advice, render_portfolio,
    render_backtest_summary,
)
from core.portfolio import allocate_portfolio, portfolio_summary
from watchlist_500 import WATCHLIST as NIFTY500

DATA_DIR     = os.path.join(os.path.dirname(__file__), "data")
RESULTS_FILE = os.path.join(DATA_DIR, "last_scan.json")
HISTORY_FILE = os.path.join(DATA_DIR, "scan_history.jsonl")
os.makedirs(DATA_DIR, exist_ok=True)

analyzer = StockAnalyzer()

# Parallel-scan tuning. Yahoo Finance bans aggressive callers, so the real
# protection isn't the worker count — it's a global minimum gap between the
# *start* of consecutive yfinance calls. 8 workers overlap the ~1–2s per-ticker
# I/O latency; the throttle keeps the aggregate request rate Yahoo-safe.
DEFAULT_WORKERS  = 8
_MIN_CALL_GAP    = 0.12   # seconds between yfinance call starts (~8 req/s ceiling)
_throttle_lock   = threading.Lock()
_next_call_at    = [0.0]


def _throttle():
    """Block until this thread is cleared to start its yfinance call.

    Reserves the next time-slot under the lock, then sleeps outside it so the
    spacing is enforced globally without serializing the network I/O itself.
    """
    with _throttle_lock:
        now    = time.monotonic()
        target = max(now, _next_call_at[0])
        _next_call_at[0] = target + _MIN_CALL_GAP
        wait = target - now
    if wait > 0:
        time.sleep(wait)


def _analyze_one(ticker: str) -> dict:
    """Throttled single-ticker analysis for use inside the thread pool."""
    _throttle()
    try:
        return analyzer.analyze(ticker)
    except Exception as e:  # never let one bad ticker kill the pool
        return {"ticker": ticker, "error": str(e)}


# ──────────────────────────────────────────────────────────────────────────────
def run_scan(watchlist: dict, label: str = "Scan", workers: int = DEFAULT_WORKERS,
             prompt: bool = True):
    """Analyze every ticker in watchlist and print BUY/SELL advice."""
    header_banner()
    status = market_status()
    show_market_status(status)
    console.print(f"  [dim]{label}  •  {get_ist_now().strftime('%d %b %Y  %I:%M %p IST')}[/dim]\n")
    console.print(
        f"  [cyan]Scanning [bold]{len(watchlist)}[/bold] stocks "
        f"[dim]({workers} parallel workers)[/dim] …[/cyan]\n"
    )

    # Load past-run history once. Scoring stays pure; this only enriches results.
    history = HistoryStore(HISTORY_FILE)

    results = []
    tickers = list(watchlist.keys())

    # Fan the per-ticker analysis out across a thread pool. Each task is mostly
    # network I/O (yfinance + Screener + Google News), so threads overlap well
    # despite the GIL. _analyze_one() self-throttles to stay Yahoo-safe.
    # history.enrich() runs here in the main thread as results land, so the
    # in-memory history index is never touched concurrently.
    with Progress(
        SpinnerColumn(spinner_name="dots2", style="yellow"),
        TextColumn("[yellow]{task.description}"),
        BarColumn(bar_width=40, style="green"),
        TextColumn("[dim]{task.completed}/{task.total}[/dim]"),
        console=console,
        transient=True,
    ) as progress:
        task = progress.add_task("Fetching data …", total=len(tickers))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {pool.submit(_analyze_one, t): t for t in tickers}
            for fut in as_completed(futures):
                result = fut.result()
                history.enrich(result)
                results.append(result)
                done = len(results)
                progress.update(
                    task,
                    completed=done,
                    description=f"Analyzed [cyan]{result.get('ticker', '')}[/cyan] …",
                )

    # Persist this scan to both the latest-snapshot file and the append-only log
    try:
        with open(RESULTS_FILE, "w") as f:
            json.dump(results, f, default=str, indent=2)
    except Exception:
        pass

    appended = history.append_all(results)
    backtest_stats = history.backtest(results, days_back=30)

    # ── Output ────────────────────────────────────────────────────────────────
    render_results_table(results)
    render_simple_advice(results)          # plain-English BUY / SELL / HOLD
    render_buy_recommendations(results)    # detailed cards for each BUY
    render_sell_warnings(results)          # red flags for each SELL
    render_backtest_summary(backtest_stats)  # accuracy of past BUYs (if any)

    errors = [r for r in results if "error" in r]
    if errors:
        console.print(f"\n  [dim]({len(errors)} tickers returned no data from Yahoo Finance)[/dim]")

    console.print(f"\n  [dim]Results saved → {RESULTS_FILE}[/dim]")
    console.print(f"  [dim]History updated → {HISTORY_FILE} (+{appended} rows)[/dim]\n")

    # ── Ask for budget and show allocation ────────────────────────────────────
    # Skipped in headless mode (scheduled scans) — there's no TTY to read from,
    # and the point of an automated run is just to append a forward-return data
    # point to history, not to allocate a budget.
    if prompt:
        _prompt_and_show_portfolio(results)

    return results


def _prompt_and_show_portfolio(results: list):
    """Ask the user for their budget, then show how to allocate it."""
    buys = [r for r in results if r.get("signal") in ("STRONG BUY", "BUY")]
    if not buys:
        return

    console.print()
    while True:
        try:
            raw = console.input(
                "  [bold yellow]Enter your investment budget (₹): [/bold yellow]"
            ).strip().replace(",", "").replace("₹", "").replace(" ", "")
            budget = float(raw)
            if budget <= 0:
                console.print("  [red]Please enter a positive amount.[/red]")
                continue
            break
        except (ValueError, EOFError):
            console.print("  [red]Invalid amount — please enter a number (e.g. 50000).[/red]")
            continue

    allocations = allocate_portfolio(results, budget=budget)
    summary = portfolio_summary(allocations, budget=budget)
    render_portfolio(allocations, summary)


# ──────────────────────────────────────────────────────────────────────────────
def single_stock_deep_dive(ticker: str):
    """Print a full factor breakdown for one stock."""
    if not ticker.upper().endswith(".NS"):
        ticker = ticker.upper() + ".NS"

    header_banner()
    console.print(f"\n  [yellow]Deep-diving into [bold]{ticker}[/bold] …[/yellow]\n")
    result = analyzer.analyze(ticker)

    if "error" in result:
        console.print(f"  [red]Could not fetch data: {result['error']}[/red]")
        return

    history = HistoryStore(HISTORY_FILE)
    history.enrich(result)
    history.append_all([result])

    upside_str = ""
    if result.get("target_price") and result.get("current_price"):
        pct = (result["target_price"] - result["current_price"]) / result["current_price"] * 100
        col = "green" if pct >= 0 else "red"
        label = "DCF fair value (model)" if result.get("target_is_dcf") else "Analyst target"
        upside_str = f"  {label}: ₹{result['target_price']:,.0f}  ([{col}]{pct:+.1f}%[/{col}])"

    # DCF cross-check line — only when DCF exists, an analyst target is the
    # headline number (so we're not repeating it), AND the estimate is in a
    # believable band vs price. A naive FCF-DCF is meaningless for heavy-capex
    # names (Reliance prints "fair value" 80% below price); showing that erodes
    # trust, so we suppress out-of-band model output rather than display noise.
    dcf_line = ""
    dup = result.get("dcf_upside")
    if (result.get("dcf_fair_value") and not result.get("target_is_dcf")
            and dup is not None and -50 <= dup <= 150):
        dcol = "green" if dup >= 0 else "red"
        dcf_line = (f"\nDCF cross-check: ₹{result['dcf_fair_value']:,.0f} "
                    f"([{dcol}]{dup:+.1f}%[/{dcol}]) [dim]— 2-stage FCF model[/dim]")

    hist_block = result.get("history") or {}
    trend_line = ""
    if hist_block.get("scans_recorded", 0) > 0:
        trend  = hist_block.get("trend", "→")
        delta  = hist_block.get("score_delta")
        consec = hist_block.get("consecutive_signal", 1)
        delta_str  = f"({'+' if (delta or 0) >= 0 else ''}{delta} vs last)" if delta is not None else ""
        consec_str = f"  •  {consec} scan{'s' if consec != 1 else ''} as {result['signal']}"
        trend_line = f"\nTrend: [bold]{trend}[/bold] {delta_str}{consec_str}  •  Recorded {hist_block.get('scans_recorded')} prior scans"

    console.print(Panel(
        f"[bold yellow]₹{result['current_price']:,.2f}[/bold yellow]{upside_str}\n"
        f"1-Day Change: {'[green]' if result['change_1d'] >= 0 else '[red]'}"
        f"{result['change_1d']:+.2f}%{'[/green]' if result['change_1d'] >= 0 else '[/red]'}\n"
        f"Signal: [bold]{result['emoji']} {result['signal']}[/bold]   Score: [bold]{result['score']}/100[/bold]\n"
        f"P/E: {result['pe']}   ROE: {result['roe']}%   D/E: {result['de_ratio']}"
        f"{dcf_line}{trend_line}",
        title=f"[bold]{result['name']}  ({ticker})[/bold]",
        border_style="yellow",
    ))

    conf = result.get("confidence", 100)
    conf_color = "green" if conf >= 80 else "yellow" if conf >= 50 else "red"
    missing_all = result.get("missing_data", [])
    console.print(
        f"  Data confidence: [{conf_color}][bold]{conf}%[/bold][/{conf_color}]"
        + (f"  [dim]Missing: {', '.join(missing_all)}[/dim]" if missing_all else "")
    )

    table = Table(box=box.SIMPLE, header_style="bold cyan", title="Factor Breakdown")
    table.add_column("Factor", width=22)
    table.add_column("Score", justify="center", width=8)
    table.add_column("Top Signal", width=45)
    table.add_column("Missing Data", width=28)

    for fname, fdata in result["factors"].items():
        top      = fdata["reasons"][0] if fdata["reasons"] else "—"
        fmissing = fdata.get("missing", [])
        s        = fdata["score"]
        color    = "green" if s >= 15 else "yellow" if s >= 8 else "red"
        miss_str = ", ".join(fmissing) if fmissing else "[dim]—[/dim]"
        table.add_row(fname, f"[{color}]{s:.0f}[/{color}]", top, f"[dim]{miss_str}[/dim]")

    console.print(table)

    if result.get("announcements"):
        tilt = result.get("announcement_score", 0)
        tcol = "green" if tilt > 0 else "red" if tilt < 0 else "dim"
        console.print(f"\n  [cyan]NSE Corporate Filings[/cyan] [dim](7-day)[/dim] "
                      f"[{tcol}]score tilt {tilt:+d}[/{tcol}]:")
        for h in result["announcements"]:
            console.print(f"    {h}")

    if result.get("news"):
        console.print("\n  [cyan]Related News:[/cyan]")
        for h in result["news"]:
            console.print(f"    {h}")

    console.print()


# ──────────────────────────────────────────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser(
        description="StockBot India — BUY / SELL research for NSE stocks",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument(
        "--all",    action="store_true",
        help="Fetch and scan ALL NSE listed stocks (~1900 stocks, takes ~35 min)",
    )
    parser.add_argument(
        "--top",    type=int, default=None,
        help="Scan top N stocks from the list (default: full Nifty 500)",
    )
    parser.add_argument(
        "--ticker", type=str, default=None,
        help="Deep-dive analysis for a single stock, e.g. --ticker RELIANCE",
    )
    parser.add_argument(
        "--workers", type=int, default=DEFAULT_WORKERS,
        help=f"Parallel scan workers (default: {DEFAULT_WORKERS}). "
             f"Higher = faster but riskier vs Yahoo Finance rate limits.",
    )
    parser.add_argument(
        "--no-prompt", action="store_true",
        help="Headless: scan and append to history without the budget prompt "
             "(for scheduled/automated runs).",
    )
    args = parser.parse_args()
    workers = max(1, args.workers)
    prompt  = not args.no_prompt

    try:
        if args.ticker:
            single_stock_deep_dive(args.ticker)

        elif args.all:
            console.print("\n  [yellow]Fetching complete NSE equity list …[/yellow]")
            all_stocks = fetch_all_nse_stocks(fallback_watchlist=NIFTY500, verbose=True)
            watchlist = all_stocks
            if args.top:
                items = list(watchlist.items())[:args.top]
                watchlist = dict(items)
            run_scan(watchlist, label=f"Full NSE Scan  ({len(watchlist)} stocks)", workers=workers, prompt=prompt)

        else:
            console.print("\n  [yellow]Fetching official NSE Nifty 500 list …[/yellow]")
            watchlist = fetch_nifty500(fallback_watchlist=NIFTY500, verbose=True)
            if args.top:
                items = list(watchlist.items())[:args.top]
                watchlist = dict(items)
            run_scan(watchlist, label=f"Nifty 500 Scan  ({len(watchlist)} stocks)", workers=workers, prompt=prompt)

    except KeyboardInterrupt:
        console.print("\n\n  [yellow]Stopped by user. Goodbye![/yellow]\n")


if __name__ == "__main__":
    main()
