"""
Own-derived target prices via a 2-stage discounted-cash-flow model (Phase 2).
================================================================================

`score_future` leans on yfinance's `targetMeanPrice` (the analyst consensus).
That field is missing for most small/mid-caps with no analyst coverage — exactly
the stocks where an independent estimate is most useful. This module derives a
fair value per share from fundamentals we already have, so those stocks get a
forward-looking input instead of a blank.

**Model — 2-stage FCF DCF:**
  Stage 1 : grow current free cash flow for 5 years at `g1`
            (= earnings/revenue growth, clamped to a sane 3–15%).
  Stage 2 : Gordon terminal value at `g_term` = 4%.
  Discount: r = 7% risk-free + beta × 5% equity premium, clamped 10–16%
            (Indian-market assumptions).
  Equity  : enterprise value − total debt + total cash.
  Fair    : equity value ÷ shares outstanding.

**Where it's wired in (`analyzer.get_stock_data`):** mirrors the Screener
fallback — DCF only fills `targetMeanPrice` when yfinance returned None for it,
and never overwrites a real analyst number. The raw estimate is also attached to
the result as a `dcf` block so the UI can label it honestly as a *model* value,
not an analyst consensus.

**Deliberately returns None (DCF doesn't apply / can't be trusted):**
  - Negative or missing free cash flow (most banks/NBFCs, loss-makers).
  - Missing shares outstanding.
  - Implied equity value ≤ 0.

Pure function, no network, no shared state — safe under the parallel scan.
"""

from __future__ import annotations

# Indian-market assumptions. Tunable in one place.
_RISK_FREE       = 0.07    # ~10y G-Sec
_EQUITY_PREMIUM  = 0.05
_R_MIN, _R_MAX   = 0.10, 0.16
_G1_MIN, _G1_MAX = 0.03, 0.15
_G_TERMINAL      = 0.04
_STAGE1_YEARS    = 5
_DEFAULT_GROWTH  = 0.08
_DEFAULT_BETA    = 1.0


def _num(info: dict, key: str):
    v = info.get(key)
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f else None  # drop NaN


def dcf_fair_value(info: dict) -> dict | None:
    """Return {fair_value, discount_rate, growth, beta} or None if not applicable."""
    fcf    = _num(info, "freeCashflow")
    shares = _num(info, "sharesOutstanding")
    if fcf is None or shares is None or fcf <= 0 or shares <= 0:
        return None

    growth = _num(info, "earningsGrowth")
    if growth is None:
        growth = _num(info, "revenueGrowth")
    if growth is None:
        growth = _DEFAULT_GROWTH
    g1 = max(_G1_MIN, min(growth, _G1_MAX))

    beta = _num(info, "beta") or _DEFAULT_BETA
    beta = max(0.5, min(beta, 2.0))
    r = max(_R_MIN, min(_RISK_FREE + beta * _EQUITY_PREMIUM, _R_MAX))

    cash = _num(info, "totalCash") or 0.0
    debt = _num(info, "totalDebt") or 0.0

    # Stage 1: PV of 5 years of growing FCF
    pv = 0.0
    f  = fcf
    for t in range(1, _STAGE1_YEARS + 1):
        f *= (1 + g1)
        pv += f / (1 + r) ** t

    # Stage 2: PV of Gordon terminal value (r > g_term guaranteed by clamps)
    terminal = f * (1 + _G_TERMINAL) / (r - _G_TERMINAL)
    pv += terminal / (1 + r) ** _STAGE1_YEARS

    equity_value = pv - debt + cash
    if equity_value <= 0:
        return None

    fair = equity_value / shares
    return {
        "fair_value":    round(fair, 2),
        "discount_rate": round(r, 3),
        "growth":        round(g1, 3),
        "beta":          round(beta, 2),
    }


if __name__ == "__main__":
    # Sanity check with a synthetic large-cap-ish profile.
    demo = {
        "freeCashflow":       8.0e10,    # ₹8,000 cr FCF
        "sharesOutstanding":  6.0e9,
        "earningsGrowth":     0.12,
        "beta":               1.1,
        "totalCash":          3.0e11,
        "totalDebt":          1.5e11,
    }
    print(dcf_fair_value(demo))
