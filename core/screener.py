"""
Screener.in fallback fetcher (Phase 2).

When yfinance returns sparse fundamentals (small/mid caps especially), scrape
Screener.in's company page to fill the gaps. Returns a dict keyed to match
yfinance .info field names so the analyzer's _get(info, key) lookups work
without changes.

v2 scope — parses 4 sections of the company page:

    #top-ratios       → marketCap, currentPrice, trailingPE, returnOnEquity,
                        priceToBook (derived), dividendYield
    #profit-loss      → revenueGrowth, earningsGrowth, profitMargins,
                        and Operating Profit (used to derive enterpriseToEbitda)
    #balance-sheet    → debtToEquity (Borrowings / (Equity Capital + Reserves))
    #cash-flow        → freeCashflow (direct row)

Derived:
    enterpriseToEbitda ≈ (marketCap + Borrowings) / Operating Profit
        EV is approximated as Mkt Cap + Borrowings (cash is bucketed inside
        Screener's "Other Assets" and not exposed in static HTML — close
        enough for a fallback when yfinance has nothing).
        On Indian P&L, "Operating Profit" = Sales − Expenses, i.e. it is
        pre-D&A and pre-interest — that matches EBITDA.

NOT covered (would need a second AJAX call per stock — not worth it):
    currentRatio  (current assets/liabilities are bucketed inside
                   "Other Assets +" / "Other Liabilities +", expanded only
                   on click via Company.showSchedule)
    grossMargins  (Screener doesn't report COGS separately on Indian P&L)

Cached at data/screener_cache.json with 24h TTL. Per-process fetch budget caps
total Screener calls. Any HTTP/parse failure returns {} silently — yfinance
data is unaffected.

Cache schema is versioned via SCHEMA_VERSION; bumping it transparently
invalidates older entries on read.
"""

from __future__ import annotations

import json
import os
import re
import threading
from datetime import datetime, timedelta

import requests
from bs4 import BeautifulSoup

_CACHE_PATH      = "data/screener_cache.json"
_CACHE_TTL_HOURS = 24
_FETCH_BUDGET    = 600   # per-process cap; full Nifty 500 with margin
SCHEMA_VERSION   = 2     # bump when field set changes; older entries are ignored
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    )
}

_cache: dict | None = None
_fetches_this_run = 0
# Guards _cache mutation + the _fetches_this_run counter so the Screener
# fallback is safe to call from multiple scan threads (Phase 2 parallel scan).
_screener_lock = threading.Lock()


# ── Cache helpers ─────────────────────────────────────────────────────────────
def _load_cache() -> dict:
    global _cache
    if _cache is not None:
        return _cache
    if not os.path.exists(_CACHE_PATH):
        _cache = {}
        return _cache
    try:
        with open(_CACHE_PATH, "r") as f:
            _cache = json.load(f)
    except (OSError, json.JSONDecodeError):
        _cache = {}
    return _cache


def _save_cache(cache: dict) -> None:
    try:
        os.makedirs(os.path.dirname(_CACHE_PATH) or ".", exist_ok=True)
        tmp = _CACHE_PATH + ".tmp"
        with open(tmp, "w") as f:
            json.dump(cache, f)
        os.replace(tmp, _CACHE_PATH)
    except OSError:
        pass  # cache write failure must not crash a scan


# ── Parsing helpers ───────────────────────────────────────────────────────────
def _parse_number(text: str) -> float | None:
    """'24.0' or '9.25 %' or '₹ 668' or '-1,234' → 24.0 / 9.25 / 668.0 / -1234.0"""
    if not text:
        return None
    m = re.search(r"-?[\d,]+\.?\d*", text)
    if not m:
        return None
    try:
        return float(m.group(0).replace(",", ""))
    except ValueError:
        return None


def _parse_money_cr(text: str) -> float | None:
    """'₹ 19,36,235 Cr.' → 1.936e13 (rupees). 1 crore = 10^7."""
    n = _parse_number(text)
    return n * 1e7 if n is not None else None


def _row_values(tr) -> tuple[str, list[float | None]]:
    """Return (row_label, [parsed values per column])."""
    cells = tr.find_all(["td", "th"])
    if not cells:
        return "", []
    label = cells[0].get_text(" ", strip=True)
    values = [_parse_number(c.get_text(" ", strip=True)) for c in cells[1:]]
    return label, values


def _find_row(table, *needles: str) -> list[float | None]:
    """Find first <tr> whose first cell text contains ALL needles (case-insensitive).
    Returns the row's numeric values, or [] if not found."""
    body = table.find("tbody")
    if not body:
        return []
    needles_lc = [n.lower() for n in needles]
    for tr in body.find_all("tr"):
        cells = tr.find_all(["td", "th"])
        if not cells:
            continue
        label = cells[0].get_text(" ", strip=True).lower()
        if all(n in label for n in needles_lc):
            _, values = _row_values(tr)
            return values
    return []


def _last_two(values: list[float | None]) -> tuple[float | None, float | None]:
    """Return (latest, previous) — the two most recent non-None numeric values
    from the right of the series. Used for YoY growth derivations."""
    clean = [v for v in values if v is not None]
    if len(clean) >= 2:
        return clean[-1], clean[-2]
    if len(clean) == 1:
        return clean[-1], None
    return None, None


# ── Section parsers ───────────────────────────────────────────────────────────
def _parse_top_ratios(soup: BeautifulSoup) -> dict:
    """Extract from #top-ratios; return dict keyed to yfinance field names."""
    out: dict = {}
    book_value: float | None = None

    for li in soup.select("#top-ratios li"):
        label_el = li.select_one(".name")
        if not label_el:
            continue
        label = label_el.get_text(strip=True).lower()
        raw_full  = li.get_text(" ", strip=True)
        raw_value = raw_full.replace(label_el.get_text(strip=True), "", 1).strip()

        if "market cap" in label:
            v = _parse_money_cr(raw_value)
            if v: out["marketCap"] = v
        elif "current price" in label:
            v = _parse_number(raw_value)
            if v: out["currentPrice"] = v
        elif label == "stock p/e":
            v = _parse_number(raw_value)
            if v and v > 0: out["trailingPE"] = v
        elif "book value" in label:
            v = _parse_number(raw_value)
            if v and v > 0: book_value = v
        elif "dividend yield" in label:
            v = _parse_number(raw_value)
            if v is not None: out["dividendYield"] = v / 100  # percent → fraction
        elif label == "roe":
            v = _parse_number(raw_value)
            if v is not None: out["returnOnEquity"] = v / 100  # percent → fraction

    cp = out.get("currentPrice")
    if book_value and cp:
        out["priceToBook"] = round(cp / book_value, 2)

    return out


def _parse_profit_loss(soup: BeautifulSoup) -> dict:
    """From #profit-loss, derive revenueGrowth, earningsGrowth, profitMargins.
    Also returns a hidden '_operatingProfit' key (in crores, latest year) used
    later to compute enterpriseToEbitda — not a yfinance field itself."""
    out: dict = {}
    sec = soup.find(id="profit-loss")
    if not sec:
        return out
    table = sec.find("table")
    if not table:
        return out

    sales      = _find_row(table, "sales")     or _find_row(table, "revenue")
    net_profit = _find_row(table, "net profit")
    op_profit  = _find_row(table, "operating profit")

    # Revenue growth — latest vs previous full year
    s_now, s_prev = _last_two(sales)
    if s_now is not None and s_prev not in (None, 0):
        out["revenueGrowth"] = round((s_now - s_prev) / abs(s_prev), 4)

    # Earnings growth
    e_now, e_prev = _last_two(net_profit)
    if e_now is not None and e_prev not in (None, 0):
        out["earningsGrowth"] = round((e_now - e_prev) / abs(e_prev), 4)

    # Profit margin — Net Profit / Sales (latest year)
    if s_now and e_now is not None and s_now != 0:
        out["profitMargins"] = round(e_now / s_now, 4)

    # Operating Profit (latest, crores) — stashed for EV/EBITDA derivation
    op_now, _ = _last_two(op_profit)
    if op_now is not None and op_now > 0:
        out["_operatingProfit"] = op_now  # crores; consumer must convert

    return out


def _parse_balance_sheet(soup: BeautifulSoup) -> dict:
    """From #balance-sheet, derive debtToEquity. Also returns hidden
    '_borrowings' (crores, latest year) for EV/EBITDA derivation."""
    out: dict = {}
    sec = soup.find(id="balance-sheet")
    if not sec:
        return out
    table = sec.find("table")
    if not table:
        return out

    borrowings = _find_row(table, "borrowings")
    equity_cap = _find_row(table, "equity capital")
    reserves   = _find_row(table, "reserves")

    b_now, _ = _last_two(borrowings)
    ec_now, _ = _last_two(equity_cap)
    r_now, _ = _last_two(reserves)

    # yfinance returns debtToEquity as a percentage (e.g. 47.3 means 47.3%).
    equity = (ec_now or 0) + (r_now or 0)
    if b_now is not None and equity > 0:
        out["debtToEquity"] = round((b_now / equity) * 100, 2)

    if b_now is not None and b_now >= 0:
        out["_borrowings"] = b_now  # crores

    return out


def _parse_cash_flow(soup: BeautifulSoup) -> dict:
    """From #cash-flow, pull the Free Cash Flow row directly. Screener
    computes FCF as 'Cash from Operating Activity − Capex' and reports
    it as its own row, so no derivation needed."""
    out: dict = {}
    sec = soup.find(id="cash-flow")
    if not sec:
        return out
    table = sec.find("table")
    if not table:
        return out

    fcf_row = _find_row(table, "free cash flow")
    fcf_now, _ = _last_two(fcf_row)
    if fcf_now is not None:
        out["freeCashflow"] = fcf_now * 1e7  # crores → rupees (yfinance unit)

    return out


def _derive_ev_ebitda(out: dict) -> None:
    """Compute enterpriseToEbitda from already-parsed pieces. Mutates out.

    EV ≈ marketCap + Borrowings (cash subtraction unavailable from static HTML).
    EBITDA ≈ Operating Profit on Indian P&L (pre-D&A, pre-interest).
    """
    market_cap = out.get("marketCap")              # rupees
    borrow_cr  = out.pop("_borrowings", None)      # crores
    op_cr      = out.pop("_operatingProfit", None) # crores

    if not market_cap or op_cr is None or op_cr <= 0:
        return
    borrow_rs = (borrow_cr or 0) * 1e7
    ebitda_rs = op_cr * 1e7
    ev_rs     = market_cap + borrow_rs
    out["enterpriseToEbitda"] = round(ev_rs / ebitda_rs, 2)


# ── Public API ────────────────────────────────────────────────────────────────
def fetch_screener_data(ticker: str) -> dict:
    """Fetch Screener.in fundamentals for a ticker.

    Returns a dict keyed to match yfinance info field names. Empty dict on
    any failure (network, parse, budget exhausted). Cached for 24h.
    """
    global _fetches_this_run

    symbol = ticker.replace(".NS", "").upper()
    # Cache check + budget reservation under the lock; the HTTP fetch runs
    # outside it so parallel scan threads don't serialize on the network.
    with _screener_lock:
        cache  = _load_cache()
        cached = cache.get(symbol)
        if cached and cached.get("schema") == SCHEMA_VERSION:
            try:
                fetched = datetime.fromisoformat(cached["fetched_at"])
                if datetime.now() - fetched < timedelta(hours=_CACHE_TTL_HOURS):
                    return dict(cached.get("fields", {}))
            except (KeyError, ValueError, TypeError):
                pass  # malformed cache entry — refetch

        if _fetches_this_run >= _FETCH_BUDGET:
            return {}
        _fetches_this_run += 1  # reserve the slot before releasing the lock

    url = f"https://www.screener.in/company/{symbol}/consolidated/"
    try:
        resp = requests.get(url, headers=_HEADERS, timeout=10)
    except Exception:
        return {}

    if resp.status_code != 200:
        # Cache the empty result so we don't retry every scan for delisted tickers
        with _screener_lock:
            cache[symbol] = {
                "schema":     SCHEMA_VERSION,
                "fetched_at": datetime.now().isoformat(timespec="seconds"),
                "fields":     {},
            }
            _save_cache(cache)
        return {}

    try:
        soup = BeautifulSoup(resp.content, "html.parser")
        fields: dict = {}
        fields.update(_parse_top_ratios(soup))
        fields.update(_parse_profit_loss(soup))
        fields.update(_parse_balance_sheet(soup))
        fields.update(_parse_cash_flow(soup))
        _derive_ev_ebitda(fields)
    except Exception:
        fields = {}

    with _screener_lock:
        cache[symbol] = {
            "schema":     SCHEMA_VERSION,
            "fetched_at": datetime.now().isoformat(timespec="seconds"),
            "fields":     fields,
        }
        _save_cache(cache)
    return fields
