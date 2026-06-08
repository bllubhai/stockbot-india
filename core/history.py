"""
StockBot India — Scan History Layer
====================================
Persistent record of every scan's results, enabling cross-run context.

Architectural rule: history ENRICHES results, it never INFLUENCES scoring.
Today's score is a deterministic function of today's data only. History is
attached AFTER scoring as an interpretation layer (trend, consecutive
signal count, backtest accuracy, etc).

Storage: data/scan_history.jsonl  (JSON Lines, append-only)
Schema:
    {
      "schema_version": 2,
      "scan_date": "2026-05-01T15:30:00",
      "ticker":  "RELIANCE.NS",
      "signal":  "BUY",
      "score":   24.3,
      "confidence": 85,
      "price":   2845.50,
      "factor_scores": {"Fund": 35, "Comp": 28, "Macro": 15,
                        "Sent": 45, "FinH": 30, "Val": 28, "Fut": 25}
    }

Bump SCHEMA_VERSION when factor field counts change. v2 adds FCF
(Fundamentals 3→4 fields) and EV/EBITDA (Valuation 3→4 fields); total
tracked fields 19→21 (banks/NBFCs stay at 19 — both N/A). Backtests can
choose same-schema-only or accept cross-schema noise.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta
from typing import Iterable

SCHEMA_VERSION = 2

# Map full factor names (from analyzer.py) to short keys (saved in history)
_FACTOR_KEY_MAP = {
    "Fundamentals":     "Fund",
    "Competitive":      "Comp",
    "Macro":            "Macro",
    "Sentiment/Tech":   "Sent",
    "Financial Health": "FinH",
    "Valuation":        "Val",
    "Future Potential": "Fut",
}


class HistoryStore:
    """In-memory cache of scan_history.jsonl, indexed by ticker."""

    def __init__(self, history_path: str):
        self.history_path = history_path
        # ticker -> list of past records, oldest first
        self._index: dict[str, list[dict]] = {}
        self._load()

    # ── Load ──────────────────────────────────────────────────────────────
    def _load(self) -> None:
        if not os.path.exists(self.history_path):
            return
        try:
            with open(self.history_path, "r") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                    except json.JSONDecodeError:
                        continue  # skip corrupt lines silently
                    t = rec.get("ticker")
                    if not t:
                        continue
                    self._index.setdefault(t, []).append(rec)
        except OSError:
            # File unreadable — treat as empty history, don't crash the scan
            self._index = {}

        # Records inside each list assumed chronological (we always append).
        # Sort defensively in case file was hand-edited.
        for recs in self._index.values():
            recs.sort(key=lambda r: r.get("scan_date", ""))

    # ── Enrich ────────────────────────────────────────────────────────────
    def enrich(self, result: dict) -> dict:
        """Attach a `history` block to a single scan result.

        Mutates and returns `result`. Safe to call when the ticker has no
        history — fields default to neutral values. Never raises on a
        ticker-level failure; an enrichment problem must not break a scan.
        """
        if "error" in result:
            return result

        ticker = result.get("ticker")
        past = self._index.get(ticker, [])

        if not past:
            result["history"] = {
                "trend":              "→",
                "score_delta":        None,
                "confidence_delta":   None,
                "price_change_pct":   None,
                "consecutive_signal": 1,        # this scan is the first occurrence
                "first_seen":         None,
                "scans_recorded":     0,
            }
            return result

        last = past[-1]
        signal = result.get("signal")
        score  = float(result.get("score", 0) or 0)
        conf   = int(result.get("confidence", 0) or 0)
        price  = float(result.get("current_price", 0) or 0)

        score_delta = score - float(last.get("score", 0) or 0)
        conf_delta  = conf  - int(last.get("confidence", 0) or 0)
        last_price  = float(last.get("price", 0) or 0)
        price_pct   = ((price - last_price) / last_price * 100) if last_price else None

        # Trend over last 3 scans (including today's): require a clean monotone
        recent_scores = [float(r.get("score", 0) or 0) for r in past[-2:]] + [score]
        if len(recent_scores) >= 3 and all(b > a for a, b in zip(recent_scores, recent_scores[1:])):
            trend = "↑"
        elif len(recent_scores) >= 3 and all(b < a for a, b in zip(recent_scores, recent_scores[1:])):
            trend = "↓"
        elif score_delta > 1:
            trend = "↑"
        elif score_delta < -1:
            trend = "↓"
        else:
            trend = "→"

        # Consecutive same-signal count, walking backwards through past + today
        consecutive = 1
        for prev in reversed(past):
            if prev.get("signal") == signal:
                consecutive += 1
            else:
                break

        # First-seen-as-BUY date (only meaningful for BUYs)
        first_seen = None
        if signal in ("BUY", "STRONG BUY"):
            for prev in past:
                if prev.get("signal") in ("BUY", "STRONG BUY"):
                    first_seen = prev.get("scan_date", "")[:10]  # YYYY-MM-DD
                    break

        result["history"] = {
            "trend":              trend,
            "score_delta":        round(score_delta, 1),
            "confidence_delta":   conf_delta,
            "price_change_pct":   round(price_pct, 2) if price_pct is not None else None,
            "consecutive_signal": consecutive,
            "first_seen":         first_seen,
            "scans_recorded":     len(past),
        }
        return result

    # ── Append ────────────────────────────────────────────────────────────
    def append_all(self, results: Iterable[dict], scan_date: datetime | None = None) -> int:
        """Append today's scan results to the history file.

        Skips records with an `error` key. Returns the number of records written.
        Updates the in-memory index too, so a long-lived store stays consistent.
        """
        scan_date = scan_date or datetime.now()
        scan_iso  = scan_date.isoformat(timespec="seconds")

        rows: list[dict] = []
        for r in results:
            if "error" in r or not r.get("ticker"):
                continue

            factor_scores = {}
            for full_name, fdata in (r.get("factors") or {}).items():
                short = _FACTOR_KEY_MAP.get(full_name, full_name)
                factor_scores[short] = round(float(fdata.get("score", 0) or 0), 1)

            rows.append({
                "schema_version": SCHEMA_VERSION,
                "scan_date":      scan_iso,
                "ticker":         r["ticker"],
                "signal":         r.get("signal"),
                "score":          round(float(r.get("score", 0) or 0), 1),
                "confidence":     int(r.get("confidence", 0) or 0),
                "price":          round(float(r.get("current_price", 0) or 0), 2),
                "factor_scores":  factor_scores,
            })

        if not rows:
            return 0

        os.makedirs(os.path.dirname(self.history_path), exist_ok=True)
        with open(self.history_path, "a") as f:
            for row in rows:
                f.write(json.dumps(row) + "\n")

        for row in rows:
            self._index.setdefault(row["ticker"], []).append(row)

        return len(rows)

    # ── Backtest ──────────────────────────────────────────────────────────
    def backtest(self, results: Iterable[dict], days_back: int = 30) -> dict:
        """Compare BUYs issued ~N days ago against today's prices.

        `results` is today's scan output (we use it to look up current prices).
        Returns a stats dict; empty dict if there's no history reaching back
        that far.
        """
        cutoff_target = datetime.now() - timedelta(days=days_back)
        # Allow ±3 days tolerance — scans aren't guaranteed daily
        window_start  = cutoff_target - timedelta(days=3)
        window_end    = cutoff_target + timedelta(days=3)

        current_prices: dict[str, float] = {}
        for r in results:
            if "error" in r:
                continue
            t = r.get("ticker")
            p = r.get("current_price")
            if t and p:
                current_prices[t] = float(p)

        evaluated = 0
        winners   = 0
        total_return = 0.0
        examples: list[dict] = []

        for ticker, past in self._index.items():
            if ticker not in current_prices:
                continue
            old_buy = None
            for rec in past:
                try:
                    rec_dt = datetime.fromisoformat(rec.get("scan_date", ""))
                except ValueError:
                    continue
                if window_start <= rec_dt <= window_end and rec.get("signal") in ("BUY", "STRONG BUY"):
                    old_buy = rec
                    break
            if not old_buy:
                continue

            old_price = float(old_buy.get("price", 0) or 0)
            if old_price <= 0:
                continue
            new_price = current_prices[ticker]
            ret_pct   = (new_price - old_price) / old_price * 100

            evaluated += 1
            total_return += ret_pct
            if ret_pct > 0:
                winners += 1
            examples.append({
                "ticker":    ticker,
                "old_price": old_price,
                "new_price": new_price,
                "return":    round(ret_pct, 2),
            })

        if evaluated == 0:
            return {}

        return {
            "days_back":     days_back,
            "evaluated":     evaluated,
            "winners":       winners,
            "win_rate":      round(winners / evaluated * 100, 1),
            "avg_return":    round(total_return / evaluated, 2),
            "best":          max(examples, key=lambda e: e["return"]),
            "worst":         min(examples, key=lambda e: e["return"]),
        }
