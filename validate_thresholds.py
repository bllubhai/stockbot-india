#!/usr/bin/env python3
"""
Threshold validation backtest (Phase 2, item #5).
================================================================================

The signal thresholds (≥28 STRONG BUY, ≥20 BUY, ≥12 HOLD, ≥5 SELL, else STRONG
SELL) were hand-picked and never validated. This script asks the only question
that matters: **do higher-signalled stocks actually deliver higher forward
returns?** — measured against the Nifty 50 so we're not just rewarding beta in a
rising market.

Method (no look-ahead):
  1. Take an entry scan from `data/scan_history.jsonl` (default: the earliest
     scan with a full universe — the 2026-05-01 run of ~2,144 stocks).
  2. Each ticker's entry price + signal come straight from that record.
  3. Fetch each ticker's *current* close, compute realised return.
  4. Subtract the Nifty 50 (^NSEI) return over the same window → market-relative
     excess return.
  5. Bucket by entry signal; report n, mean/median return, % positive, mean
     excess, and % beating the index per bucket.

Caveat printed in the output: this is ONE forward window, so it measures whether
the ranking *held in this regime*, not that it generalises. Re-run as more scans
accumulate to test across regimes.

Run:  python validate_thresholds.py            # uses earliest full scan
      python validate_thresholds.py 2026-05-01 # pin the entry date
"""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from datetime import datetime

import yfinance as yf

HISTORY_FILE = "data/scan_history.jsonl"
NIFTY = "^NSEI"
BUCKET_ORDER = ["STRONG BUY", "BUY", "HOLD", "SELL", "STRONG SELL"]
CHUNK = 150


def _load_entry_scan(pin_date: str | None):
    rows = [json.loads(l) for l in open(HISTORY_FILE) if l.strip()]
    by_date: dict[str, list] = defaultdict(list)
    for r in rows:
        by_date[(r.get("scan_date") or "")[:10]].append(r)
    # Pick the requested date, else the earliest date with a real universe (>100).
    if pin_date:
        date = pin_date
    else:
        full = [d for d in sorted(by_date) if len(by_date[d]) > 100]
        if not full:
            sys.exit("No scan with >100 stocks found — need a full scan to validate.")
        date = full[0]
    scan = {r["ticker"]: r for r in by_date[date] if r.get("price") and r.get("signal")}
    return date, scan


def _current_prices(tickers: list[str]) -> dict[str, float]:
    out: dict[str, float] = {}
    for i in range(0, len(tickers), CHUNK):
        chunk = tickers[i:i + CHUNK]
        try:
            df = yf.download(chunk, period="5d", progress=False,
                             auto_adjust=True, threads=True)
        except Exception:
            continue
        # Multi-ticker → columns are a MultiIndex ('Close', ticker)
        try:
            close = df["Close"]
        except Exception:
            continue
        if hasattr(close, "columns"):
            for t in close.columns:
                series = close[t].dropna()
                if len(series):
                    out[t] = float(series.iloc[-1])
        else:  # single ticker fell through
            series = close.dropna()
            if len(series):
                out[chunk[0]] = float(series.iloc[-1])
        print(f"  fetched {min(i + CHUNK, len(tickers))}/{len(tickers)} …", end="\r")
    print()
    return out


def _nifty_return(entry_date: str) -> float | None:
    try:
        df = yf.download(NIFTY, start=entry_date, period=None,
                         progress=False, auto_adjust=True)
        close = df["Close"].dropna()
        if hasattr(close, "columns"):
            close = close.iloc[:, 0]
        if len(close) >= 2:
            return float(close.iloc[-1] / close.iloc[0] - 1) * 100
    except Exception:
        pass
    return None


def main():
    pin = sys.argv[1] if len(sys.argv) > 1 else None
    entry_date, scan = _load_entry_scan(pin)
    days = (datetime.now() - datetime.fromisoformat(entry_date)).days
    print(f"\nEntry scan: {entry_date}  ({len(scan)} stocks)   forward window ≈ {days} days\n")

    print("Fetching current prices …")
    now = _current_prices(list(scan.keys()))
    nifty = _nifty_return(entry_date)

    # Compute returns per bucket
    buckets: dict[str, list[float]] = defaultdict(list)
    for tk, rec in scan.items():
        cur = now.get(tk)
        if not cur or not rec.get("price"):
            continue
        ret = (cur / rec["price"] - 1) * 100
        buckets[rec["signal"]].append(ret)

    nstr = f"{nifty:+.1f}%" if nifty is not None else "n/a"
    print(f"Nifty 50 over the window: {nstr}\n")
    print(f"{'Signal':<13}{'n':>6}{'mean':>9}{'median':>9}{'%>0':>7}"
          + (f"{'mean exc':>10}{'%>Nifty':>9}" if nifty is not None else ""))
    print("─" * (44 + (19 if nifty is not None else 0)))

    summary = {}
    for sig in BUCKET_ORDER:
        rets = buckets.get(sig, [])
        if not rets:
            continue
        rets.sort()
        n = len(rets)
        mean = sum(rets) / n
        median = rets[n // 2]
        pos = sum(1 for x in rets if x > 0) / n * 100
        line = f"{sig:<13}{n:>6}{mean:>8.1f}%{median:>8.1f}%{pos:>6.0f}%"
        if nifty is not None:
            exc = mean - nifty
            beat = sum(1 for x in rets if x > nifty) / n * 100
            line += f"{exc:>9.1f}%{beat:>8.0f}%"
        print(line)
        summary[sig] = mean

    # Verdict
    print()
    sb, b = summary.get("STRONG BUY"), summary.get("BUY")
    h = summary.get("HOLD")
    if sb is not None and b is not None:
        print(f"≥28 STRONG BUY vs ≥20 BUY: {sb:+.1f}% vs {b:+.1f}%  → "
              + ("STRONG BUY wins ✅" if sb > b else "NO edge — thresholds not justified ⚠️"))
    if b is not None and h is not None:
        print(f"≥20 BUY vs ≥12 HOLD:       {b:+.1f}% vs {h:+.1f}%  → "
              + ("BUY wins ✅" if b > h else "NO edge ⚠️"))
    ordered = [summary[s] for s in BUCKET_ORDER if s in summary]
    mono = all(ordered[i] >= ordered[i + 1] for i in range(len(ordered) - 1))
    print(f"Monotonic (higher signal → higher return)? "
          + ("YES ✅" if mono else "NO — ranking not clean ⚠️"))
    print("\n[!] One forward window only — re-run as scans accumulate to test "
          "across market regimes.\n")


if __name__ == "__main__":
    main()
