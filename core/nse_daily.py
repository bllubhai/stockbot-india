"""
NSE's official end-of-day files, kept on this computer.

Every trading evening NSE publishes one file with the price of every listed
stock. Keeping those files means the whole market costs one download a day
instead of two thousand questions to Yahoo, and the prices are the official ones.

Saved under data/market/:
    prices/YYYY-MM.parquet   one row per stock per day, prices exactly as NSE printed them
    prices/closed.json       days proven to have had no trading
    index.parquet            closing value of every NSE index
    actions.json             splits, bonuses, demergers, rights issues, dividends
    fund.json                daily price of one real Nifty 50 index fund

Nothing here is corrected for splits. ``core/prices.py`` does that when it reads.

Two things about NSE's site shape this module:
- Asked for a day without trading, it answers with the *previous* session's prices
  as if nothing were wrong. Only the date written inside the file can be trusted.
- A few sessions fall on a Sunday (budget day, Diwali). Every price file repeats
  the closing prices of the session before it, so when those do not match what is
  saved, a session is missing in between and is looked for.
"""

from __future__ import annotations

import contextlib
import io
import os
import re
import tempfile
from datetime import date, datetime, timedelta
from fractions import Fraction

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from core import net, paths

PRICES_URL = "https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_{:%d%m%Y}.csv"
INDEX_URL = "https://nsearchives.nseindia.com/content/indices/ind_close_all_{:%d%m%Y}.csv"
ACTIONS_URL = "https://www.nseindia.com/api/corporates-corporateActions"

# UTI Nifty 50 Index Fund, direct plan, growth: a fund a person can really buy, so
# "would the index fund have done better?" is answered with costs included.
FUND_CODE = 120716
FUND_URL = f"https://api.mfapi.in/mf/{FUND_CODE}"
AMFI_URL = "https://portal.amfiindia.com/DownloadNAVHistoryReport_Po.aspx"
AMFI_UTI = 28                              # AMFI's number for the fund house

SERIES = ("EQ", "BE", "BZ")                # best first: one row is kept per stock per day
MIN_STOCKS = 1000                          # fewer than this and the file is damaged
ACTION_YEARS = 10                          # so an old purchase still gets its bonus shares
ACTIONS_AHEAD = 90                         # days of announced actions to keep in view

_WAITS = (2, 6)                            # a failed day is asked for again next time
_SETTLED = timedelta(days=3)               # after this long NSE's answer about a day is final
_SAVE_EVERY = 10                           # downloaded days held in memory at most

_FIELDS = {"PREV_CLOSE": "prev_close", "OPEN_PRICE": "open", "HIGH_PRICE": "high",
           "LOW_PRICE": "low", "CLOSE_PRICE": "close", "TTL_TRD_QNTY": "volume",
           "TURNOVER_LACS": "turnover", "DELIV_PER": "delivery"}
_PRICE_SCHEMA = pa.schema([("date", pa.date32()), ("symbol", pa.string()), ("series", pa.string()),
                           *((name, pa.float64()) for name in _FIELDS.values())])
_INDEX_SCHEMA = pa.schema([("date", pa.date32()), ("name", pa.string()), ("close", pa.float64())])


# ── the one public job ───────────────────────────────────────────────────────
def catch_up(days: int = 400, progress=None, stop=None) -> dict:
    """Download every trading day of the last ``days`` calendar days not saved yet.

    Newest first and saved as it goes, so stopping early loses nothing.
    ``progress(done, total, text)`` is called before each day, and ``stop`` is a
    ``threading.Event``.

    Returns ``added`` (days saved now), ``last`` (newest saved day), ``missing``
    (days that should exist but could not be fetched, asked for again next time),
    ``ok`` (nothing is missing and the list of splits is up to date) and ``note``
    (what a person should know, or None).
    """
    try:
        with paths.only_one("prices"):
            return _Update(days, progress, stop).run()
    except paths.AlreadyRunning:
        days_saved = saved_days()
        return {"added": 0, "last": days_saved[-1].isoformat() if days_saved else None,
                "missing": [], "ok": False,
                "note": "Prices are already being updated in another StockBot window."}


class _Update:
    """One run of ``catch_up``."""

    def __init__(self, days: int, progress, stop):
        self.days, self.progress, self.stop = days, progress or (lambda *_: None), stop
        self.today = paths.today_ist()
        self.saved = set(saved_days())
        self.closed = {date.fromisoformat(d) for d in paths.read_json(_closed_file(), [])}
        self.missing: set[date] = set()
        self.asked: set[date] = set()
        self.added = 0
        self.refused_in_a_row = 0
        self.unreachable = self.gave_up = False
        self.held_prices: list[pd.DataFrame] = []
        self.held_index: list[pd.DataFrame] = []

    def run(self) -> dict:
        try:
            self._download_days()
            self._find_skipped_sessions()
            self._fill_index()
        finally:
            self._save()
        last = max(self.saved, default=None)
        notes = [self._explain(last)] if self.missing or self._stopped() else []

        actions_ok = False
        if not self.unreachable:
            try:
                _update_actions(self.days, last, self.stop)
                actions_ok = True
            except net.Unavailable:
                notes.append("NSE's list of splits and bonuses could not be checked, "
                             "so a very recent split could look like a price fall.")
            with contextlib.suppress(net.Unavailable):     # only the comparison line suffers
                _update_fund(last)
        return {"added": self.added, "last": last.isoformat() if last else None,
                "missing": [d.isoformat() for d in sorted(self.missing)],
                "ok": bool(last) and actions_ok and not self.missing and not self._stopped(),
                "note": " ".join(notes) or None}

    # downloading
    def _download_days(self) -> None:
        from core import nse_calendar

        end = nse_calendar.last_session()
        start = self.today - timedelta(days=self.days)
        todo = [d for d in _between(start - timedelta(days=1), end + timedelta(days=1))[::-1]
                if d not in self.saved and d not in self.closed and nse_calendar.is_trading_day(d)]
        self.missing.update(todo)
        for done, day in enumerate(todo):
            if self.gave_up or self._stopped():
                return
            if day not in self.saved:
                self.progress(done, len(todo), f"Prices for {_say(day)}")
                self._fetch(day)
        self.progress(len(todo), len(todo), "Prices checked")

    def _fetch(self, day: date) -> None:
        """Get one day, or learn that there was no trading on it."""
        self.asked.add(day)
        try:
            found, rows = _price_file(day)
        except net.Unavailable as e:
            self.missing.add(day)
            self.refused_in_a_row += 1
            self.unreachable = e.status is None
            self.gave_up = self.unreachable or self.refused_in_a_row == 2
            return
        self.refused_in_a_row = 0
        if found is None:
            return
        # For a day without trading NSE sends the session before it, which may not be saved yet.
        if found not in self.saved:
            self.held_prices.append(rows)
            self.saved.add(found)
            self.missing.discard(found)
            self.added += 1
            self._fetch_index(found)
            if len(self.held_prices) >= _SAVE_EVERY:
                self._save()
        # It also does that while a new file is late, so a recent day stays open for now.
        if found != day and day < self.today - _SETTLED:
            self.closed.add(day)
            self.missing.discard(day)

    def _find_skipped_sessions(self) -> None:
        """Prove that the days between saved sessions had no trading, or fetch them."""
        self._save()
        days = self._window()
        gaps = [(a, b, unproven) for a, b in zip(days, days[1:])
                if (unproven := [d for d in _between(a, b) if d not in self.closed])]
        if not gaps:
            return
        follows = _follows(gaps[0][0])
        for a, b, unproven in gaps:
            if follows[a, b]:
                self.closed.update(unproven)
                self.missing.difference_update(unproven)
                continue
            for day in unproven:
                if day not in self.asked and not self.gave_up and not self._stopped():
                    self._fetch(day)

    def _fetch_index(self, day: date) -> None:
        """Indexes are only for comparing, so losing one must not cost a day of prices."""
        with contextlib.suppress(net.Unavailable):
            rows = _index_file(day)
            if rows is not None:
                self.held_index.append(rows)

    def _fill_index(self) -> None:
        """Ask again for index files that failed earlier, a few at a time."""
        if self.gave_up or self._stopped():
            return
        self._save()
        table = read_table(paths.market("index.parquet"), ["date"])
        have = set(table["date"].unique().to_pylist()) if table is not None else set()
        for day in sorted((d for d in self._window() if d not in have), reverse=True)[:10]:
            self._fetch_index(day)

    def _window(self) -> list[date]:
        """Saved trading days in the stretch that was asked for, oldest first."""
        first = self.today - timedelta(days=self.days)
        return sorted(d for d in self.saved if d >= first)

    def _save(self) -> None:
        if self.held_index:
            _merge(paths.market("index.parquet"), pd.concat(self.held_index), _INDEX_SCHEMA)
        if self.held_prices:
            rows = pd.concat(self.held_prices)
            for month, part in rows.groupby(rows["date"].map(lambda d: d.strftime("%Y-%m"))):
                _merge(paths.market("prices", f"{month}.parquet"), part, _PRICE_SCHEMA)
        self.held_index, self.held_prices = [], []
        paths.write_json(_closed_file(), sorted(self.closed))

    def _stopped(self) -> bool:
        return self.stop is not None and self.stop.is_set()

    def _explain(self, last: date | None) -> str:
        if self.unreachable:
            return "NSE's website could not be reached." + (f" Prices are from {_say(last)}." if last else "")
        if self._stopped():
            return "Stopped early. Everything downloaded so far is saved."
        if self.missing == {self.today}:
            return ("NSE has not published today's prices yet. They usually arrive "
                    "by about 7:30 in the evening.")
        others = len(self.missing) - 1
        more = f" and {others} other day{'s' if others > 1 else ''}" if others else ""
        return (f"Prices for {_say(max(self.missing))}{more} could not be downloaded. "
                "StockBot will try again next time.")


# ── reading what is saved ────────────────────────────────────────────────────
def month_files() -> list[str]:
    """Paths of the saved price files, oldest first."""
    folder = os.path.dirname(paths.market("prices", "x"))
    return [os.path.join(folder, f) for f in sorted(os.listdir(folder))
            if re.fullmatch(r"\d{4}-\d{2}\.parquet", f)]


def read_table(path: str, columns: list[str] | None = None) -> pa.Table | None:
    """One saved file, or None when it is missing or damaged (its days are fetched again)."""
    try:
        return pq.read_table(path, columns=columns, page_checksum_verification=True)
    except (OSError, pa.ArrowInvalid):
        return None


def saved_days() -> list[date]:
    """Trading days that are saved, oldest first."""
    days: set[date] = set()
    for path in month_files():
        table = read_table(path)               # all of it, so damage anywhere in the file is noticed
        if table is not None:
            days.update(table["date"].unique().to_pylist())
    return sorted(days)


def _follows(first: date) -> dict[tuple[date, date], bool]:
    """For every two neighbouring saved days from ``first`` on: does the later file
    repeat the earlier one's closing prices? If not, a session between them is missing."""
    tables = [read_table(p, ["date", "symbol", "prev_close", "close"]) for p in month_files()
              if os.path.basename(p)[:7] >= first.strftime("%Y-%m")]
    rows = pa.concat_tables([t for t in tables if t is not None], promote_options="permissive").to_pandas()
    close = rows.pivot(index="date", columns="symbol", values="close")
    before = rows.pivot(index="date", columns="symbol", values="prev_close")
    out = {}
    for a, b in zip(close.index, close.index[1:]):
        gap = (close.loc[a] - before.loc[b]).abs().dropna()
        out[a, b] = len(gap) > 0 and float((gap < 0.006).mean()) > 0.5
    return out


# ── NSE's files ──────────────────────────────────────────────────────────────
def read_prices(text: str) -> tuple[date, pd.DataFrame]:
    """The day a price file is really for, and one row per stock.

    ``turnover`` is in ₹ crore and ``delivery`` is the percentage of shares that
    changed hands for good. NSE leaves delivery out for BE and BZ, so it is NaN there.
    """
    raw = pd.read_csv(io.StringIO(text), dtype=str, skipinitialspace=True, keep_default_na=False)
    raw.columns = raw.columns.str.strip()
    raw = raw.apply(lambda column: column.str.strip())
    day = datetime.strptime(raw["DATE1"].iloc[0], "%d-%b-%Y").date()
    rows = pd.DataFrame({"date": day, "symbol": raw["SYMBOL"], "series": raw["SERIES"]})
    for theirs, ours in _FIELDS.items():
        rows[ours] = pd.to_numeric(raw[theirs], errors="coerce")
    rows["turnover"] /= 100                # NSE counts in lakhs
    rows = rows[rows["series"].isin(SERIES) & (rows["close"] > 0)]
    rows = rows.sort_values("series", key=lambda s: s.map(SERIES.index), kind="stable")
    return day, rows.drop_duplicates("symbol")


def read_indexes(text: str) -> tuple[date, pd.DataFrame]:
    """The day an index file is for, and the closing value of every index in it."""
    raw = pd.read_csv(io.StringIO(text), dtype=str, skipinitialspace=True, keep_default_na=False)
    raw.columns = raw.columns.str.strip()
    day = datetime.strptime(raw["Index Date"].iloc[0].strip(), "%d-%m-%Y").date()
    rows = pd.DataFrame({"date": day, "name": raw["Index Name"].str.strip(),
                         "close": pd.to_numeric(raw["Closing Index Value"], errors="coerce")})
    return day, rows[rows["close"] > 0].drop_duplicates("name")


def _price_file(day: date) -> tuple[date | None, pd.DataFrame | None]:
    text = _file(PRICES_URL.format(day))
    if text is None:
        return None, None
    try:
        found, rows = read_prices(text)
    except (KeyError, IndexError, ValueError) as e:
        raise net.Unavailable("NSE sent a price file StockBot cannot read", 200) from e
    if len(rows) < MIN_STOCKS:
        raise net.Unavailable("NSE sent an incomplete price file", 200)
    return found, rows


def _index_file(day: date) -> pd.DataFrame | None:
    text = _file(INDEX_URL.format(day))
    if text is None:
        return None
    try:
        found, rows = read_indexes(text)
    except (KeyError, IndexError, ValueError) as e:
        raise net.Unavailable("NSE sent an index file StockBot cannot read", 200) from e
    return rows if found == day else None


def _file(url: str) -> str | None:
    """The text of one file. None means NSE has no such file."""
    r = net.get(url, waits=_WAITS)
    if r.status_code == 404:
        return None
    if r.status_code != 200:
        raise net.Unavailable(f"NSE answered {r.status_code}", r.status_code)
    return r.text


# ── splits, bonuses, demergers, rights issues, dividends ─────────────────────
_OTHER = (("bonus", "Owners were given bonus preference shares or debentures, not ordinary shares"),
          ("reduction", "The company reduced its share capital"),
          ("arr?angement|amalgamation|reconstruction|spli?t", "The company was reorganised"))


def read_action(row: dict) -> list[dict]:
    """Turn NSE's one-line wording into facts. One line can hold two of them.

    ``factor`` is the number to divide older prices by: 2.0 after a 1:1 bonus.
    It is None when the wording does not say (demergers, rights issues), and
    ``core/prices.py`` works those out from the prices themselves. A dividend also
    has its ``amount`` in rupees a share.
    """
    try:
        ex_date = datetime.strptime(str(row.get("exDate")).strip(), "%d-%b-%Y").date().isoformat()
    except ValueError:
        return []
    said = " ".join(str(row.get("subject") or "").split())
    low = said.lower()
    found: list[dict] = []

    def add(kind: str, text: str, factor: float | None = 1.0, **more) -> None:
        found.append({"symbol": paths.bare(row.get("symbol", "")), "ex_date": ex_date,
                      "kind": kind, "text": text, "factor": factor, "nse_text": said, **more})

    # "Bonus" preference shares and debentures are paid out like a dividend. They
    # do not change how many shares there are.
    not_shares = re.search(r"ncrps|debenture|preference|warrant|\bnc?cd|\bc?ccps|\bdvr\b", low)
    bonus = re.search(r"\bbonus\b.*?(\d+)\s*:\s*(\d+)", low)
    if bonus and not not_shares and int(bonus[2]):
        new, held = int(bonus[1]), int(bonus[2])
        add("bonus", f"Bonus: {new} free {_shares(new)} for every {held} held", (new + held) / held)

    # A capital reduction also says "from Rs 10 to Re 1" but leaves the number of
    # shares alone, so the word for a split has to be there.
    value = re.search(r"\bfro?m\s*r[es]\.?\s*(\d*\.?\d+).*?\bto\s*r[es]\.?\s*(\d*\.?\d+)", low)
    if value and re.search(r"spli?t|sub-? ?division|consolidat", low):
        old, now = Fraction(value[1]), Fraction(value[2])
        if old > 0 and now > 0 and old != now:
            after, before = (old / now).as_integer_ratio()
            add("split", f"{'Share split' if after > before else 'Shares combined'}: "
                         f"every {before} {_shares(before)} became {after}", after / before)

    if re.search(r"\bde-? ?merger", low):
        add("demerger", "Part of the business became a separate company (demerger)", None)

    if re.search(r"\brights?\b", low):
        ratio = re.search(r"(\d+)\s*:\s*(\d+(?:\.\d+)?)", low)
        premium = re.search(r"\bpre?m\w*\s*(?:of\s*)?(?:r[es]\.?)?\s*(\d*\.?\d+)", low)
        face = _number(row.get("faceVal"))
        if ratio and float(ratio[2]) and not not_shares:
            new, held = int(ratio[1]), float(ratio[2])
            price = face + float(premium[1]) if premium and face is not None else None
            add("rights", f"Rights issue: owners could buy {new} new {_shares(new)} for every {held:g} held"
                          + (f", at ₹{price:g} each" if price else ""), None,
                new=new, held=held, price=price)
        else:
            add("rights", "Rights issue: owners were offered new securities", None)

    if re.search(r"\w*div\w*d\b", low):
        # Next to a split or a rights issue the rupee amounts could belong to either.
        amounts = [] if found else re.findall(r"(?:\br[es]\.?|-)\s*(\d*\.?\d+)", low)
        paid = round(sum(map(float, amounts)), 4) or None
        add("dividend", f"Dividend: ₹{paid:g} a share" if paid else "Dividend", amount=paid)
    elif re.search(r"\bbuy\s*-? ?back", low):
        add("buyback", "The company offered to buy back some of its own shares")
    elif not found and (text := next((t for words, t in _OTHER if re.search(words, low)), None)):
        add("other", text)
    return found


def _update_actions(days: int, last_price_day: date | None, stop=None) -> None:
    """Refresh actions.json. Raises ``net.Unavailable`` when NSE does not answer."""
    path = paths.market("actions.json")
    saved = paths.read_json(path, {})
    today = paths.today_ist()
    checked = saved.get("checked_at")
    age = paths.age_hours(checked)
    if age is None or age >= 12 or checked[:10] < (last_price_day or today).isoformat():
        since = date.fromisoformat(checked[:10]) - timedelta(days=15) if checked else today - timedelta(days=days)
        saved = _merge_actions(saved, since, today + timedelta(days=ACTIONS_AHEAD), everything=True)
        saved["checked_at"] = paths.stamp()
        paths.write_json(path, saved)

    # Older years are read once. Failing there only matters for old purchases.
    oldest = today - timedelta(days=ACTION_YEARS * 365)
    with contextlib.suppress(net.Unavailable):
        while (reached := date.fromisoformat(saved["from"])) > oldest and not (stop and stop.is_set()):
            saved = _merge_actions(saved, max(oldest, reached - timedelta(days=365)),
                                   reached - timedelta(days=1), everything=False)
            paths.write_json(path, saved)


def _merge_actions(saved: dict, first: date, last: date, everything: bool) -> dict:
    """Ask for one stretch of time and let the answer replace what was saved for it,
    so a date the company moved or cancelled does not linger. Dividends are only
    kept for recent dates."""
    rows = net.nse_json(ACTIONS_URL, params={"index": "equities", "from_date": f"{first:%d-%m-%Y}",
                                             "to_date": f"{last:%d-%m-%Y}"})
    old = saved.get("actions", [])
    lo, hi = first.isoformat(), last.isoformat()
    inside = [a for a in old if lo <= a["ex_date"] <= hi]
    if not isinstance(rows, list) or (inside and not rows):
        raise net.Unavailable("NSE sent an empty list of company actions", 200)
    new = [a for r in rows if r.get("series") in SERIES for a in read_action(r)
           if everything or a["kind"] in ("split", "bonus", "demerger", "rights")]
    keep = [a for a in old if not lo <= a["ex_date"] <= hi]
    return {**saved, "from": min(lo, saved.get("from", lo)),
            "actions": sorted(keep + new, key=lambda a: (a["ex_date"], a["symbol"]))}


# ── the index fund ───────────────────────────────────────────────────────────
def _update_fund(last_price_day: date | None) -> None:
    """Refresh fund.json. mfapi.in gives the whole history in one answer. AMFI's own
    site is the fallback and gives up to 90 days."""
    path = paths.market("fund.json")
    saved = paths.read_json(path, {})
    nav = dict(saved.get("nav", {}))
    newest = max(nav, default="")
    age = paths.age_hours(saved.get("checked_at"))
    if (age is not None and age < 6) or (last_price_day and newest >= last_price_day.isoformat()):
        return
    try:
        nav |= _fund_from_mfapi()
    except (net.Unavailable, KeyError, TypeError, ValueError):
        nav |= _fund_from_amfi(newest)
    paths.write_json(path, {"code": FUND_CODE, "name": "UTI Nifty 50 Index Fund, direct plan, growth",
                            "checked_at": paths.stamp(), "nav": dict(sorted(nav.items()))})


def _fund_from_mfapi() -> dict[str, float]:
    r = net.get(FUND_URL, waits=(2,))
    if r.status_code != 200:
        raise net.Unavailable(f"mfapi answered {r.status_code}", r.status_code)
    body = r.json()
    if int(body["meta"]["scheme_code"]) != FUND_CODE:
        raise ValueError("mfapi sent another fund")
    return {datetime.strptime(x["date"], "%d-%m-%Y").date().isoformat(): float(x["nav"])
            for x in body["data"] if float(x["nav"]) > 0}


def _fund_from_amfi(newest: str) -> dict[str, float]:
    """The official price list, one line per fund and day:
    ``120716;UTI Nifty 50 Index Fund;Direct Plan;Growth;INF789F01XA0;;182.4576;15-Dec-2026``"""
    today = paths.today_ist()
    first = today - timedelta(days=89)
    if newest:
        first = max(first, date.fromisoformat(newest))
    r = net.get(AMFI_URL, params={"mf": AMFI_UTI, "frmdt": f"{first:%d-%b-%Y}",
                                  "todt": f"{today:%d-%b-%Y}"}, waits=(2,), timeout=30)
    lines = re.findall(rf"^{FUND_CODE};.*;([\d.]+);(\d\d-[A-Z][a-z][a-z]-\d{{4}})\s*$", r.text, re.M)
    if not lines:
        raise net.Unavailable("AMFI sent no price for the index fund", r.status_code)
    return {datetime.strptime(day, "%d-%b-%Y").date().isoformat(): float(nav) for nav, day in lines}


# ── small helpers ────────────────────────────────────────────────────────────
def _closed_file() -> str:
    return paths.market("prices", "closed.json")


def _merge(path: str, rows: pd.DataFrame, schema: pa.Schema) -> None:
    """Add days to a saved file, replacing days it already has, in one safe step."""
    old = read_table(path)
    if old is not None:
        old = old.to_pandas()
        rows = pd.concat([old[~old["date"].isin(set(rows["date"]))], rows])
    rows = rows.sort_values(["date", rows.columns[1]], kind="stable")
    table = pa.Table.from_pandas(rows, schema=schema, preserve_index=False).replace_schema_metadata()
    folder = os.path.dirname(path)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", suffix=".parquet", dir=folder)
    os.close(fd)
    try:
        pq.write_table(table, tmp, compression="zstd", write_page_checksum=True)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def _between(a: date, b: date) -> list[date]:
    """Every calendar day after ``a`` and before ``b``."""
    return [a + timedelta(days=n) for n in range(1, (b - a).days)]


def _number(text) -> float | None:
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def _shares(n: int) -> str:
    return "share" if n == 1 else "shares"


def _say(day: date) -> str:
    return f"{day.day} {day:%b %Y}"
