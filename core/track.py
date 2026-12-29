"""
StockBot's record: what it said, and how that turned out.

Nobody knows yet whether the BUY rule beats simply owning the market, and the app
must not pretend otherwise. So every verdict of a complete scan is written down
before its result is known, and later compared with two things the owner could
have had instead: the average of all judged stocks, and a real index fund.

    log()         saves the verdicts of one scan
    scoreboard()  how the saved verdicts did, losses included
    replay()      a practice run: today's rule tried on the old scans of 2026.
                  Kept apart from the real record, because the rule was written
                  after those months were known.

``python -m core.track`` prints both.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
from datetime import date, timedelta
from operator import itemgetter

import numpy as np
import pandas as pd

from core import history, paths, rules

MAIN_WAIT = 40                             # trading days: the check that decides a rule's status
_BUY_WITHIN = 5                            # sessions to wait for a trade in a rarely traded stock
_MARKET_CLOSE = pd.Timedelta(hours=15, minutes=30)
_GOOD_SIGN = {"buy": 1, "careful": -1}     # +1: these stocks should do better, -1: worse
_COLUMNS = ["symbol", "verdict", "code", "careful", "rank",
            "company_rank", "price_rank", "trend_rank", "price", "size"]
_FUND = "a Nifty 50 index fund"


# ── saving verdicts ──────────────────────────────────────────────────────────
def log(scan: dict) -> int:
    """Save every verdict of one complete scan. Returns how many were saved.

    0 is a normal answer: the scan was not complete, its prices are already on
    record, or the last saved scan is less than a trading week old. Scans that
    close together would count the same days over and over.
    """
    day, stocks = scan.get("price_date"), scan.get("stocks") or []
    if not (scan.get("complete") and day and stocks):
        return 0
    gap = rules.section("track")["snapshot_every_sessions"]
    saved = [s["price_date"] for s in _saved_scans() if _is_todays_rule(s)]
    if saved and _sessions_between(max(saved), day) < gap:
        return 0
    _finish_last_line(_file())
    paths.append_jsonl(_file(), [{
        "price_date": day,
        "called_at": scan.get("finished_at") or paths.stamp(),
        "rules": scan.get("rules") or rules.name(),
        "numbers": _numbers(),
        "columns": _COLUMNS,
        "calls": [_call(s) for s in stocks],
    }])
    return len(stocks)


def calls() -> pd.DataFrame:
    """Every saved verdict, oldest first: one row per stock per saved scan.

    ``todays_rule`` is False for verdicts of an earlier version of the rule. They
    are never deleted, but they say nothing about the rule used now.
    """
    frames = []
    for scan in _saved_scans():
        df = pd.DataFrame(scan["calls"], columns=scan["columns"])
        for i, key in enumerate(("price_date", "called_at", "rules")):
            df.insert(i, key, scan[key])
        df.insert(3, "todays_rule", _is_todays_rule(scan))
        for key in ("rank", "company_rank", "price_rank", "trend_rank", "price"):
            df[key] = pd.to_numeric(df[key], errors="coerce")
        frames.append(df)
    if not frames:
        return pd.DataFrame(columns=["price_date", "called_at", "rules", "todays_rule", *_COLUMNS])
    return pd.concat(frames, ignore_index=True)


def _file() -> str:
    return paths.track("calls.jsonl")


def _saved_scans() -> list[dict]:
    """One line of the file is one scan, so a scan is saved whole or not at all."""
    scans = [s for s in paths.read_jsonl(_file()) if s.get("calls") and s.get("price_date")]
    return sorted(scans, key=lambda s: (s["price_date"], s["called_at"]))


def _call(stock: dict) -> list:
    pillars = stock.get("pillars") or {}

    def rounded(value, places=1):
        return None if value is None else round(float(value), places)

    return [stock["symbol"], stock.get("verdict"), stock.get("code"), bool(stock.get("careful")),
            rounded(stock.get("rank")),
            *(rounded((pillars.get(p) or {}).get("rank")) for p in ("company", "price", "trend")),
            rounded(stock.get("price"), 2), stock.get("size")]


def _numbers() -> str:
    """A fingerprint of the rule's numbers. It catches a rule that was changed
    without changing its name, which must not inherit the old rule's record."""
    parts = {key: rules.section(key) for key in ("buy", "careful")}
    return hashlib.sha1(json.dumps(parts, sort_keys=True).encode()).hexdigest()[:10]


def _is_todays_rule(scan: dict) -> bool:
    return scan.get("rules") == rules.name() and scan.get("numbers") == _numbers()


def _sessions_between(start: str, end: str) -> int:
    """Trading days after ``start`` up to and including ``end``."""
    from core import nse_calendar
    first = date.fromisoformat(start)
    days = (date.fromisoformat(end) - first).days
    return sum(nse_calendar.is_trading_day(first + timedelta(days=i)) for i in range(1, days + 1))


def _finish_last_line(path: str) -> None:
    """A save that was cut off leaves half a line. Close it, or the next save
    would be glued to it and lost as well."""
    try:
        with open(path, "rb+") as f:
            if f.seek(0, os.SEEK_END) == 0:
                return
            f.seek(-1, os.SEEK_END)
            if f.read(1) != b"\n":
                f.write(b"\n")
    except FileNotFoundError:
        pass


# ── checking them against real prices ────────────────────────────────────────
def _prices_since(first_day: str) -> tuple[pd.DataFrame, pd.Series]:
    """Split-adjusted closing prices, and the index fund's price on the same days.

    The fund's price comes out a few hours after the market closes. Until then it
    is left blank instead of repeating the day before.
    """
    from core import prices
    days = (paths.today_ist() - date.fromisoformat(first_day)).days + 30
    closes, fund = prices.panel("close", days=days), prices.fund(days=days)
    if closes.empty or fund.empty:
        return closes, pd.Series(np.nan, index=closes.index)
    return closes, fund.reindex(closes.index, method="ffill").where(closes.index <= fund.index[-1])


def _first_chance(sessions: pd.DatetimeIndex, price_date: str, called_at: str) -> int:
    """Position of the first closing price the owner could really have paid: after
    the day the verdict was based on, and after the verdict existed."""
    called = pd.Timestamp(called_at)
    if called.tzinfo:
        called = called.tz_convert(paths.IST).tz_localize(None)
    possible = (sessions > pd.Timestamp(price_date)) & (sessions + _MARKET_CLOSE > called)
    return int(possible.argmax()) if possible.any() else len(sessions)


def _picked(made: pd.DataFrame, rule: str) -> pd.Series:
    return made["verdict"].eq("BUY") if rule == "buy" else made["careful"].astype(bool)


def _check(made: pd.DataFrame, closes: pd.DataFrame, fund: pd.Series) -> list[dict]:
    """Every finished result: one per saved scan, rule and waiting time.

    A stock that stopped trading keeps its last price: leaving it out would quietly
    remove the worst results. A stock whose price was reset is left out and counted:
    no share can rise that much in a day, so the number of shares must have changed
    (NSE does not list every merger of shares) and the result would mean nothing.
    """
    from core import prices, universe
    settings = rules.section("track")
    cost = settings["round_trip_cost_pct"]
    bought = closes.bfill(limit=_BUY_WITHIN - 1)
    latest = closes.ffill()
    resets = (latest.pct_change() * 100 >= prices.JUMP_UP_PCT).cumsum()
    names = {s: universe.resolve(s) for s in made["symbol"].unique()}
    out = []
    for (price_date, called_at), scan in made.groupby(["price_date", "called_at"]):
        start = _first_chance(closes.index, price_date, called_at)
        for wait in settings["horizons"]:
            end = start + wait
            if end >= len(closes):
                continue
            change = (latest.iloc[end] / bought.iloc[start] - 1) * 100
            change = change.where(resets.iloc[end] == resets.iloc[start])
            change = change.reindex(scan["symbol"].map(names)).set_axis(scan.index)
            average = change[scan["rank"].notna()].mean()
            index_fund = (fund.iloc[end] / fund.iloc[start] - 1) * 100
            for rule, sign in _GOOD_SIGN.items():
                picked = change[_picked(scan, rule)]
                moves = picked.dropna()
                if moves.empty:
                    continue
                # Costs always count against the rule: buying a pick costs money,
                # and so does swapping a "be careful" stock for something else.
                plain_result = moves.mean()
                if rule == "buy":
                    moves = moves - cost
                out.append({
                    "rule": rule, "sessions": wait, "start": start, "price_date": price_date,
                    "bought_on": f"{closes.index[start]:%Y-%m-%d}",
                    "checked_on": f"{closes.index[end]:%Y-%m-%d}",
                    "result_pct": moves.mean(), "average_pct": average, "fund_pct": index_fund,
                    "gap_average": sign * (plain_result - average) - cost,
                    "gap_fund": sign * (plain_result - index_fund) - cost,
                    "moves": moves.set_axis(scan.loc[moves.index, "symbol"]),
                    "not_checked": len(picked) - len(moves),
                })
    return out


# ── adding it up ─────────────────────────────────────────────────────────────
def _periods(starts: list[int], wait: int) -> list[int]:
    """Number the separate periods. Checks that begin while an earlier one is
    still running share most of its days, so together they are one piece of
    evidence, not several."""
    numbers, period, over_at = [], 0, -1
    for start in starts:
        if start >= over_at:
            period, over_at = period + 1, start + wait
        numbers.append(period)
    return numbers


def _could_be_luck(gaps: pd.Series) -> bool:
    """True until the average gap is well outside its usual ups and downs. Two and
    a half times the usual error is strict on purpose: neighbouring periods still
    share some days, which makes the error look smaller than it is."""
    gaps = gaps.dropna()
    if len(gaps) < rules.section("track")["periods_to_fail"]:
        return True
    return abs(gaps.mean()) < 2.5 * gaps.std(ddof=1) / math.sqrt(len(gaps))


def _add_up(checks: list[dict], wait: int) -> dict:
    """One rule after one waiting time: plain averages over its scans, and the same
    gaps for every separate period."""
    checks = sorted((c for c in checks if c["sessions"] == wait), key=itemgetter("start"))
    keys = ["result_pct", "average_pct", "fund_pct", "gap_average", "gap_fund"]
    table = pd.DataFrame(checks, columns=keys, dtype=float)
    numbers = _periods([c["start"] for c in checks], wait)
    each = table[["gap_average", "gap_fund"]].groupby(numbers).mean()
    with_fund = [c for c in checks if pd.notna(c["fund_pct"])]
    compared = sum(len(c["moves"]) for c in with_fund)
    beat = sum(int((c["moves"] > c["fund_pct"]).sum()) for c in with_fund)
    ends = [{"symbol": c["moves"].index[i], "bought_on": c["bought_on"], "checked_on": c["checked_on"],
             "result_pct": c["moves"].iloc[i]} for c in checks for i in (c["moves"].argmax(), c["moves"].argmin())]
    return {
        "sessions": wait,
        "scans": len(checks),
        "periods": len(each),
        "finished": sum(len(c["moves"]) for c in checks),
        "not_checked": sum(c["not_checked"] for c in checks),
        **table.mean().to_dict(),
        "by_period": [{"bought_from": checks[numbers.index(n)]["bought_on"], "scans": numbers.count(n),
                       **gaps.to_dict()} for n, gaps in each.iterrows()],
        "beat_fund_pct": 100 * beat / compared if compared else None,
        "could_be_luck": _could_be_luck(each["gap_average"]) or _could_be_luck(each["gap_fund"]),
        "best": max(ends, key=itemgetter("result_pct"), default=None),
        "worst": min(ends, key=itemgetter("result_pct"), default=None),
    }


def _status(result: dict) -> str:
    """Has the rule earned an answer? Both gaps must agree twice: averaged over the
    scans, and with every separate period counting once. Otherwise one lucky month
    with many scans could decide alone."""
    settings = rules.section("track")
    periods = pd.DataFrame(result["by_period"], columns=["gap_average", "gap_fund"], dtype=float)
    gaps = [result["gap_average"], result["gap_fund"], *periods.mean()]
    if any(pd.isna(g) for g in gaps):
        return "on trial"
    if result["periods"] >= settings["periods_to_prove"] and min(gaps) > 0:
        return "working"
    if result["periods"] >= settings["periods_to_fail"] and max(gaps) < 0:
        return "not working"
    return "on trial"


def _report(rule: str, made: pd.DataFrame, checks: list[dict]) -> dict:
    """Everything known about one rule. The main numbers are those after MAIN_WAIT."""
    checks = [c for c in checks if c["rule"] == rule]
    waits = [_add_up(checks, wait) for wait in rules.section("track")["horizons"]]
    main = next(w for w in waits if w["sessions"] == MAIN_WAIT)
    picked = made[_picked(made, rule)]
    return {
        "rule": rule,
        "status": _status(main),
        "calls": len(picked),
        "stocks": int(picked["symbol"].nunique()),
        "periods_needed": rules.section("track")["periods_to_prove"],
        **main,
        "horizons": waits,
        "checks": [{**{k: v for k, v in c.items() if k not in ("moves", "start", "rule")},
                    "picks": len(c["moves"])} for c in checks if c["sessions"] == MAIN_WAIT],
    }


# ── the scoreboard ───────────────────────────────────────────────────────────
def scoreboard() -> dict:
    """How the saved verdicts of today's rule did. Safe to call at any time.

    ``buy`` and ``careful`` each hold a status ("on trial", "working" or "not
    working"), the averages after 40 trading days, the same for every waiting time
    under ``horizons``, one row per finished scan under ``checks``, and ``text``: short
    sentences that can be shown as they are. A gap is always "points gained by
    following the rule, after costs", so for "careful" it is what staying away from
    those stocks was worth. Numbers not known yet are None.
    """
    made = calls()
    made = made[made["todays_rule"].astype(bool)]
    checks, closes, missing, too_old = [], pd.DataFrame(), "record", 0
    if len(made):
        missing = "prices"
        closes, fund = _prices_since(made["price_date"].min())
        covered = pd.Series(False, index=made.index)
        if len(closes):
            covered = made["price_date"] >= f"{closes.index[0]:%Y-%m-%d}"
        if covered.any():
            missing = "fund" if fund.isna().all() else None
            too_old = made.loc[~covered, "price_date"].nunique()
            made = made[covered]
            checks = _check(made, closes, fund)
    out = {
        "as_of": paths.stamp(),
        "prices_to": f"{closes.index[-1]:%Y-%m-%d}" if len(closes) else None,
        "rules": rules.name(),
        "frozen_on": rules.load()["frozen_on"],
        "saved_scans": int(made["price_date"].nunique()),
        "first_day": made["price_date"].min() if len(made) else None,
        "last_day": made["price_date"].max() if len(made) else None,
        "how": _how(),
    }
    for rule in _GOOD_SIGN:
        report = _report(rule, made, checks)
        report["next_result_on"] = _next_result(rule, made, closes.index)
        report["text"] = _explain(report, missing)
        if too_old:
            report["text"].append(f"{_count(too_old, 'saved scan is', 'saved scans are')} older than the prices on "
                                  "this computer and could not be checked.")
        out[rule] = report
    out["headline"] = out["buy"]["text"][0]
    return paths.plain(out)


def _next_result(rule: str, made: pd.DataFrame, sessions: pd.Index) -> str | None:
    """Roughly when the next check is ready, stepping over weekends and holidays."""
    picked = made[_picked(made, rule)]
    if not len(sessions) or picked.empty:
        return None
    ends = [_first_chance(sessions, day, at) + MAIN_WAIT
            for day, at in set(zip(picked["price_date"], picked["called_at"]))]
    waiting = [end for end in ends if end >= len(sessions)]
    if not waiting:
        return None
    from core import nse_calendar
    day, left = sessions[-1].date(), min(waiting) - (len(sessions) - 1)
    for _ in range(4 * MAIN_WAIT):
        if left <= 0:
            break
        day += timedelta(days=1)
        left -= bool(nse_calendar.is_trading_day(day))
    return day.isoformat()


# ── plain sentences ──────────────────────────────────────────────────────────
def _day(iso: str) -> str:
    d = date.fromisoformat(iso)
    return f"{d.day} {d:%b %Y}"


def _count(n: int, one: str, many: str) -> str:
    return f"{n:,} {one if n == 1 else many}"


def _versus(gap: float, other: str) -> str:
    if abs(gap) < 0.05:
        return f"the same as {other}"
    return f"{abs(gap):.1f} points {'better' if gap > 0 else 'worse'} than {other}"


def _gained(gap: float) -> str:
    if abs(gap) < 0.05:
        return "made no difference"
    return f"{'gained' if gap > 0 else 'lost'} {abs(gap):.1f} points"


def _result_text(r: dict) -> str:
    """Both comparisons, always in the same sentence: one alone would mislead."""
    fund_known = not pd.isna(r["gap_fund"])
    if r["rule"] == "buy":
        text = (f"After {MAIN_WAIT} trading days and costs, BUY picks did "
                f"{_versus(r['gap_average'], 'the average stock')}")
        return text + (f" and {_versus(r['gap_fund'], _FUND)}." if fund_known else ".")
    text = (f"After {MAIN_WAIT} trading days and costs, owning the average stock instead of the "
            f"\"be careful\" stocks {_gained(r['gap_average'])}")
    return text + (f", and owning {_FUND} instead {_gained(r['gap_fund'])}." if fund_known else ".")


def _waits_text(r: dict) -> list[str]:
    """A result that turns around when you wait a little longer is a weak result."""
    out = []
    for key, other in (("gap_average", "the average stock"), ("gap_fund", "the fund")):
        gaps = [(w["sessions"], w[key]) for w in r["horizons"] if not pd.isna(w[key])]
        if len({gap > 0 for _, gap in gaps if abs(gap) >= 0.05}) == 2:
            said = [f"{_gained(gap)} after {sessions}" for sessions, gap in gaps]
            out.append(f"Against {other} the answer depends on how long you wait: it {', '.join(said[:-1])} "
                       f"and {said[-1]} trading days.")
    return out


def _sudden_drop(pick: dict) -> dict | None:
    """A one-day fall inside a result that no listed split or demerger explains."""
    from core import prices
    found = [j for j in prices.jumps(pick["symbol"])
             if j["move_pct"] < 0 and pick["bought_on"] < j["date"] <= pick["checked_on"]]
    return min(found, key=lambda j: j["move_pct"], default=None)


def _picks_text(r: dict) -> str:
    results = _count(r["finished"], "finished result", "finished results")
    share = "" if r["beat_fund_pct"] is None else f"{r['beat_fund_pct']:.0f}% of the {results} beat the fund. "
    best, worst = r["best"], r["worst"]
    text = (f"{share}Best: {best['symbol']} ({best['result_pct']:+.0f}%). "
            f"Worst: {worst['symbol']} ({worst['result_pct']:+.0f}%).")
    drop = _sudden_drop(worst)
    if drop:
        text += (f" {worst['symbol']} fell {-drop['move_pct']:.0f}% in one day ({_day(drop['date'])}) and NSE lists "
                 "no split for it, so check that number before you believe it.")
    return text


def _explain(r: dict, missing: str | None) -> list[str]:
    """What the owner should know about one rule today, the most important first."""
    buy = r["rule"] == "buy"
    what = "BUY call" if buy else "\"be careful\" warning"
    made = _count(r["calls"], what, what + "s")
    if missing == "record":
        return ["No record yet. StockBot starts keeping score with its next full update."]
    if not r["calls"]:
        return [f"No {what} has been made yet, so there is nothing to judge."]
    if missing == "prices":
        return [f"{made} saved. The prices needed to check them are not on this computer yet."]
    if not r["finished"]:
        due = f" The first result is due around {_day(r['next_result_on'])}." if r["next_result_on"] else ""
        return [f"On trial: {made} so far, and {'it is not' if r['calls'] == 1 else 'none is'} old enough to judge.",
                f"A result needs {MAIN_WAIT} trading days, about 2 months.{due}"]

    periods = _count(r["periods"], "separate 2-month period", "separate 2-month periods")
    if r["status"] == "working":
        first = f"Working so far: over {periods}, " + (
            "BUY picks did better than both comparisons, after costs." if buy else
            "these stocks did worse than both comparisons, so the warning helped.")
    elif r["status"] == "not working":
        first = f"Not working: over {periods}, " + (
            "BUY picks did worse than both comparisons. The index fund would have been the better choice." if buy else
            "staying away from these stocks did not pay.")
    elif r["periods"] < r["periods_needed"]:
        first = f"On trial: {periods} finished, and {r['periods_needed']} are needed before this proves anything."
    else:
        first = f"Still on trial: after {periods} it has not beaten both comparisons."
    text = [first, _result_text(r), *_waits_text(r), _picks_text(r)]
    if r["not_checked"]:
        text.append(f"{_count(r['not_checked'], 'call', 'calls')} could not be checked, because the price is "
                    "missing or was reset (as when shares are merged).")
    if missing == "fund":
        text.append("The index fund's price could not be loaded, so half of the comparison is missing.")
    elif r["periods"] < rules.section("track")["periods_to_fail"]:
        text.append("That is too few periods to tell skill from luck.")
    elif r["could_be_luck"]:
        text.append("The difference is small next to its ups and downs, so it could still be luck.")
    return text


def _how() -> list[str]:
    settings = rules.section("track")
    waits = settings["horizons"]
    return [
        "A full update is saved with every answer in it, at most once a week, before anyone can know how it "
        "turns out. Losses stay in.",
        f"Each stock is bought on paper at the next closing price, and {settings['round_trip_cost_pct']}% "
        "is taken off for buying and selling costs.",
        f"After {', '.join(map(str, waits[:-1]))} and {waits[-1]} trading days it is compared with the average "
        "of all judged stocks, and with a Nifty 50 index fund you could really buy.",
        f"It is called working only after {settings['periods_to_prove']} separate 2-month periods ahead of both, "
        f"and not working after {settings['periods_to_fail']} or more behind both.",
        "1 point means ₹1 on every ₹100. Tax is not counted. Dividends are counted for the fund but not for "
        "the stocks, which makes StockBot look slightly worse, not better.",
        "You plan to hold for years. Two months is only an early test of that.",
    ]


# ── the replay ───────────────────────────────────────────────────────────────
_REPLAY_METHOD = 1                         # raise it when the replay works differently


def replay(force: bool = False) -> dict:
    """Today's rule tried on the old scans: a practice run, never the record.

    ``buy`` and ``careful`` look like the ones in ``scoreboard()``, with the status
    "practice run". ``ready`` is False, with the reason in ``text``, while the prices
    are missing. Saved in ``data/track/replay.json``: once every price and company fact
    is in, the answer only changes when a price is corrected, so it is kept for a month.
    """
    path, key = paths.track("replay.json"), f"{_REPLAY_METHOD}|{rules.name()}|{_numbers()}"
    saved = paths.read_json(path, {})
    if not force and saved.get("key") == key and saved.get("final"):
        age = paths.age_hours(saved.get("made_at"))
        if age is not None and age < 30 * 24:
            return saved
    out = paths.plain({"label": "Replay: a practice run on old scans", "key": key,
                       "made_at": paths.stamp(), **_run_replay()})
    if out["ready"]:
        paths.write_json(path, out, indent=1)
    return out


def _run_replay() -> dict:
    not_ready = {"ready": False, "final": False, "scans": [], "left_out": [], "buy": None, "careful": None,
                 "differences": []}
    old = history.old_scans()
    if old.empty:
        return {**not_ready, "text": ["There are no old scans to try the rule on."]}
    a_year_before = date.fromisoformat(old["scan_date"].min()) - timedelta(days=370)
    closes, fund = _prices_since(a_year_before.isoformat())
    if closes.empty:
        return {**not_ready, "text": ["The replay needs a year of prices, which are not downloaded yet."]}
    found = history.verdicts(closes)
    made = found["made"]
    if made.empty:
        return {**not_ready, "left_out": found["left_out"],
                "text": ["The replay needs more old prices. None of the old scans has half a year of them before it."]}

    checks = _check(made, closes, fund)
    buy, careful = ({**_report(rule, made, checks), "status": "practice run"} for rule in _GOOD_SIGN)
    days = sorted(made["price_date"].unique())
    # There are always "be careful" stocks, so their checks show whether every scan is finished.
    final = found["facts_known"] > 0.9 and all(w["scans"] == len(days) and pd.notna(w["gap_fund"])
                                               for w in careful["horizons"])
    return {"ready": True, "final": final, "scans": days, "left_out": found["left_out"],
            "buy": buy, "careful": careful, "text": _replay_text(buy, careful, days),
            "differences": found["differences"]}


def _replay_text(buy: dict, careful: dict, days: list[str]) -> list[str]:
    written = date.fromisoformat(rules.load()["frozen_on"])
    text = [
        f"This is a replay, a practice run, not StockBot's record. The rule was written in {written:%B %Y}, after "
        "these months were already known, so expect less from it in real life.",
        f"{_count(len(days), 'old scan', 'old scans')} from {_day(days[0])} to {_day(days[-1])} could be used. "
        f"They overlap so much that they are only {_count(careful['periods'], 'separate period', 'separate periods')} "
        f"of {MAIN_WAIT} trading days. That is far too few to prove anything.",
    ]
    for report in (buy, careful):
        if report["finished"]:
            text += [_result_text(report), _times_text(report), *_waits_text(report)]
    return text


def _times_text(r: dict) -> str:
    """An average can hide that a rule worked in one month and failed in the next."""
    checks, n = r["checks"], len(r["checks"])
    text = f"It paid off on {sum(c['gap_average'] > 0 for c in checks)} of {n} scans against the average stock"
    if pd.isna(r["gap_fund"]):
        return text + "."
    text += f" and on {sum(c['gap_fund'] > 0 for c in checks)} of {n} against the fund."
    if r["rule"] == "buy" and n > 1:
        ends = [pick(checks, key=itemgetter("gap_fund")) for pick in (max, min)]
        best, worst = (f"{abs(c['gap_fund']):.1f} points {'gained' if c['gap_fund'] > 0 else 'lost'} "
                       f"(bought {_day(c['bought_on'])})" for c in ends)
        text += f" Against the fund the results ran from {best} to {worst}."
    return text


# ── printing ─────────────────────────────────────────────────────────────────
def _table(checks: list[dict]) -> list[str]:
    def number(value):
        return "    -" if value is None else f"{value:+5.1f}"
    lines = ["  bought       checked      picks   result  average stock   index fund"]
    for c in checks:
        lines.append(f"  {c['bought_on']}   {c['checked_on']}   {c['picks']:>5}    {number(c['result_pct'])}"
                     f"          {number(c['average_pct'])}        {number(c['fund_pct'])}")
    return lines


def main() -> None:
    board, practice = scoreboard(), replay()
    print(f"STOCKBOT'S RECORD  (rule {board['rules']}, written {_day(board['frozen_on'])})")
    for rule, title in (("buy", "BUY"), ("careful", "BE CAREFUL")):
        print(f"\n{title}: {board[rule]['status']}")
        print("\n".join("  " + line for line in board[rule]["text"]))
        if board[rule]["checks"]:
            print("\n".join(_table(board[rule]["checks"])))
    print(f"\n\n{practice['label'].upper()}")
    print("\n".join("  " + line for line in practice["text"]))
    for rule, title in (("buy", "BUY"), ("careful", "BE CAREFUL")):
        if practice[rule]:
            print(f"\n{title}, percent after {MAIN_WAIT} trading days")
            print("\n".join(_table(practice[rule]["checks"])))
    left_out = [f"{_day(x['scan_date'])}: {x['why']}" for x in practice["left_out"]]
    for heading, lines in (("What the practice run cannot do", practice["differences"]),
                           ("Old scans left out", left_out), ("How the score is kept", board["how"])):
        if lines:
            print(f"\n{heading}")
            print("\n".join("  - " + line for line in lines))


if __name__ == "__main__":
    main()
