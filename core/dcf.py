"""
A rough estimate of what a share is worth, from the cash the business makes.

A business is worth the cash it will hand over in future years. A rupee next year is
worth less than a rupee today, so each year counts for a bit less ("discounted cash
flow"). The answer swings a lot with small changes in the guesses below, so it is only
ever shown beside a verdict, never used in one, and it is not given at all when the
figures cannot carry it.
"""

from __future__ import annotations

# Careful starting guesses, not measured facts.
_YEARS = 5                                 # years of growth looked at
_GROWTH = (0.0, 0.12)                      # yearly growth believed for those years
_LATER_GROWTH = 0.04                       # and for ever after, below the growth of the economy
_BELIEVABLE = (0.5, 2.5)                   # answers outside this many times the price say nothing
_ONE_OFF = 2.0                             # cash of more than twice the profit will not come every year

# What an owner should earn a year to make the risk worth it: more in a smaller company.
# Yahoo's own risk figure (beta) is close to 0 for most Indian stocks, so it is not used.
_WANTED = ((20_000, 0.12), (5_000, 0.13), (500, 0.14), (0, 0.15))     # size in ₹ crore


def fair_value(fields: dict) -> dict | None:
    """``{"fair_value": rupees a share, "growth", "discount_rate"}``, or None whenever the
    estimate can't be trusted: a bank or insurer, no spare cash, a figure missing, a year
    that was not normal, or an answer too far from the price to be believed."""
    needed = [fields.get(k) for k in ("free_cash_flow", "total_debt", "total_cash", "shares", "price", "eps")]
    if fields.get("sector") == "Financial Services" or any(v is None for v in needed):
        return None
    cash_a_year, debt, cash, shares, price, eps = needed
    if min(cash_a_year, shares, price, eps) <= 0 or cash_a_year > _ONE_OFF * eps * shares:
        return None
    # The slower of the two: profit can't outgrow sales for ever, nor the other way round.
    grew = [g for g in (fields.get("revenue_growth"), fields.get("earnings_growth")) if g is not None]
    if not grew:
        return None
    growth = max(_GROWTH[0], min(_GROWTH[1], *grew))
    wanted = next(rate for size, rate in _WANTED if shares * price / 1e7 >= size)

    each_year = [cash_a_year * ((1 + growth) / (1 + wanted)) ** n for n in range(1, _YEARS + 1)]
    after = each_year[-1] * (1 + _LATER_GROWTH) / (wanted - _LATER_GROWTH)
    worth = (sum(each_year) + after - debt + cash) / shares
    if not _BELIEVABLE[0] * price <= worth <= _BELIEVABLE[1] * price:
        return None
    return {"fair_value": round(worth, 2), "growth": round(growth, 3), "discount_rate": wanted}
