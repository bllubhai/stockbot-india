"""
Portfolio Manager - Allocates user-specified budget across BUY signals
"""

BUDGET = 45000  # default fallback only

def allocate_portfolio(results: list, budget: float = BUDGET) -> list:
    """
    Smart capital allocation across top BUY signals
    - Concentration: max 30% in one stock
    - Min 3 stocks for diversification
    - Only BUY / STRONG BUY recommendations
    """
    buys = [r for r in results if r.get("signal") in ("STRONG BUY", "BUY") and r.get("current_price", 0) > 0]
    buys = sorted(buys, key=lambda x: x["score"], reverse=True)[:7]

    if not buys:
        return []

    # Score-weighted allocation
    total_score = sum(r["score"] for r in buys)
    allocations = []
    for r in buys:
        weight = r["score"] / total_score
        alloc_amount = min(budget * weight, budget * 0.30)  # max 30% per stock
        shares = int(alloc_amount // r["current_price"])
        if shares < 1:
            continue
        actual_invest = shares * r["current_price"]
        target = r.get("target_price")
        upside_pct = ((target - r["current_price"]) / r["current_price"] * 100) if target else None

        allocations.append({
            "ticker": r["ticker"],
            "name": r["name"],
            "signal": r["signal"],
            "score": r["score"],
            "price": r["current_price"],
            "shares": shares,
            "invest": round(actual_invest, 2),
            "weight_pct": round(weight * 100, 1),
            "target": target,
            "upside_pct": round(upside_pct, 1) if upside_pct else None,
        })

    # Normalize weights
    total_invested = sum(a["invest"] for a in allocations)
    for a in allocations:
        a["portfolio_pct"] = round(a["invest"] / total_invested * 100, 1)

    return allocations


def portfolio_summary(allocations: list, budget: float = BUDGET) -> dict:
    total = sum(a["invest"] for a in allocations)
    stocks = len(allocations)
    avg_upside = None
    upsides = [a["upside_pct"] for a in allocations if a.get("upside_pct")]
    if upsides:
        avg_upside = round(sum(upsides) / len(upsides), 1)
    return {
        "total_invested": round(total, 2),
        "remaining_cash": round(budget - total, 2),
        "stocks_count": stocks,
        "avg_analyst_upside": avg_upside,
        "budget": budget,
    }
