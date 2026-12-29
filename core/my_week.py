"""
The top of My stocks: what to do now, in one sentence, and what is coming up.

Most weeks the honest answer is "nothing to do". Saying so clearly matters as much as a
warning, because people who look for something to do trade too often.
"""

from __future__ import annotations

import re

from core.factors import grouped, percent

DAYS_AHEAD = 14
MOST_TO_LOOK_AT = 3


def build(positions: list[dict], answers: dict[str, dict], scan: dict | None, universe, calendar, since: str) -> dict:
    """``answers`` holds what ``sell_rules`` said for each symbol, ``since`` is the day from which a
    company counts as new on NSE.

    ``todo``         one sentence: what to do now
    ``needs_look``   at most 3 stocks that say SELL or WATCH, the most urgent first
    ``dates``        results, dividends and splits of owned stocks in the next 14 days
    ``money``        how the owner's stocks are doing together, in one or two sentences
    ``market``       what the whole market did on the last day, None when it is not known
    ``new_listings`` companies that joined NSE since ``since``
    """
    names = {p["symbol"]: p.get("name") or p["symbol"] for p in positions}
    look = [{"symbol": p["symbol"], "name": names[p["symbol"]], "answer": says["answer"], "headline": says["headline"],
             "urgent": bool(says.get("urgent"))}
            for p in sorted(positions, key=lambda p: -(p.get("value") or 0))
            if (says := answers.get(p["symbol"]) or {}).get("answer") in ("SELL", "WATCH")]
    look.sort(key=lambda stock: (stock["answer"] != "SELL", not stock["urgent"]))
    return {
        "todo": _todo(look, len(positions), scan), "needs_look": look[:MOST_TO_LOOK_AT],
        "dates": [{**event, "name": names.get(event["symbol"], event["symbol"])}
                  for event in (calendar.upcoming(list(names), days=DAYS_AHEAD) if names else [])],
        "money": _money(positions), "market": ((scan or {}).get("market") or {}).get("text"),
        "new_listings": [{key: stock.get(key) for key in ("symbol", "name", "listed_on")} for stock in universe.added_since(since)],
    }


def _todo(look: list[dict], owned: int, scan: dict | None) -> str:
    from core import holdings
    sell = [stock for stock in look if stock["answer"] == "SELL"]
    if len(sell) == 1:
        return f"{'Look at this today' if sell[0]['urgent'] else 'One stock needs a decision'}: {_short(sell[0]['name'])}."
    if sell:
        return f"{len(sell)} stocks need a decision. Start with {_short(sell[0]['name'])}."
    if holdings.notice():
        return "Please check your list of stocks. Its file was damaged."
    if not owned:
        return "You haven't added any stocks yet."
    if not scan:
        return "Update StockBot to get an answer for your stocks."
    if len(look) == 1:
        return f"Nothing to sell. Keep an eye on {_short(look[0]['name'])}."
    if look:
        return f"Nothing to sell. Keep an eye on {len(look)} of your {owned} stocks."
    return "Nothing to do. You can keep your stock." if owned == 1 else f"Nothing to do. You can keep all {owned} stocks."


def _money(positions: list[dict]) -> str | None:
    from core import holdings
    if not positions:
        return None
    total = holdings.totals(positions)
    if total["value"] is None:
        unknown = [_short(p.get("name") or p["symbol"]) for p in positions if p.get("value") is None]
        which = " and ".join(unknown) if len(unknown) < 3 else f"{len(unknown)} stocks"
        return f"The price of {which} is not known, so there is no total."
    gain = total["gain"]
    moved = "about what you paid" if abs(gain) < 0.5 else \
        f"₹{grouped(abs(gain))} ({percent(total['gain_pct'])}) {'more' if gain > 0 else 'less'} than you paid"
    text = f"Your stocks are worth ₹{grouped(total['value'])}, {moved}."
    if total["vs_index"] is not None and abs(total["vs_index"]) >= 0.5:
        text += f" The same money in an index fund would be ₹{grouped(total['index_value'])}."
    if 0 < len(positions) < 3:
        text += " All of it is in one company." if len(positions) == 1 else " All of it is in two companies."
    return text


def _short(name: str) -> str:
    """'Tata Steel Limited' -> 'Tata Steel'"""
    return re.sub(r"[ ,]+(limited|ltd\.?)$", "", name, flags=re.I)
