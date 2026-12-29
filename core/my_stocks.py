"""
The owner's stocks in one answer: what they are worth now, and whether to keep them.

This is where four things meet: what was bought (``holdings``), today's prices
(``prices``), the newest and an older check of each company (``scan`` and
``track``), and the SELL rule (``sell_rules``). It decides nothing itself.
"""

from __future__ import annotations

import os
from datetime import date, timedelta

from core import paths, rules


def overview(live: bool = True) -> dict:
    """Everything the "My stocks" page shows. With ``live=False`` nothing is
    downloaded and NSE's last closing prices are used."""
    from core import holdings, my_week, nse_calendar, scan, universe

    records = scan.stocks()
    quotes = _quotes(sorted({lot["symbol"] for lot in holdings.lots()}), live)
    positions = holdings.positions(quotes, records)
    for position in positions:
        record = records.get(position["symbol"]) or {}
        position |= {"answer": _decide(position, records), "size": record.get("size"), "industry": record.get("industry")}
    since = (paths.today_ist() - timedelta(days=my_week.DAYS_AHEAD)).isoformat()
    answers = {p["symbol"]: p["answer"] for p in positions}
    return {
        "positions": positions, "totals": holdings.totals(positions) if positions else None,
        "week": my_week.build(positions, answers, scan.latest(), universe, nse_calendar, since) if positions else None,
        "saved": holdings.saved(), "sales": holdings.sales(), "notice": holdings.notice(), **_when(quotes),
    }


def answer(symbol: str) -> dict | None:
    """The KEEP, WATCH or SELL answer for one owned stock. None if it is not owned."""
    from core import universe
    symbol = universe.resolve(paths.bare(symbol))
    return next((p["answer"] for p in overview(live=False)["positions"] if p["symbol"] == symbol), None)


def _quotes(symbols: list[str], live: bool) -> dict[str, dict]:
    from core import prices
    if not symbols:
        return {}
    if live:
        return prices.live(symbols)
    newest = prices.latest()
    return {s: {"price": float(newest.at[s, "close"]), "change_pct": _number(newest.at[s, "change_pct"]),
                "at": str(newest.at[s, "date"])[:10], "source": "last close", "stale": False}
            for s in symbols if s in newest.index}


def _number(value):
    return None if value is None or value != value else float(value)


def _when(quotes: dict) -> dict:
    """One honest label for all prices together: live only if every one is."""
    if not quotes:
        return {"live_at": None, "live_source": None}
    closed = [q for q in quotes.values() if q["source"] != "live"]
    # A stock that stopped trading has an old price. Its own line says so, not this one.
    return {"live_at": max(str(q["at"]) for q in closed or quotes.values()), "live_source": "last close" if closed else "live"}


def _decide(position: dict, records: dict) -> dict:
    from core import sell_rules, surveillance
    symbol = position["symbol"]
    now = records.get(symbol)
    flags = surveillance.flags(symbol) if surveillance.checked_at() else None
    return sell_rules.decide(position, now, _earlier(now).get(symbol) if now else None, {"flags": flags})


# ── the older check ──────────────────────────────────────────────────────────
_cache: dict = {"mark": None, "records": {}}


def _earlier(now: dict) -> dict[str, dict]:
    """The newest saved check that is at least a week older than ``now``.

    One weak check can be a bad quarter or a data problem. The SELL rule wants to
    see it twice, so it needs both.
    """
    from core import track
    if not now.get("price_date"):               # its first day on NSE: nothing older to compare with
        return {}
    limit = (date.fromisoformat(now["price_date"]) - timedelta(days=rules.section("sell")["scan_gap_days"])).isoformat()
    try:
        info = os.stat(paths.track("calls.jsonl"))
    except OSError:
        return {}
    mark = (info.st_mtime_ns, info.st_size, limit)
    if _cache["mark"] != mark:
        made = track.calls()
        made = made[made["price_date"] <= limit]
        if len(made):
            made = made[made["price_date"] == made["price_date"].max()].drop_duplicates("symbol", keep="last")
        _cache.update(mark=mark, records={
            row.symbol: {"symbol": row.symbol, "price_date": row.price_date, "rank": _number(row.rank),
                         "verdict": row.verdict, "code": row.code, "careful": bool(row.careful),
                         "pillars": {part: {"rank": _number(getattr(row, f"{part}_rank"))}
                                     for part in ("company", "price", "trend")}}
            for row in made.itertuples()})
    return _cache["records"]
