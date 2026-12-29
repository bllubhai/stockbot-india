"""
Everything StockBot asks Yahoo Finance, in as few requests as possible.

The old scan made about four requests per company, so Yahoo blocked it after
roughly 1,400 of them. ``summary()`` gets the same numbers in one, and
``quotes()`` gets live prices for a hundred companies in one.

All calls share one speed limit. When Yahoo says "too many requests", every
thread waits, not only the one that was told.
"""

from __future__ import annotations

import logging
import threading
import time

from core.net import Blocked, Unavailable, wait_turn
from core.paths import bare, yahoo

logging.getLogger("yfinance").setLevel(logging.CRITICAL)

_HOST = "yahoo"
GAP = 0.22                                 # about 4 to 5 requests a second
_PAUSES = (20, 45, 90)                     # waits after "too many requests"
_MODULES = "financialData,defaultKeyStatistics,summaryDetail,assetProfile,price"

_pause_lock = threading.Lock()
_paused_until = 0.0


def _wait_if_paused(stop=None) -> None:
    while True:
        left = _paused_until - time.monotonic()
        if left <= 0:
            return
        if stop is not None and stop.is_set():
            raise Unavailable("stopped")
        time.sleep(min(left, 0.5))


def _pause_everyone(seconds: float) -> None:
    global _paused_until
    with _pause_lock:
        _paused_until = max(_paused_until, time.monotonic() + seconds)


def _get(url: str, params: dict, *, timeout: float = 20, stop=None, pauses=_PAUSES):
    from yfinance.data import YfData
    from yfinance.exceptions import YFRateLimitError

    failures = 0
    for attempt in range(len(pauses) + 1):
        _wait_if_paused(stop)
        wait_turn(_HOST, GAP)
        try:
            r = YfData().get(url, params=params, timeout=timeout)
            if r.status_code == 429:
                raise YFRateLimitError()
            if r.status_code in (500, 502, 503, 504):
                raise ConnectionError(f"Yahoo answered {r.status_code}")
            return r
        except YFRateLimitError as e:
            if attempt >= len(pauses):
                raise Blocked("Yahoo is limiting us (too many requests)", 429) from e
            _pause_everyone(pauses[attempt])
        except Unavailable:
            raise
        except Exception as e:             # curl_cffi raises its own error types
            failures += 1
            if failures > 2:
                raise Unavailable(f"Yahoo could not be reached ({type(e).__name__})") from e
            time.sleep(1.5 * failures)
    raise Unavailable("Yahoo could not be reached")


def _value(v):
    """Yahoo sometimes wraps numbers as {'raw': 1.2, 'fmt': '1.20'}."""
    if isinstance(v, dict):
        return v.get("raw")
    return v


def summary(symbol: str, *, stop=None, pauses=_PAUSES) -> dict:
    """All the facts Yahoo has about one company, as one flat dict.

    ``{}`` means Yahoo knows no such company. Being blocked raises ``Blocked``,
    so an empty answer can be trusted and saved.
    """
    name = yahoo(symbol)
    r = _get(f"https://query2.finance.yahoo.com/v10/finance/quoteSummary/{name}",
             {"modules": _MODULES, "corsDomain": "finance.yahoo.com",
              "formatted": "false", "symbol": name}, stop=stop, pauses=pauses)
    if r.status_code == 404:
        return {}
    if r.status_code != 200:
        raise Unavailable(f"Yahoo answered {r.status_code}", r.status_code)
    try:
        body = r.json()["quoteSummary"]
    except (ValueError, KeyError, TypeError) as e:
        raise Unavailable("Yahoo sent an unreadable answer") from e
    result = (body.get("result") or [None])[0]
    if not result:
        return {}
    flat: dict = {}
    for module in ("price", "summaryDetail", "assetProfile", "defaultKeyStatistics", "financialData"):
        for key, v in (result.get(module) or {}).items():
            v = _value(v)
            if v is not None and v != {} and not isinstance(v, (list, dict)):
                flat[key] = v
    return flat


def quotes(symbols, *, stop=None, pauses=(5,), timeout: float = 20) -> dict[str, dict]:
    """Live prices, a hundred companies per request. Unknown ones are left out."""
    names = [yahoo(s) if not s.startswith("^") else s for s in symbols]
    out: dict[str, dict] = {}
    for i in range(0, len(names), 100):
        r = _get("https://query1.finance.yahoo.com/v7/finance/quote",
                 {"symbols": ",".join(names[i:i + 100]), "formatted": "false"},
                 timeout=timeout, stop=stop, pauses=pauses)
        if r.status_code != 200:
            raise Unavailable(f"Yahoo answered {r.status_code}", r.status_code)
        try:
            rows = r.json()["quoteResponse"]["result"]
        except (ValueError, KeyError, TypeError) as e:
            raise Unavailable("Yahoo sent an unreadable answer") from e
        for row in rows:
            sym = row.get("symbol", "")
            out[sym if sym.startswith("^") else bare(sym)] = {k: _value(v) for k, v in row.items()}
    return out


# Yahoo sends some yearly series empty for Indian companies and puts the numbers in a twin.
_TWINS = {"TotalRevenue": "OperatingRevenue", "EBITDA": "NormalizedEBITDA"}


def yearly(symbol: str, kinds, *, stop=None, pauses=_PAUSES) -> dict[str, dict]:
    """Several years of accounts: ``{'TotalRevenue': {'2026-03-31': 1.2e12, ...}}``.

    ``['currency']`` names the money each year is written in (``{'2026-03-31': 'INR'}``),
    because a few Indian companies report in dollars. ``{}`` means there are no accounts.
    """
    name = yahoo(symbol)
    asked = dict.fromkeys([*kinds, *(_TWINS[k] for k in kinds if k in _TWINS)])
    r = _get(f"https://query2.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/{name}",
             {"symbol": name, "type": ",".join(f"annual{k}" for k in asked),
              "period1": 1420070400, "period2": int(time.time())}, stop=stop, pauses=pauses)
    if r.status_code == 404:
        return {}
    if r.status_code != 200:
        raise Unavailable(f"Yahoo answered {r.status_code}", r.status_code)
    try:
        series = r.json()["timeseries"]["result"] or []
    except (ValueError, KeyError, TypeError) as e:
        raise Unavailable("Yahoo sent an unreadable answer") from e
    found: dict[str, dict] = {}
    currency: dict[str, str] = {}
    for item in series:
        for kind in asked:
            for point in item.get(f"annual{kind}") or []:
                v = _value((point or {}).get("reportedValue"))
                if v is not None:
                    found.setdefault(kind, {})[point["asOfDate"]] = float(v)
                    currency.setdefault(point["asOfDate"], point.get("currencyCode") or "INR")
    out = {}
    for kind in kinds:
        years = found.get(_TWINS.get(kind), {}) | found.get(kind, {})
        if years:
            out[kind] = years
    return out | {"currency": currency} if out else {}
