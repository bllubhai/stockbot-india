"""
The old scans (April to September 2026), read only, and what today's BUY rule
would have said about them.

``data/scan_history.jsonl`` cannot be made again: it is what the first StockBot
wrote down about 2,000 companies on a dozen days. Nothing writes to it any more.
New calls are kept by ``core/track.py``.

The scores in it come from the old formula, where a missing number earned 0
points, so they are only good for comparing companies *within the same scan*.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from core import paths, rules

FACTORS = ["Fund", "Comp", "Macro", "Sent", "FinH", "Val", "Fut"]
COLUMNS = ["scan_date", "scanned_at", "scan_size", "symbol", "signal", "score",
           "confidence", "price", *FACTORS, "bad", "problem"]

# Scans that must not be used to judge anything, and why.
_BAD = {
    "2026-07-09": "most of its chart scores are wrong, probably because the newest price was missing",
}
_MOST_POINTS = {"Fund": 70, "FinH": 50}    # the best a company could score in the old formula
_LOOKED_UP_BY_HAND = 100                   # smaller "scans" are single companies someone typed in
_WHOLE_MARKET = 1000                       # fewer stocks than this cannot be ranked like the market
_LENDERS = ("lender", "insurer")
_MARKET_CLOSE = pd.Timedelta(hours=15, minutes=30)


def old_scans() -> pd.DataFrame:
    """Every saved row, oldest first. Empty, with the same columns, if there is no file.

    ``scanned_at`` is the Indian time the scan finished and ``scan_size`` how many
    stocks it covered. ``bad`` marks a scan that must not be used, ``problem`` says why.
    """
    rows = [r for r in paths.read_jsonl(paths.data("scan_history.jsonl"))
            if r.get("ticker") and r.get("scan_date")]
    if not rows:
        return pd.DataFrame(columns=COLUMNS)

    points = [r.get("factor_scores") or {} for r in rows]
    df = pd.DataFrame({
        "scan_date": [r["scan_date"][:10] for r in rows],
        "scanned_at": [r["scan_date"] for r in rows],
        "symbol": [paths.bare(r["ticker"]) for r in rows],
        "signal": [r.get("signal") for r in rows],
        **{key: pd.to_numeric(pd.Series([r.get(key) for r in rows]), errors="coerce")
           for key in ("score", "confidence", "price")},
        **{key: pd.to_numeric(pd.Series([p.get(key) for p in points]), errors="coerce")
           for key in FACTORS},
    })
    # The old scan wrote 0 when it had no price at all.
    df["price"] = df["price"].where(df["price"] > 0)
    df["scan_size"] = df.groupby("scanned_at")["symbol"].transform("nunique")
    df["problem"] = df["scan_date"].map(_BAD)
    df["bad"] = df["problem"].notna()
    return df[COLUMNS].sort_values("scanned_at", kind="stable", ignore_index=True)


# ── today's rule on the old scans ────────────────────────────────────────────
def verdicts(closes: pd.DataFrame) -> dict:
    """What today's rule would have said after each old scan, as far as the saved
    scores allow. ``closes`` are split-adjusted closing prices of every stock.

    Each scan is judged only on its own scores and on prices known when it finished.
    Returns ``made`` (a table shaped like ``track.calls()``), ``left_out`` (scans that
    cannot be used, with the reason), ``differences`` (plain sentences: where this falls
    short of the real rule) and ``facts_known`` (share of the stocks whose company facts
    are on this computer; the others are sorted into banks and lenders by their name).
    """
    from core import universe
    scans = old_scans()
    scans = scans[scans["scan_size"] >= _LOOKED_UP_BY_HAND]
    names = {s: universe.resolve(s) for s in scans["symbol"].unique()}
    scans = scans.assign(now=scans["symbol"].map(names))
    kinds, with_facts = _kinds(sorted(set(names.values())))
    made, left_out, sessions_at_last = [], [], None
    for scanned_at, scan in scans.groupby("scanned_at"):
        known = closes[closes.index + _MARKET_CLOSE <= pd.Timestamp(scanned_at)]
        why = _unusable(scan, len(known), sessions_at_last)
        if why:
            left_out.append({"scan_date": scan["scan_date"].iloc[0], "why": why})
        else:
            made.append(_judge(scan, known, kinds))
            sessions_at_last = len(known)
    made = pd.concat(made, ignore_index=True) if made else pd.DataFrame()
    facts_known = float(made["symbol"].map(names).isin(with_facts).mean()) if len(made) else 0.0
    return {"made": made, "left_out": left_out, "facts_known": facts_known,
            "differences": _differences(sessions_at_last, facts_known) if len(made) else []}


def _unusable(scan: pd.DataFrame, sessions_before: int, sessions_at_last: int | None) -> str | None:
    """Why a scan cannot be used, or None. ``sessions_at_last`` is how many trading days
    of prices the last used scan had: two scans of the same week are kept apart here
    just as ``track.log()`` keeps them apart in the real record."""
    if scan["bad"].iloc[0]:
        return scan["problem"].iloc[0]
    if scan["scan_size"].iloc[0] < _WHOLE_MARKET:
        return f"it covered only {scan['scan_size'].iloc[0]} stocks"
    if sessions_before < rules.section("buy")["min_sessions"]:
        return "there are not enough prices before it to work out the trend"
    if sessions_at_last is not None:
        gap = sessions_before - sessions_at_last
        if gap < rules.section("track")["snapshot_every_sessions"]:
            return f"it came only {gap} trading days after the scan before it, so it would count the same days twice"
    return None


def _kinds(symbols: list[str]) -> tuple[dict[str, str], set[str]]:
    """Bank, lender, insurer or ordinary company, and the stocks whose facts say so. That
    hardly ever changes, so using what is known today gives the old scans no unfair advantage.
    Where a fact is missing, the name and industry on NSE's list decide."""
    from core import factors, fundamentals, universe
    facts = {s: f["fields"] for s, f in fundamentals.get_many(symbols).items() if f and f.get("fields")}
    kinds = {}
    for symbol in symbols:
        listed = universe.get(symbol) or {}
        known = {key: value for key, value in facts.get(symbol, {}).items() if value is not None}
        kinds[symbol] = factors.kind({"name": listed.get("name"), "sector": listed.get("industry"), **known})
    return kinds, set(facts)


def _judge(scan: pd.DataFrame, known: pd.DataFrame, kinds: dict[str, str]) -> pd.DataFrame:
    """The BUY and "be careful" rules for one scan. ``known`` holds no later prices.

    Ranks and limits work as in ``core/decide.py``; a test holds the two together.
    """
    from core import decide
    rule = rules.section("buy")
    scan = scan.drop_duplicates("now", keep="last").set_index("now")
    scan = scan[scan.index.isin(known.columns)]
    known = known[list(scan.index)]
    trend = decide.trend_inputs(known).reindex(scan.index)
    enough = ((scan["confidence"] >= rule["min_completeness"]) & (trend["sessions"] >= rule["min_sessions"])
              & (trend["vol"] > 0) & trend["ret_6m"].notna())
    scan, trend, known = scan[enough], trend[enough], known.loc[:, enough]

    kind = pd.Series([kinds[s] for s in scan.index], index=scan.index)
    peers = kind.where(kind.isin(("bank", *_LENDERS)), "company")
    points = sum(scan[key] / most for key, most in _MOST_POINTS.items())
    company, price = _rank(points, peers), _rank(scan["Val"], peers)
    # The 12-month half is blank, and so left out, for a stock with less than a year of prices.
    rising = pd.concat([_rank(trend[key] / trend["vol"]) for key in ("ret_6m", "ret_12m")], axis=1).mean(axis=1)
    rank = _rank((company + price + rising) / 3)
    company, price, rising, rank = (r.round(1) for r in (company, price, rising, rank))

    traded = known.iloc[-126:].notna()
    can_buy = traded.iloc[-1] & (traded.sum() >= rule["min_traded_of_126"]) & ~kind.isin(_LENDERS)
    buy = (can_buy & (rank >= rule["min_rank"]) & (company >= rule["min_company"])
           & (price >= rule["min_price"]) & (rising >= rule["min_trend"]))
    return pd.DataFrame({
        "price_date": f"{known.index[-1]:%Y-%m-%d}", "called_at": scan["scanned_at"], "symbol": scan["symbol"],
        "verdict": np.where(buy, "BUY", "DON'T BUY"),
        "careful": company <= rules.section("careful")["company_at_or_below"],
        "rank": rank, "company_rank": company, "price_rank": price, "trend_rank": rising, "price": scan["price"],
    })


def _rank(values: pd.Series, groups: pd.Series | None = None) -> pd.Series:
    """How many of 100 each value beats, within its group. Equal values count as half beaten."""
    values = values.round(6)
    grouped = values.groupby(pd.Series("all", index=values.index) if groups is None else groups)
    return (grouped.rank() - 0.5) / grouped.transform("count") * 100


def _differences(sessions_before: int, facts_known: float) -> list[str]:
    out = ["Missing numbers earned 0 points in the old scans. That cannot be undone, so the company and "
           "price scores are rougher than today's.",
           "NSE's watch lists, pledged shares, banks' bad loans and past yearly losses were not saved then, so "
           "those checks are skipped."]
    if sessions_before < 252:
        out.append("There is less than a year of prices before each scan, so only the 6-month trend is used.")
    if facts_known < 0.95:
        out.append(f"For {1 - facts_known:.0%} of the stocks the company facts are not loaded yet, so whether they "
                   "are a bank, lender or insurer is judged by their name.")
    return out
