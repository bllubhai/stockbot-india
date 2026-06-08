"""
NSE Stock Loader — fetches complete NSE equity list from NSE archives.
Falls back to static Nifty 500 watchlist if the download fails.
"""

import requests
import pandas as pd
import io
import time
import os
import json
from datetime import datetime, timedelta

CACHE_FILE = os.path.join(os.path.dirname(__file__), "..", "data", "nse_all_stocks.json")
NIFTY500_CACHE = os.path.join(os.path.dirname(__file__), "..", "data", "nifty500.json")
CACHE_HOURS = 24  # refresh list once per day


def _load_cache():
    try:
        if not os.path.exists(CACHE_FILE):
            return None, None
        with open(CACHE_FILE) as f:
            data = json.load(f)
        saved_at = datetime.fromisoformat(data["saved_at"])
        if datetime.now() - saved_at < timedelta(hours=CACHE_HOURS):
            return data["watchlist"], saved_at
    except Exception:
        pass
    return None, None


def _save_cache(watchlist: dict):
    try:
        os.makedirs(os.path.dirname(CACHE_FILE), exist_ok=True)
        with open(CACHE_FILE, "w") as f:
            json.dump({"saved_at": datetime.now().isoformat(), "watchlist": watchlist}, f)
    except Exception:
        pass


def fetch_all_nse_stocks(fallback_watchlist=None, verbose=True) -> dict:
    """
    Returns {"TICKER.NS": "Company Name"} for all NSE-listed equities.

    Strategy:
      1. Check 24-hour local cache
      2. Fetch NSE equity CSV (requires a session cookie from homepage)
      3. Fall back to static watchlist on any failure
    """
    # 1. Check cache
    cached, saved_at = _load_cache()
    if cached:
        if verbose:
            print(f"  [NSE Loader] Using cached stock list ({len(cached)} stocks, "
                  f"last refreshed {saved_at.strftime('%d %b %H:%M')})")
        return cached

    if verbose:
        print("  [NSE Loader] Fetching complete NSE equity list from NSE archives...")

    session = requests.Session()
    headers_browser = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/124.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "en-US,en;q=0.9",
    }

    try:
        # Seed session cookies from NSE homepage
        session.get(
            "https://www.nseindia.com",
            headers={**headers_browser, "Accept": "text/html,application/xhtml+xml,*/*;q=0.8"},
            timeout=12,
        )
        time.sleep(1.5)

        # Download the equity master CSV
        resp = session.get(
            "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv",
            headers={
                **headers_browser,
                "Accept": "text/csv,*/*",
                "Referer": "https://www.nseindia.com/market-data/securities-available-for-trading",
            },
            timeout=20,
        )
        resp.raise_for_status()

        df = pd.read_csv(io.StringIO(resp.text))
        df.columns = df.columns.str.strip()  # NSE CSV has leading spaces in headers
        # Keep only regular equity series
        eq = df[df["SERIES"].str.strip() == "EQ"]

        watchlist = {}
        for _, row in eq.iterrows():
            sym  = str(row.get("SYMBOL", "")).strip()
            name = str(row.get("NAME OF COMPANY", sym)).strip()[:40]
            if sym and sym.lower() != "nan":
                watchlist[f"{sym}.NS"] = name

        if len(watchlist) < 100:
            raise ValueError(f"Suspiciously small list: {len(watchlist)} stocks")

        _save_cache(watchlist)
        if verbose:
            print(f"  [NSE Loader] Downloaded {len(watchlist)} NSE equity stocks.")
        return watchlist

    except Exception as e:
        if verbose:
            print(f"  [NSE Loader] Download failed ({e}). Using static Nifty 500 fallback.")
        if fallback_watchlist:
            return fallback_watchlist
        return {}


def fetch_nifty500(fallback_watchlist=None, verbose=True) -> dict:
    """
    Returns {"TICKER.NS": "Company Name"} for the official NSE Nifty 500 index.

    Uses NSE's published Nifty 500 constituents CSV — always exactly 500 stocks.
    Falls back to the static watchlist if the download fails.
    """
    # Cache check
    try:
        if os.path.exists(NIFTY500_CACHE):
            with open(NIFTY500_CACHE) as f:
                data = json.load(f)
            saved_at = datetime.fromisoformat(data["saved_at"])
            if datetime.now() - saved_at < timedelta(hours=CACHE_HOURS):
                if verbose:
                    print(f"  [NSE Loader] Using cached Nifty 500 ({len(data['watchlist'])} stocks).")
                return data["watchlist"]
    except Exception:
        pass

    if verbose:
        print("  [NSE Loader] Fetching official NSE Nifty 500 list...")

    try:
        resp = requests.get(
            "https://nsearchives.nseindia.com/content/indices/ind_nifty500list.csv",
            headers={
                "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                              "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
                "Accept": "text/csv,*/*",
            },
            timeout=20,
        )
        resp.raise_for_status()

        df = pd.read_csv(io.StringIO(resp.text))
        df.columns = df.columns.str.strip()

        watchlist = {}
        for _, row in df.iterrows():
            sym  = str(row.get("Symbol", "")).strip()
            name = str(row.get("Company Name", sym)).strip()[:40]
            if sym and sym.lower() != "nan":
                watchlist[f"{sym}.NS"] = name

        if len(watchlist) < 400:
            raise ValueError(f"Suspiciously small list: {len(watchlist)} stocks")

        try:
            os.makedirs(os.path.dirname(NIFTY500_CACHE), exist_ok=True)
            with open(NIFTY500_CACHE, "w") as f:
                json.dump({"saved_at": datetime.now().isoformat(), "watchlist": watchlist}, f)
        except Exception:
            pass

        if verbose:
            print(f"  [NSE Loader] Downloaded Nifty 500 — {len(watchlist)} stocks.")
        return watchlist

    except Exception as e:
        if verbose:
            print(f"  [NSE Loader] Nifty 500 download failed ({e}). Using static fallback.")
        if fallback_watchlist:
            return fallback_watchlist
        return {}
