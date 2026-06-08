"""
NSE corporate announcements overlay (Phase 2).
================================================================================

Board outcomes, order wins, buybacks, dividends, promoter pledging, resignations,
insolvency filings — these come straight from the issuer via NSE and are a
stronger, earlier signal than third-party news. This module folds them into the
score as a small, bounded tilt and surfaces the headlines in the BUY/SELL cards.

**Design — one bulk fetch, match many (mirrors the static-RSS approach):**
Querying NSE per-symbol for a 500-stock scan would mean 500 calls and a fast ban.
Instead we make ONE call to NSE's corporate-announcements API for a trailing
`_WINDOW_DAYS` window (a 7-day window returns ~3k records across ~1.4k symbols),
build an in-memory ``{symbol: [records]}`` map once, and every ticker looks
itself up locally. The bulk payload is disk-cached (`data/announcements_cache.json`,
6h TTL) so repeat scans don't re-hit NSE.

**Scoring is deliberately sparse.** Only *material* categories move the score —
order wins, buybacks, bonuses, fund-raising, pledging, resignations, rating
actions, insolvency/default. Routine filings (con-call transcripts, newspaper
copies, investor-meet intimations, SEBI-takeover disclosures) score 0, so the
vast majority of stocks get no tilt and the overlay only speaks when something
real happened. Capped at ±`_SCORE_CAP` so it can't dominate.

**Failure is silent.** NSE blocks aggressively (datacenter IPs, cookie expiry).
Any failure on the bulk fetch leaves the store empty → every lookup returns
(0, []). The scan is unaffected; stocks just don't get an announcement tilt.

Thread-safe: the bulk fetch happens once behind a lock even under the parallel
scan; lookups are read-only against the built map.
"""

from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timedelta

import requests

_CACHE_PATH    = os.path.join(os.path.dirname(__file__), "..", "data", "announcements_cache.json")
_CACHE_TTL_HRS = 6
_WINDOW_DAYS   = 7
_SCORE_CAP     = 8     # max absolute tilt this overlay can add to a stock's score
_HTTP_TIMEOUT  = 20

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}

# ── Material-event classifier ─────────────────────────────────────────────────
# (substring, points). Matched case-insensitively against category (`desc`) +
# attachment text. First positive and first negative bucket that hits sets the
# per-announcement contribution; magnitudes are intentionally modest.
_POSITIVE = [
    ("bagging/receiving of orders", 4), ("order win", 4), ("awarded", 3),
    ("bags order", 4), ("new order", 3), ("contract", 2),
    ("buyback", 4), ("buy back", 4), ("bonus", 3), ("stock split", 1),
    ("interim dividend", 2), ("final dividend", 1),
    ("fund raising", 1), ("fund-raising", 1), ("qip", 1),
    ("expansion", 2), ("capacity expansion", 3), ("commission", 2),
    ("acquisition", 2), ("record profit", 4), ("preferential issue", 1),
    ("commencement of commercial", 3), ("letter of intent", 3),
]
_NEGATIVE = [
    ("pledge", -4), ("encumbrance", -4), ("creation of charge", -3),
    ("invocation", -5), ("resignation", -3), ("resigns", -3),
    ("default", -5), ("insolvency", -6), ("nclt", -4), ("cirp", -5),
    ("rating downgrade", -4), ("downgrade", -3),
    ("fraud", -6), ("penalty", -3), ("show cause", -2), ("litigation", -2),
    ("qualified opinion", -3), ("reduction of capital", -2),
    ("auditor resignation", -4), ("forensic audit", -5), ("scam", -6),
]

# Categories that are pure noise — never score, never headline.
_IGNORE_CATEGORIES = (
    "copy of newspaper publication", "analysts/institutional investor meet",
    "investor presentation", "general updates", "press release",
    "disclosure under sebi takeover", "trading window", "updates",
)


# ── Module-level lazy store ───────────────────────────────────────────────────
_lock = threading.Lock()
_loaded = False
_by_symbol: dict[str, list[dict]] = {}


def _load_disk_cache() -> list[dict] | None:
    try:
        if not os.path.exists(_CACHE_PATH):
            return None
        with open(_CACHE_PATH) as f:
            blob = json.load(f)
        saved = datetime.fromisoformat(blob["saved_at"])
        if datetime.now() - saved < timedelta(hours=_CACHE_TTL_HRS):
            return blob.get("records", [])
    except Exception:
        pass
    return None


def _save_disk_cache(records: list[dict]) -> None:
    try:
        os.makedirs(os.path.dirname(_CACHE_PATH), exist_ok=True)
        tmp = _CACHE_PATH + ".tmp"
        with open(tmp, "w") as f:
            json.dump({"saved_at": datetime.now().isoformat(), "records": records}, f)
        os.replace(tmp, _CACHE_PATH)
    except OSError:
        pass


def _fetch_bulk() -> list[dict]:
    """One cookie-seeded call to NSE for the trailing window. [] on any failure."""
    session = requests.Session()
    to_d   = datetime.now()
    from_d = to_d - timedelta(days=_WINDOW_DAYS)
    url = (
        "https://www.nseindia.com/api/corporate-announcements"
        f"?index=equities&from_date={from_d.strftime('%d-%m-%Y')}"
        f"&to_date={to_d.strftime('%d-%m-%Y')}"
    )
    try:
        session.get("https://www.nseindia.com",
                    headers={**_HEADERS, "Accept": "text/html,*/*"}, timeout=12)
        time.sleep(1.5)
        resp = session.get(url, headers={
            **_HEADERS, "Accept": "application/json",
            "Referer": "https://www.nseindia.com/companies-listing/corporate-filings-announcements",
        }, timeout=_HTTP_TIMEOUT)
        if resp.status_code != 200:
            return []
        data = resp.json()
        return data if isinstance(data, list) else data.get("data", [])
    except Exception:
        return []


def _ensure_loaded() -> None:
    """Build the {symbol: [records]} map once per process (thread-safe)."""
    global _loaded, _by_symbol
    if _loaded:
        return
    with _lock:
        if _loaded:
            return
        records = _load_disk_cache()
        if records is None:
            records = _fetch_bulk()
            if records:
                _save_disk_cache(records)
        mapping: dict[str, list[dict]] = {}
        for r in records:
            sym = (r.get("symbol") or "").strip().upper()
            if sym:
                mapping.setdefault(sym, []).append(r)
        _by_symbol = mapping
        _loaded = True


def _classify(text: str) -> int:
    pos = next((p for s, p in _POSITIVE if s in text), 0)
    neg = next((p for s, p in _NEGATIVE if s in text), 0)
    return pos + neg  # one may be 0; if both fire, they net


def announcement_sentiment(ticker: str) -> tuple[int, list[str]]:
    """(score, headlines) for one ticker from the trailing announcements window.

    `ticker` may be 'RELIANCE' or 'RELIANCE.NS'. Returns (0, []) when there's no
    material filing or NSE was unreachable.
    """
    _ensure_loaded()
    symbol = ticker.replace(".NS", "").strip().upper()
    recs = _by_symbol.get(symbol)
    if not recs:
        return 0, []

    score = 0
    headlines: list[str] = []
    for r in recs[:12]:
        category = (r.get("desc") or "").strip()
        cat_lc   = category.lower()
        if any(ig in cat_lc for ig in _IGNORE_CATEGORIES):
            continue
        if "share price today" in cat_lc or "stock price for" in cat_lc:
            continue  # NSE price-boilerplate row, not a real filing
        body = (category + " " + (r.get("attchmntText") or "")).lower()
        pts  = _classify(body)
        if pts == 0:
            continue
        score += pts
        date = (r.get("an_dt") or "").split(" ")[0]
        mark = "✅" if pts > 0 else "⚠️"
        # Prefer the clean category label; the raw attachment text often opens
        # with NSE price boilerplate, so don't surface it verbatim.
        label = category[:55] if category else "Material corporate filing"
        headlines.append(f"{mark} {label} [{date}]")

    score = max(-_SCORE_CAP, min(_SCORE_CAP, score))
    return score, headlines[:4]


if __name__ == "__main__":
    # Live smoke test — run: python -m core.nse_announcements
    _ensure_loaded()
    print(f"loaded {len(_by_symbol)} symbols with announcements "
          f"({_WINDOW_DAYS}-day window)")
    hits = 0
    for sym in list(_by_symbol)[:400]:
        s, h = announcement_sentiment(sym)
        if s != 0:
            hits += 1
            if hits <= 12:
                print(f"  {sym:12} {s:+d}  {h[0] if h else ''}")
    print(f"... {hits} of first 400 symbols had a material (non-zero) tilt")
