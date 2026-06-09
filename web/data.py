"""
Data layer for the StockBot web UI.

Reads the same files the terminal tool writes — nothing is recomputed here, the
web app is a pure *view* over `data/last_scan.json` and `data/scan_history.jsonl`.
"""

from __future__ import annotations

import json
import os
from datetime import datetime

import pandas as pd

# stockbot/ project root (this file lives in stockbot/web/)
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LAST_SCAN = os.path.join(ROOT, "data", "last_scan.json")
HISTORY = os.path.join(ROOT, "data", "scan_history.jsonl")

SIGNAL_ORDER = ["STRONG BUY", "BUY", "HOLD", "SELL", "STRONG SELL"]

# Shared palette so charts, chips and tables all agree on colour.
SIGNAL_COLORS = {
    "STRONG BUY": "#16c784",
    "BUY": "#5ad19a",
    "HOLD": "#f3b94d",
    "SELL": "#f6735f",
    "STRONG SELL": "#ea3943",
}


def _unclassified(sector: str | None) -> str:
    s = (sector or "").strip()
    return s if s else "Unclassified"


def scan_mtime() -> datetime | None:
    """When the last scan file was written (the 'as of' timestamp)."""
    if not os.path.exists(LAST_SCAN):
        return None
    return datetime.fromtimestamp(os.path.getmtime(LAST_SCAN))


def load_records() -> list[dict]:
    """Raw list of per-stock result dicts from the most recent scan."""
    if not os.path.exists(LAST_SCAN):
        return []
    with open(LAST_SCAN) as f:
        data = json.load(f)
    return [r for r in data if "error" not in r]


def load_frame() -> pd.DataFrame:
    """Flat, chart-friendly DataFrame — one row per stock, scalar columns only.

    The nested blobs (factors / chart_analysis / news) stay out of the frame;
    the deep-dive view reaches into the raw record for those.
    """
    records = load_records()
    if not records:
        return pd.DataFrame()

    rows = []
    for r in records:
        target = r.get("target_price")
        price = r.get("current_price")
        upside = None
        if target and price:
            upside = (target - price) / price * 100.0
        rows.append(
            {
                "ticker": r.get("ticker", "").replace(".NS", ""),
                "name": r.get("name", r.get("ticker", "")),
                "signal": r.get("signal", "HOLD"),
                "score": r.get("score", 0.0),
                "confidence": r.get("confidence", 0),
                "price": price or 0.0,
                "change_1d": r.get("change_1d", 0.0),
                "target": target,
                "upside_pct": upside,
                "dcf_upside": r.get("dcf_upside"),
                "pe": r.get("pe"),
                "roe": r.get("roe"),
                "de_ratio": r.get("de_ratio"),
                "market_cap_cr": r.get("market_cap_cr"),
                "sector": _unclassified(r.get("sector")),
                "n_news": len(r.get("news", []) or []),
                "n_filings": len(r.get("announcements", []) or []),
                "chart_verdict": (r.get("chart_analysis") or {}).get("verdict", "neutral"),
            }
        )
    df = pd.DataFrame(rows)
    df["signal"] = pd.Categorical(df["signal"], categories=SIGNAL_ORDER, ordered=True)
    return df


def record_by_ticker() -> dict[str, dict]:
    """Lookup from bare ticker (no .NS) to the full raw record."""
    return {r.get("ticker", "").replace(".NS", ""): r for r in load_records()}


def load_history(ticker: str) -> pd.DataFrame:
    """Per-scan score/price history for one ticker, oldest first.

    `ticker` may be given with or without the `.NS` suffix.
    """
    if not os.path.exists(HISTORY):
        return pd.DataFrame()
    want = ticker.upper().replace(".NS", "")
    rows = []
    with open(HISTORY) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            if d.get("ticker", "").replace(".NS", "").upper() != want:
                continue
            rows.append(
                {
                    "date": d.get("scan_date", "")[:19],
                    "signal": d.get("signal"),
                    "score": d.get("score"),
                    "price": d.get("price"),
                    "confidence": d.get("confidence"),
                }
            )
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows)
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    return df.dropna(subset=["date"]).sort_values("date")


def load_scan_comparison(min_records: int = 50):
    """Compare the two most recent substantial scans.

    Returns (prev_date, curr_date, DataFrame) or None if there aren't two scans
    with at least `min_records` stocks each. The frame has one row per ticker that
    appears in the latest scan, with its signal/score then vs now and a status of
    Upgrade / Downgrade / Unchanged / New. Pure read of scan_history.jsonl — no
    scoring logic here, just a diff.
    """
    if not os.path.exists(HISTORY):
        return None

    from collections import defaultdict

    by_date: dict[str, dict[str, dict]] = defaultdict(dict)
    with open(HISTORY) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            day = d.get("scan_date", "")[:10]
            if not day:
                continue
            tk = d.get("ticker", "").replace(".NS", "")
            by_date[day][tk] = d  # later record on the same day wins

    big_days = sorted(day for day, recs in by_date.items() if len(recs) >= min_records)
    if len(big_days) < 2:
        return None

    prev_day, curr_day = big_days[-2], big_days[-1]
    prev, curr = by_date[prev_day], by_date[curr_day]
    # STRONG SELL=0 … STRONG BUY=4, so a rising rank == an upgrade
    rank = {s: i for i, s in enumerate(reversed(SIGNAL_ORDER))}

    rows = []
    for tk, c in curr.items():
        cs = c.get("signal")
        cscore = c.get("score")
        p = prev.get(tk)
        if p is None:
            rows.append({
                "ticker": tk, "prev_signal": None, "curr_signal": cs,
                "prev_score": None, "curr_score": cscore,
                "score_delta": None, "rank_delta": None, "status": "New",
            })
            continue
        ps, pscore = p.get("signal"), p.get("score")
        rdelta = rank.get(cs, 2) - rank.get(ps, 2)
        status = "Upgrade" if rdelta > 0 else "Downgrade" if rdelta < 0 else "Unchanged"
        rows.append({
            "ticker": tk, "prev_signal": ps, "curr_signal": cs,
            "prev_score": pscore, "curr_score": cscore,
            "score_delta": (cscore - pscore) if (cscore is not None and pscore is not None) else None,
            "rank_delta": rdelta, "status": status,
        })

    return prev_day, curr_day, pd.DataFrame(rows)


def fetch_ohlc(ticker: str, period: str = "6mo"):
    """Live OHLCV for the candlestick chart. Returns None if yfinance is unreachable."""
    sym = ticker if ticker.endswith(".NS") else f"{ticker}.NS"
    try:
        import yfinance as yf

        hist = yf.Ticker(sym).history(period=period)
        return hist if hist is not None and not hist.empty else None
    except Exception:
        return None
