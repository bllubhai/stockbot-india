#!/usr/bin/env python3
"""
Walk-forward factor-weight refit harness (closes the loop on the backtest).
================================================================================

`validate_thresholds.py` showed the hand-picked signal didn't predict returns in
one window. This goes a level deeper: it asks *which individual factors carry
forward edge*, and whether any reweighting of them beats the current weights.

For every usable (entry-scan → forward-return) window in `scan_history.jsonl`:
  - entry = each ticker's 7 factor scores (stored in history) at scan time
  - forward return = market-relative return (vs Nifty 50) to the next scan that
    is ≥ MIN_DAYS later, or to *today* for the most recent old-enough scan
Then, pooled across windows:
  - **Information Coefficient (IC)** per factor = Spearman rank correlation
    between that factor's score and forward return. IC is the standard quant
    measure of "does this signal rank winners above losers?" |IC| > ~0.03 is a
    weak-but-real edge; ~0 is noise.
  - IC of the **composite** under the CURRENT weights vs a **REFIT** (weights ∝
    each factor's positive IC), plus a long-short spread (top-quintile minus
    bottom-quintile forward return) for each.

The point isn't a one-shot answer — with one window the numbers are noisy. It's
the machinery: schedule the weekly scan, and every week adds a window. Re-run
this monthly; when the ICs stabilise and a refit consistently beats the current
weights AND beats zero, you have weights worth shipping. Until then, the honest
output will say "no exploitable edge yet."

Run:  python refit_weights.py
      python refit_weights.py --min-days 21
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from datetime import datetime

import numpy as np

from validate_thresholds import _current_prices, _nifty_return

HISTORY_FILE = "data/scan_history.jsonl"
FACTORS = ["Fund", "Comp", "Macro", "Sent", "FinH", "Val", "Fut"]
# Current production weights (core/analyzer.py).
W_CURRENT = {"Fund": 0.20, "Val": 0.20, "Sent": 0.15, "FinH": 0.15,
             "Fut": 0.15, "Comp": 0.10, "Macro": 0.05}


def _rankdata(a: np.ndarray) -> np.ndarray:
    """Average ranks (ties shared), like scipy.stats.rankdata, no scipy dep."""
    order = a.argsort()
    ranks = np.empty(len(a), dtype=float)
    ranks[order] = np.arange(len(a))
    # resolve ties to average rank
    _, inv, counts = np.unique(a, return_inverse=True, return_counts=True)
    csum = np.cumsum(counts)
    start = csum - counts
    avg = (start + csum - 1) / 2.0
    return avg[inv]


def _spearman(x: np.ndarray, y: np.ndarray) -> float:
    if len(x) < 10:
        return float("nan")
    rx, ry = _rankdata(x), _rankdata(y)
    rx -= rx.mean(); ry -= ry.mean()
    denom = np.sqrt((rx * rx).sum() * (ry * ry).sum())
    return float((rx * ry).sum() / denom) if denom else float("nan")


def _composite(rows: list[dict], weights: dict) -> np.ndarray:
    return np.array([sum(weights[f] * r["factor_scores"].get(f, 0) for f in FACTORS)
                     for r in rows], dtype=float)


def _quintile_spread(scores: np.ndarray, rets: np.ndarray) -> float:
    """Mean forward return of top quintile minus bottom quintile by score."""
    n = len(scores)
    if n < 25:
        return float("nan")
    order = scores.argsort()
    k = n // 5
    bottom = rets[order[:k]].mean()
    top = rets[order[-k:]].mean()
    return float(top - bottom)


def _load_windows(min_days: int):
    """Yield (entry_date, rows, forward_return_by_ticker) per usable window."""
    raw = [json.loads(l) for l in open(HISTORY_FILE) if l.strip()]
    by_date: dict[str, dict] = defaultdict(dict)
    for r in raw:
        d = (r.get("scan_date") or "")[:10]
        if r.get("price") and r.get("factor_scores"):
            by_date[d][r["ticker"]] = r
    dates = sorted(by_date)
    today = datetime.now()

    windows = []
    for i, d in enumerate(dates):
        entry = by_date[d]
        if len(entry) < 50:
            continue
        # Prefer a later scan ≥ min_days out; else fall back to live prices today.
        fwd_prices, window_label, nifty_ret = None, None, None
        for later in dates[i + 1:]:
            gap = (datetime.fromisoformat(later) - datetime.fromisoformat(d)).days
            if gap >= min_days:
                fwd_prices = {t: by_date[later][t]["price"] for t in by_date[later]}
                window_label = f"{d}→{later} ({gap}d, scan-to-scan)"
                nifty_ret = _nifty_return(d)  # approx; uses entry→now if API lacks range
                break
        if fwd_prices is None and (today - datetime.fromisoformat(d)).days >= min_days:
            print(f"  [{d}] no later scan — fetching current prices for forward window …")
            fwd_prices = _current_prices(list(entry.keys()))
            window_label = f"{d}→today ({(today - datetime.fromisoformat(d)).days}d, live)"
            nifty_ret = _nifty_return(d)
        if not fwd_prices:
            continue
        windows.append((window_label, entry, fwd_prices, nifty_ret or 0.0))
    return windows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--min-days", type=int, default=14,
                    help="Minimum forward-window length in days (default 14)")
    args = ap.parse_args()

    windows = _load_windows(args.min_days)
    if not windows:
        raise SystemExit("No usable (entry → forward) windows yet. Let the weekly "
                         "scan accumulate a few more scans, then re-run.")

    # Pool all (factor scores, market-relative forward return) observations.
    pooled_rows: list[dict] = []
    pooled_ret:  list[float] = []
    print(f"\nUsable windows ({len(windows)}):")
    for label, entry, fwd, nifty in windows:
        n = 0
        for t, rec in entry.items():
            fp = fwd.get(t)
            if not fp:
                continue
            ret = (fp / rec["price"] - 1) * 100 - nifty   # market-relative
            pooled_rows.append(rec)
            pooled_ret.append(ret)
            n += 1
        print(f"  • {label}: {n} stocks  (Nifty {nifty:+.1f}%)")

    rets = np.array(pooled_ret, dtype=float)
    print(f"\nPooled observations: {len(rets)}\n")

    # ── Per-factor IC ─────────────────────────────────────────────────────────
    print("Per-factor Information Coefficient (Spearman rank corr w/ forward excess):")
    ic = {}
    for f in FACTORS:
        vals = np.array([r["factor_scores"].get(f, 0) for r in pooled_rows], dtype=float)
        ic[f] = _spearman(vals, rets)
        flag = "edge" if abs(ic[f]) >= 0.03 else "noise"
        print(f"  {f:5} IC = {ic[f]:+.3f}   [{flag}]")

    # ── Composite: current vs refit weights ───────────────────────────────────
    refit_raw = {f: max(0.0, ic[f]) for f in FACTORS}
    s = sum(refit_raw.values())
    refit = {f: (refit_raw[f] / s if s else W_CURRENT[f]) for f in FACTORS}

    comp_cur   = _composite(pooled_rows, W_CURRENT)
    comp_refit = _composite(pooled_rows, refit)
    ic_cur     = _spearman(comp_cur, rets)
    ic_refit   = _spearman(comp_refit, rets)
    ls_cur     = _quintile_spread(comp_cur, rets)
    ls_refit   = _quintile_spread(comp_refit, rets)

    print("\nComposite score vs forward excess return:")
    print(f"  CURRENT weights : IC {ic_cur:+.3f}   top-minus-bottom-quintile {ls_cur:+.1f}pp")
    print(f"  REFIT   weights : IC {ic_refit:+.3f}   top-minus-bottom-quintile {ls_refit:+.1f}pp")
    print("\n  Refit weights (∝ positive IC):")
    for f in sorted(refit, key=refit.get, reverse=True):
        print(f"    {f:5} {refit[f]*100:4.0f}%   (current {W_CURRENT[f]*100:.0f}%)")

    # ── Verdict ───────────────────────────────────────────────────────────────
    print()
    if len(windows) < 3:
        print("⚠️  Only %d forward window(s). Treat all numbers as provisional — "
              "ICs from one or two windows are mostly noise. Keep the weekly scan "
              "running and re-run monthly." % len(windows))
    if not np.isfinite(ic_refit) or abs(ic_refit) < 0.03:
        print("⚠️  No exploitable edge yet: even the best-fit composite IC is ≈ 0. "
              "The free factor data has not shown forward predictive power in the "
              "available window(s). Do NOT ship new weights on this.")
    elif ic_refit > ic_cur + 0.02 and ls_refit > 0:
        print("✅ A reweighting shows materially better ranking than current weights. "
              "Promising — but confirm it holds across ≥3 windows before shipping it "
              "into core/analyzer.py.")
    else:
        print("➖ Refit is not clearly better than current weights. Hold; gather more "
              "windows.")
    print()


if __name__ == "__main__":
    main()
