"""
StockBot India - Core Analysis Engine
Analyzes stocks across 7 factors + news sentiment.

Each scoring function returns:
  (score, reasons, missing_fields, fields_available, fields_total)

missing_fields  — list of field names Yahoo Finance did not provide
fields_available — how many data points we actually got
fields_total     — how many data points this factor tracks in total

The master analyze() rolls these up into a data_confidence % (0-100).
"""

import json
import logging
import os
import threading
from datetime import datetime, timedelta
from urllib.parse import quote

import feedparser
import pandas as pd
import requests
import yfinance as yf

# Suppress yfinance's per-ticker 404/delisted noise — we handle errors ourselves
logging.getLogger("yfinance").setLevel(logging.CRITICAL)

_RSS_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    )
}

# ── Per-company Google News cache (Item 3) ────────────────────────────────────
# Augments the 5 static feeds. Static feeds catch macro/sector context;
# per-company queries catch what the static feeds miss for any specific stock.
_NEWS_CACHE_PATH       = "data/news_cache.json"
_NEWS_CACHE_TTL_HOURS  = 6
_GOOGLE_FETCH_BUDGET   = 600   # per-process safety; full Nifty 500 with margin
# Caps recalibrated when keyword counting → finance-tuned VADER (core/sentiment).
# VADER finds sentiment in far more headlines than the old keyword matcher, so it
# saturated the old ±20/±30 caps constantly (news overlay dominated a ~27-point
# factor sum). Tightened to ±10/±15 to keep news a meaningful *tilt*, not the
# headline driver — roughly the influence envelope the old scorer had in practice.
_GOOGLE_SCORE_CAP      = 10    # leaves ±5 headroom for static feeds inside ±15
_NEWS_COMBINED_CAP     = 15    # combined static + Google overlay on the score

_news_cache: dict | None = None
_google_fetches_this_run = 0
# Guards _news_cache mutation + the _google_fetches_this_run counter so the
# news layer is safe to call from multiple scan threads (Phase 2 parallel scan).
_news_lock = threading.Lock()

from watchlist_500 import WATCHLIST
from core.screener import fetch_screener_data
from core.technical_analysis import analyze_chart
from core.sentiment import score_text
from core.dcf import dcf_fair_value
from core.nse_announcements import announcement_sentiment

# ── RSS news sources (free, no API key) ───────────────────────────────────────
NEWS_FEEDS = [
    "https://economictimes.indiatimes.com/markets/rssfeeds/1977021501.cms",
    "https://www.moneycontrol.com/rss/buzzingstocks.xml",
    "https://feeds.feedburner.com/ndtvprofit-latest",
    "https://www.business-standard.com/rss/markets-106.rss",
    "https://www.livemint.com/rss/markets",          # replaced dead Reuters feed
]

# News sentiment is scored by core/sentiment.score_text() — a finance-tuned
# VADER layer (Phase 2). It replaced the flat POSITIVE_WORDS / NEGATIVE_WORDS
# keyword counts, which scored "debt" negative even inside "debt reduction".

# ── Helper ─────────────────────────────────────────────────────────────────────

def _get(info: dict, key: str):
    """Return None if key missing OR value is 0-equivalent from Yahoo (nan, None)."""
    v = info.get(key)
    if v is None:
        return None
    try:
        f = float(v)
        # yfinance sometimes returns 0.0 for genuinely unavailable fields
        # We can't always distinguish "real 0" from "missing", so we treat
        # explicit None/NaN as missing; 0.0 we pass through and score normally.
        import math
        if math.isnan(f):
            return None
        return f
    except (TypeError, ValueError):
        return str(v) if v else None


# ══════════════════════════════════════════════════════════════════════════════
# FACTOR 1 — Company Fundamentals   (4 tracked fields; banks/NBFCs track 3 — FCF N/A)
# ══════════════════════════════════════════════════════════════════════════════
def score_fundamentals(info: dict):
    score = 0; reasons = []; missing = []; have = 0; total = 4

    rev = _get(info, "revenueGrowth")
    if rev is not None:
        have += 1
        if rev > 0.20:
            score += 20; reasons.append(f"Revenue growth {rev*100:.1f}% — strong")
        elif rev > 0.10:
            score += 12; reasons.append(f"Revenue growth {rev*100:.1f}% — moderate")
        elif rev > 0:
            score += 5;  reasons.append(f"Revenue growth {rev*100:.1f}% — weak")
        else:
            score -= 10; reasons.append(f"Revenue declining ({rev*100:.1f}%)")
    else:
        missing.append("Revenue Growth")

    earn = _get(info, "earningsGrowth")
    if earn is not None:
        have += 1
        if earn > 0.25:
            score += 20; reasons.append(f"Earnings growth {earn*100:.1f}% — excellent")
        elif earn > 0.10:
            score += 10; reasons.append(f"Earnings growth {earn*100:.1f}%")
        elif earn > 0:
            score += 3
        else:
            score -= 15; reasons.append(f"Earnings declining ({earn*100:.1f}%)")
    else:
        missing.append("Earnings Growth")

    margin = _get(info, "profitMargins")
    if margin is not None:
        have += 1
        if margin > 0.20:
            score += 15; reasons.append(f"Net margin {margin*100:.1f}% — excellent")
        elif margin > 0.10:
            score += 8;  reasons.append(f"Net margin {margin*100:.1f}% — good")
        elif margin > 0:
            score += 3
        else:
            score -= 10; reasons.append("Negative profit margins — red flag")
    else:
        missing.append("Profit Margins")

    # Free Cash Flow — N/A for financials (operating cash flow concept differs for banks)
    if (info.get("sector") or "") == "Financial Services":
        total = 3
        reasons.append("FCF N/A — financials sector")
    else:
        fcf = _get(info, "freeCashflow")
        total_rev = _get(info, "totalRevenue")
        if fcf is None:
            missing.append("Free Cash Flow")
        else:
            have += 1
            # "Earnings positive" check — used to flag the FCF<0 + profit>0 red flag.
            # Prefer profitMargins; fall back to earningsGrowth; if both unknown, treat as neutral.
            if margin is not None:
                earnings_positive = margin > 0
            elif earn is not None:
                earnings_positive = earn > 0
            else:
                earnings_positive = None

            if fcf > 0 and total_rev and total_rev > 0:
                fcf_margin = fcf / total_rev
                if fcf_margin > 0.15:
                    score += 15; reasons.append(f"Strong cash generation, {fcf_margin*100:.1f}% FCF margin")
                elif fcf_margin > 0.05:
                    score += 8;  reasons.append(f"FCF margin {fcf_margin*100:.1f}% — healthy")
                elif fcf_margin > 0:
                    score += 3;  reasons.append(f"FCF margin {fcf_margin*100:.1f}% — thin")
            elif fcf > 0:
                score += 2;  reasons.append("FCF positive (margin not computable)")
            elif fcf < 0:
                if earnings_positive is True:
                    score -= 10; reasons.append("Negative FCF despite positive earnings — red flag")
                else:
                    score -= 5;  reasons.append("Negative FCF (consistent with losses)")

    return max(score, 0), reasons, missing, have, total


# ══════════════════════════════════════════════════════════════════════════════
# FACTOR 2 — Industry & Competitive Position  (3 tracked fields)
# ══════════════════════════════════════════════════════════════════════════════
def score_competitive(info: dict):
    score = 0; reasons = []; missing = []; have = 0; total = 3

    mkt_cap = _get(info, "marketCap")
    if mkt_cap is not None:
        have += 1
        if mkt_cap > 1e12:
            score += 15; reasons.append("Large-cap: market leader position")
        elif mkt_cap > 2e11:
            score += 10; reasons.append("Mid-large cap: established player")
        else:
            score += 5;  reasons.append("Mid-small cap: growth potential")
    else:
        missing.append("Market Cap")

    gross = _get(info, "grossMargins")
    if gross is not None:
        have += 1
        if gross > 0.50:
            score += 15; reasons.append(f"Gross margin {gross*100:.0f}% — strong pricing power")
        elif gross > 0.30:
            score += 8
        elif gross > 0.10:
            score += 3
    else:
        missing.append("Gross Margins")

    beta = _get(info, "beta")
    if beta is not None:
        have += 1
        if 0.5 < beta < 1.2:
            score += 10; reasons.append(f"Beta {beta:.2f} — balanced risk/return")
        elif beta >= 1.5:
            score -= 5;  reasons.append(f"Beta {beta:.2f} — high volatility")
        else:
            score += 5
    else:
        missing.append("Beta")

    return max(score, 0), reasons, missing, have, total


# ══════════════════════════════════════════════════════════════════════════════
# FACTOR 3 — Macroeconomic Fit  (1 tracked field)
# ══════════════════════════════════════════════════════════════════════════════
def score_macro(info: dict):
    score = 15; reasons = []; missing = []; have = 0; total = 1

    sector = info.get("sector", "") or ""
    if sector:
        have += 1
        favorable   = ["Technology", "Financial Services", "Energy", "Industrials", "Healthcare"]
        unfavorable = ["Real Estate", "Utilities"]
        if any(s in sector for s in favorable):
            score += 10; reasons.append(f"Sector '{sector}' — macro tailwinds")
        elif any(s in sector for s in unfavorable):
            score -= 5;  reasons.append(f"Sector '{sector}' — macro headwinds")
        else:
            reasons.append(f"Sector '{sector}' — neutral macro outlook")
    else:
        missing.append("Sector")

    return max(score, 0), reasons, missing, have, total


# ══════════════════════════════════════════════════════════════════════════════
# FACTOR 4 — Market Sentiment & Technicals  (4 tracked signals from price hist)
# ══════════════════════════════════════════════════════════════════════════════
def score_sentiment(hist: pd.DataFrame, info: dict):
    score = 0; reasons = []; missing = []; have = 0; total = 4

    if hist.empty or len(hist) < 10:
        missing += ["RSI", "50-DMA Trend", "Volume Trend", "52-Week Position"]
        return 10, ["Insufficient price history"], missing, have, total

    # RSI
    if len(hist) >= 14:
        have += 1
        delta = hist["Close"].diff()
        gain  = delta.clip(lower=0).rolling(14).mean()
        loss  = (-delta.clip(upper=0)).rolling(14).mean()
        rsi   = (100 - (100 / (1 + gain / loss))).iloc[-1]
        if rsi < 35:
            score += 25; reasons.append(f"RSI {rsi:.0f} — oversold, BUY zone")
        elif 40 < rsi < 60:
            score += 20; reasons.append(f"RSI {rsi:.0f} — neutral, good entry")
        elif rsi > 70:
            score -= 5;  reasons.append(f"RSI {rsi:.0f} — overbought, caution")
        else:
            score += 10
    else:
        missing.append("RSI")

    # 50-DMA trend
    if len(hist) >= 50:
        have += 1
        ma50    = hist["Close"].rolling(50).mean().iloc[-1]
        current = hist["Close"].iloc[-1]
        if current > ma50:
            score += 10; reasons.append("Price above 50-DMA — bullish trend")
        else:
            score -= 5;  reasons.append("Price below 50-DMA — weak trend")
    else:
        missing.append("50-DMA Trend")

    # Volume spike
    if len(hist) >= 20:
        have += 1
        avg_vol  = hist["Volume"].rolling(20).mean().iloc[-1]
        last_vol = hist["Volume"].iloc[-1]
        if avg_vol and last_vol > avg_vol * 1.5:
            score += 10; reasons.append("Volume spike — institutional interest")
    else:
        missing.append("Volume Trend")

    # 52-week position
    high52 = _get(info, "fiftyTwoWeekHigh") or hist["Close"].max()
    low52  = _get(info, "fiftyTwoWeekLow")  or hist["Close"].min()
    if high52 and low52 and high52 != low52:
        have += 1
        current_price = hist["Close"].iloc[-1]
        pct_from_low  = (current_price - low52) / (high52 - low52)
        if pct_from_low < 0.30:
            score += 10; reasons.append("Near 52-week low — value zone")
        elif pct_from_low > 0.85:
            score -= 5;  reasons.append("Near 52-week high — limited upside")
    else:
        missing.append("52-Week Position")

    return max(score, 0), reasons, missing, have, total


# ══════════════════════════════════════════════════════════════════════════════
# FACTOR 5 — Financial Structure  (3 tracked fields)
# ══════════════════════════════════════════════════════════════════════════════
def score_financial_structure(info: dict):
    score = 0; reasons = []; missing = []; have = 0; total = 3

    de = _get(info, "debtToEquity")
    if de is not None:
        have += 1
        if de < 30:
            score += 20; reasons.append(f"D/E {de:.0f}% — low debt, safe")
        elif de < 100:
            score += 10; reasons.append(f"D/E {de:.0f}% — manageable debt")
        elif de < 200:
            score += 3
        else:
            score -= 10; reasons.append(f"D/E {de:.0f}% — HIGH DEBT, risky")
    else:
        missing.append("Debt/Equity Ratio")

    cr = _get(info, "currentRatio")
    if cr is not None:
        have += 1
        if cr > 2:
            score += 15; reasons.append(f"Current ratio {cr:.1f} — strong liquidity")
        elif cr > 1:
            score += 8;  reasons.append(f"Current ratio {cr:.1f} — adequate liquidity")
        else:
            score -= 5;  reasons.append(f"Current ratio {cr:.1f} — liquidity risk")
    else:
        missing.append("Current Ratio")

    roe = _get(info, "returnOnEquity")
    if roe is not None:
        have += 1
        if roe > 0.20:
            score += 15; reasons.append(f"ROE {roe*100:.1f}% — excellent returns")
        elif roe > 0.10:
            score += 8
        elif roe < 0:
            score -= 10; reasons.append("Negative ROE — value destruction")
    else:
        missing.append("Return on Equity")

    return max(score, 0), reasons, missing, have, total


# ══════════════════════════════════════════════════════════════════════════════
# FACTOR 6 — Valuation Metrics  (4 tracked fields; banks/NBFCs track 3 — EV/EBITDA N/A)
# ══════════════════════════════════════════════════════════════════════════════
def score_valuation(info: dict, hist: pd.DataFrame):
    score = 0; reasons = []; missing = []; have = 0; total = 4

    pe = _get(info, "trailingPE") or _get(info, "forwardPE")
    if pe is not None and pe > 0:
        have += 1
        if pe < 15:
            score += 25; reasons.append(f"P/E {pe:.1f} — undervalued")
        elif pe < 25:
            score += 18; reasons.append(f"P/E {pe:.1f} — fairly valued")
        elif pe < 45:
            score += 8;  reasons.append(f"P/E {pe:.1f} — growth premium")
        else:
            score -= 5;  reasons.append(f"P/E {pe:.1f} — expensive")
    else:
        missing.append("P/E Ratio")

    peg = _get(info, "pegRatio")
    if peg is not None and peg > 0:
        have += 1
        if peg < 1:
            score += 20; reasons.append(f"PEG {peg:.2f} — undervalued vs growth")
        elif peg < 2:
            score += 10; reasons.append(f"PEG {peg:.2f} — fair value")
    else:
        missing.append("PEG Ratio")

    pb = _get(info, "priceToBook")
    if pb is not None and pb > 0:
        have += 1
        if pb < 2:
            score += 15; reasons.append(f"P/B {pb:.1f} — below book value")
        elif pb < 5:
            score += 8
        elif pb > 10:
            score -= 5;  reasons.append(f"P/B {pb:.1f} — rich valuation")
    else:
        missing.append("Price/Book Ratio")

    # EV/EBITDA — N/A for financials (interest IS revenue), skip without penalty
    if (info.get("sector") or "") == "Financial Services":
        total = 3
        reasons.append("EV/EBITDA N/A — financials sector")
    else:
        ev_ebitda = _get(info, "enterpriseToEbitda")
        if ev_ebitda is None:
            missing.append("EV/EBITDA")
        elif ev_ebitda < 0:
            # Negative EBITDA — already flagged via earnings/margin; don't double-count
            total = 3
        else:
            have += 1
            if ev_ebitda < 8:
                score += 20; reasons.append(f"EV/EBITDA {ev_ebitda:.1f} — deep value")
            elif ev_ebitda < 15:
                score += 12; reasons.append(f"EV/EBITDA {ev_ebitda:.1f} — reasonable")
            elif ev_ebitda < 25:
                score += 5;  reasons.append(f"EV/EBITDA {ev_ebitda:.1f}")
            else:
                score -= 5;  reasons.append(f"EV/EBITDA {ev_ebitda:.1f} — expensive")

    return max(score, 0), reasons, missing, have, total


# ══════════════════════════════════════════════════════════════════════════════
# FACTOR 7 — Future Potential  (2 tracked fields)
# ══════════════════════════════════════════════════════════════════════════════
def score_future(info: dict):
    score = 10; reasons = []; missing = []; have = 0; total = 2

    sector   = (info.get("sector",   "") or "").lower()
    industry = (info.get("industry", "") or "").lower()

    if sector or industry:
        have += 1
        if any(k in sector + industry for k in ["tech", "pharma", "biotech", "software", "semiconductor"]):
            score += 20; reasons.append("R&D-intensive sector — innovation moat")
        if any(k in industry for k in ["software", "internet", "platform", "cloud", "digital"]):
            score += 15; reasons.append("Scalable/asset-light model")
        if any(k in sector + industry for k in ["renewable", "infrastructure", "defense", "financial", "consumer"]):
            score += 10; reasons.append("Aligned with India's growth mega-trends")
    else:
        missing.append("Sector / Industry")

    current = _get(info, "currentPrice")
    target  = _get(info, "targetMeanPrice")
    if current and target and current > 0:
        have += 1
        upside = (target - current) / current
        if upside > 0.30:
            score += 15; reasons.append(f"Analyst target: {upside*100:.0f}% upside")
        elif upside > 0.10:
            score += 8;  reasons.append(f"Analyst target: {upside*100:.0f}% upside")
        elif upside < 0:
            score -= 10; reasons.append("Analyst target below current price")
    else:
        missing.append("Analyst Target Price")

    return max(score, 0), reasons, missing, have, total


# ══════════════════════════════════════════════════════════════════════════════
# NEWS SENTIMENT
# ──────────────────────────────────────────────────────────────────────────────
# Two sources, augmenting each other:
#   1. _fetch_static_feeds — 5 generic Indian market RSS feeds (macro/sector
#      context, but most stocks get zero hits because the feeds are general).
#   2. _fetch_google_news — per-company Google News query (catches the long
#      tail). 6-hour disk cache, ±20 score cap, 600/process fetch budget.
# Combined score capped at ±30 to keep news from dominating the factor sum.
# ══════════════════════════════════════════════════════════════════════════════

def _load_news_cache() -> dict:
    global _news_cache
    if _news_cache is not None:
        return _news_cache
    if not os.path.exists(_NEWS_CACHE_PATH):
        _news_cache = {}
        return _news_cache
    try:
        with open(_NEWS_CACHE_PATH, "r") as f:
            _news_cache = json.load(f)
    except (OSError, json.JSONDecodeError):
        _news_cache = {}
    return _news_cache


def _save_news_cache(cache: dict) -> None:
    try:
        os.makedirs(os.path.dirname(_NEWS_CACHE_PATH) or ".", exist_ok=True)
        tmp = _NEWS_CACHE_PATH + ".tmp"
        with open(tmp, "w") as f:
            json.dump(cache, f)
        os.replace(tmp, _NEWS_CACHE_PATH)
    except OSError:
        pass  # cache write failure must not crash a scan


def _fetch_static_feeds(company_name: str, ticker: str):
    """Original logic: scan the 5 generic feeds, match by ticker/name."""
    score = 0; headlines = []
    ticker_clean = ticker.replace(".NS", "").lower()
    name_parts   = [w.lower() for w in company_name.split() if len(w) > 3
                    and w.lower() not in {"limited", "industries", "india", "ltd", "corp"}]

    for feed_url in NEWS_FEEDS:
        try:
            # Fetch with a browser User-Agent — sites block feedparser's default agent
            resp = requests.get(feed_url, headers=_RSS_HEADERS, timeout=8)
            feed = feedparser.parse(resp.content)
            for entry in feed.entries[:30]:
                title   = entry.get("title",   "").lower()
                summary = entry.get("summary", "").lower()
                text    = title + " " + summary

                if ticker_clean in text or any(p in text for p in name_parts):
                    net = score_text(entry.get("title", "") + " " + entry.get("summary", ""))
                    if net > 0:
                        score += min(net * 5, 15)
                        headlines.append(f"✅ {entry.get('title', '')[:80]}")
                    elif net < 0:
                        score -= min(abs(net) * 5, 15)
                        headlines.append(f"⚠️ {entry.get('title', '')[:80]}")
        except Exception:
            continue

    return score, headlines


def _fetch_google_news(company_name: str, ticker: str):
    """Per-company Google News RSS, with 6h disk cache and per-run fetch budget."""
    global _google_fetches_this_run

    # Skip if name resolved to the ticker itself — query would be useless
    query_name = company_name.strip()
    if not query_name or query_name.upper() == ticker.upper():
        query_name = ticker.replace(".NS", "")

    # Cache check + budget reservation under the lock; the HTTP fetch itself
    # runs outside it so parallel scan threads don't serialize on the network.
    with _news_lock:
        cache = _load_news_cache()
        cached = cache.get(ticker)
        if cached:
            try:
                fetched = datetime.fromisoformat(cached["fetched_at"])
                if datetime.now() - fetched < timedelta(hours=_NEWS_CACHE_TTL_HOURS):
                    return int(cached.get("score", 0)), list(cached.get("headlines", []))
            except (KeyError, ValueError, TypeError):
                pass  # malformed cache entry — refetch

        if _google_fetches_this_run >= _GOOGLE_FETCH_BUDGET:
            return 0, []  # silently skip; static feeds still cover this ticker
        _google_fetches_this_run += 1  # reserve the slot before releasing the lock

    query = quote(f'"{query_name}" NSE stock')
    url   = f"https://news.google.com/rss/search?q={query}&hl=en-IN&gl=IN&ceid=IN:en"

    try:
        resp = requests.get(url, headers=_RSS_HEADERS, timeout=8)
        feed = feedparser.parse(resp.content)
    except Exception:
        return 0, []

    score = 0; headlines = []
    for entry in feed.entries[:30]:
        net = score_text(entry.get("title", "") + " " + entry.get("summary", ""))
        if net > 0:
            score += min(net * 5, 15)
            headlines.append(f"✅ {entry.get('title', '')[:80]}")
        elif net < 0:
            score -= min(abs(net) * 5, 15)
            headlines.append(f"⚠️ {entry.get('title', '')[:80]}")

    score = max(min(score, _GOOGLE_SCORE_CAP), -_GOOGLE_SCORE_CAP)
    headlines = headlines[:5]

    with _news_lock:
        cache[ticker] = {
            "fetched_at": datetime.now().isoformat(timespec="seconds"),
            "score":      score,
            "headlines":  headlines,
        }
        _save_news_cache(cache)

    return score, headlines


def fetch_news_sentiment(company_name: str, ticker: str):
    """Combined news sentiment: static feeds + per-company Google News."""
    static_score, static_headlines = _fetch_static_feeds(company_name, ticker)
    google_score, google_headlines = _fetch_google_news(company_name, ticker)
    total = max(min(static_score + google_score, _NEWS_COMBINED_CAP), -_NEWS_COMBINED_CAP)
    headlines = (static_headlines + google_headlines)[:5]
    return total, headlines


# ══════════════════════════════════════════════════════════════════════════════
# MASTER ANALYSIS
# ══════════════════════════════════════════════════════════════════════════════
class StockAnalyzer:
    def __init__(self):
        pass

    def get_stock_data(self, ticker: str, period="1y") -> dict:
        # 1y window is needed for 200-DMA + 1yr ATR baseline (technical_analysis).
        # yfinance returns the whole window in a single HTTP call regardless of
        # length, so this isn't measurably slower than the old "3mo".
        try:
            stock = yf.Ticker(ticker)
            hist  = stock.history(period=period)
            try:
                info = stock.info
            except Exception:
                info = {}
            if hist.empty and not info:
                return {"error": "no data", "ticker": ticker}

            # Screener.in fallback: fill yfinance gaps for the 4 fields it can supply.
            # Only triggers when at least one critical field is missing — large-caps
            # with full yfinance data skip the call entirely.
            critical = ("marketCap", "trailingPE", "returnOnEquity", "priceToBook")
            if any(_get(info, k) is None for k in critical):
                screener = fetch_screener_data(ticker)
                if screener:
                    for k, v in screener.items():
                        if _get(info, k) is None:
                            info[k] = v

            # 2-stage DCF fair value (own-derived target). Always attached for
            # display; only used as a SCORING fallback when there's no analyst
            # target AND the estimate is in a sane band vs price — FCF-DCF is
            # unreliable for capital-intensive names, so we don't let a wild
            # number feed score_future.
            dcf = dcf_fair_value(info)
            if dcf:
                info["_dcf"] = dcf
                cp = _get(info, "currentPrice") or (
                    float(hist["Close"].iloc[-1]) if not hist.empty else None)
                if (_get(info, "targetMeanPrice") is None and cp
                        and 0.5 * cp <= dcf["fair_value"] <= 2.5 * cp):
                    info["targetMeanPrice"] = dcf["fair_value"]
                    info["_target_is_dcf"] = True

            return {"hist": hist, "info": info, "ticker": ticker}
        except Exception as e:
            return {"error": str(e), "ticker": ticker}

    def analyze(self, ticker: str) -> dict:
        data = self.get_stock_data(ticker)
        if "error" in data:
            return {"ticker": ticker, "error": data["error"]}

        hist = data["hist"]
        info = data["info"]
        name = WATCHLIST.get(ticker, info.get("shortName", ticker))

        # ── Chart analysis (read the OHLCV like a chart) ─────────────────────
        # Runs ~11 signals (MA cross, MACD, Bollinger, ATR, S/R, breakout, OBV,
        # volume confirmation, candles). Surfaced verbatim in the BUY/SELL
        # cards. The net direction also adds a small confluence bonus to the
        # sentiment factor below — capped at ±10 so it can't dominate.
        chart = analyze_chart(hist)

        # ── Run all 7 factors ────────────────────────────────────────────────
        f1, f1r, f1m, f1h, f1t = score_fundamentals(info)
        f2, f2r, f2m, f2h, f2t = score_competitive(info)
        f3, f3r, f3m, f3h, f3t = score_macro(info)
        f4, f4r, f4m, f4h, f4t = score_sentiment(hist, info)
        f5, f5r, f5m, f5h, f5t = score_financial_structure(info)
        f6, f6r, f6m, f6h, f6t = score_valuation(info, hist)
        f7, f7r, f7m, f7h, f7t = score_future(info)

        # Apply chart-confluence bonus to the sentiment factor (capped at 0..100)
        if chart["score_bonus"]:
            f4 = max(0, min(100, f4 + chart["score_bonus"]))
            f4r.append(f"Chart confluence: {chart['bullish_count']} bullish / "
                       f"{chart['bearish_count']} bearish signals "
                       f"({'+' if chart['score_bonus'] >= 0 else ''}{chart['score_bonus']})")

        # ── Data confidence ──────────────────────────────────────────────────
        total_have  = f1h + f2h + f3h + f4h + f5h + f6h + f7h
        total_track = f1t + f2t + f3t + f4t + f5t + f6t + f7t   # = 20
        all_missing = f1m + f2m + f3m + f4m + f5m + f6m + f7m
        confidence  = round(total_have / total_track * 100) if total_track else 0

        # ── Weighted score (weights apply to available data only) ────────────
        # Weights: Fundamentals 20%, Valuation 20%, Sentiment 15%,
        #          Financial Health 15%, Future 15%, Competitive 10%, Macro 5%
        total_raw = (
            f1 * 0.20 +
            f6 * 0.20 +
            f4 * 0.15 +
            f5 * 0.15 +
            f7 * 0.15 +
            f2 * 0.10 +
            f3 * 0.05
        )

        news_score, headlines = fetch_news_sentiment(name, ticker)
        # NSE corporate announcements — bounded ±8 tilt, fires only on material
        # filings (orders, buyback, pledging, insolvency...). Most stocks get 0.
        ann_score, ann_headlines = announcement_sentiment(ticker)
        total = total_raw + news_score + ann_score

        # ── Signal ───────────────────────────────────────────────────────────
        if total >= 28:
            signal, emoji = "STRONG BUY", "🟢🟢"
        elif total >= 20:
            signal, emoji = "BUY",         "🟢"
        elif total >= 12:
            signal, emoji = "HOLD",        "🟡"
        elif total >= 5:
            signal, emoji = "SELL",        "🔴"
        else:
            signal, emoji = "STRONG SELL", "🔴🔴"

        current_price = (
            _get(info, "currentPrice")
            or (hist["Close"].iloc[-1] if not hist.empty else 0)
        )
        target_price  = _get(info, "targetMeanPrice")
        change_1d     = _get(info, "regularMarketChangePercent") or 0

        dcf_block = info.get("_dcf")
        dcf_fair  = dcf_block["fair_value"] if dcf_block else None
        dcf_upside = (
            round((dcf_fair - current_price) / current_price * 100, 1)
            if dcf_fair and current_price else None
        )

        return {
            "ticker":        ticker,
            "name":          name,
            "signal":        signal,
            "emoji":         emoji,
            "score":         round(total, 1),
            "current_price": round(current_price, 2),
            "target_price":  round(target_price, 2) if target_price else None,
            "target_is_dcf": bool(info.get("_target_is_dcf")),
            "dcf_fair_value": dcf_fair,
            "dcf_upside":     dcf_upside,
            "change_1d":     round(change_1d, 2),
            "confidence":    confidence,
            "missing_data":  all_missing,
            "factors": {
                "Fundamentals":     {"score": f1, "reasons": f1r, "missing": f1m},
                "Competitive":      {"score": f2, "reasons": f2r, "missing": f2m},
                "Macro":            {"score": f3, "reasons": f3r, "missing": f3m},
                "Sentiment/Tech":   {"score": f4, "reasons": f4r, "missing": f4m},
                "Financial Health": {"score": f5, "reasons": f5r, "missing": f5m},
                "Valuation":        {"score": f6, "reasons": f6r, "missing": f6m},
                "Future Potential": {"score": f7, "reasons": f7r, "missing": f7m},
            },
            "news":           headlines,
            "announcements":  ann_headlines,
            "announcement_score": ann_score,
            "chart_analysis": chart,
            "sector":         info.get("sector", "Unknown"),
            "market_cap_cr":  round((_get(info, "marketCap") or 0) / 1e7, 0),
            "pe":             round(_get(info, "trailingPE") or 0, 1),
            "roe":            round((_get(info, "returnOnEquity") or 0) * 100, 1),
            "de_ratio":       round(_get(info, "debtToEquity") or 0, 1),
        }
