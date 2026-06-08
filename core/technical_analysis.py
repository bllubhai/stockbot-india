"""
Technical Analysis — chart interpretation from OHLCV data.

The bot reads the same DataFrame a human reads off a price chart, and produces
sentence-form interpretations. No image processing, no LLM — just pandas math
on the price history we already fetch in analyzer.get_stock_data().

Each signal function takes the price-history DataFrame (and sometimes prior
results) and returns either a signal dict or None if there's not enough data:

    {
        "name":    "Moving Average Cross",
        "verdict": "bullish" | "bearish" | "neutral" | "caution",
        "message": "Golden cross 4 sessions ago (50-DMA crossed above 200-DMA)",
    }

The master entrypoint `analyze_chart(hist)` runs all signal functions, drops
the Nones, and rolls them up into:

    {
        "signals":        [ ...signal dicts... ],
        "bullish_count":  int,
        "bearish_count":  int,
        "neutral_count":  int,
        "net":            bullish - bearish,
        "verdict":        overall direction,
        "score_bonus":    int — small +/- to feed into score_sentiment,
    }

Architectural rule: this module does not import from analyzer or anything
that depends on it — it stays a pure pandas computation layer so it can be
unit-tested with a synthetic DataFrame.

A note on the fetch window: callers must pass enough history. The MA-cross
signal needs >=200 bars, the ATR-regime signal compares current to a ~1-year
window. analyzer.get_stock_data uses period="1y" for exactly this reason.
"""

from __future__ import annotations

import numpy as np
import pandas as pd


# ── tiny helpers ──────────────────────────────────────────────────────────────
def _mk(name: str, verdict: str, message: str) -> dict:
    return {"name": name, "verdict": verdict, "message": message}


def _ema(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(span=n, adjust=False).mean()


def _rsi(close: pd.Series, n: int = 14) -> pd.Series:
    """Wilder's RSI."""
    delta = close.diff()
    gain  = delta.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    loss  = (-delta.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    rs    = gain / loss.replace(0, np.nan)
    return 100 - 100 / (1 + rs)


def _pivots(series: pd.Series, k: int = 3, want: str = "low") -> list[tuple[int, float]]:
    """Return (position, value) of local extrema where the point is the min
    (want='low') or max (want='high') within a ±k window. Strict-ish so we don't
    flag every flat patch."""
    vals = series.to_numpy(dtype=float)
    out: list[tuple[int, float]] = []
    for i in range(k, len(vals) - k):
        window = vals[i - k:i + k + 1]
        if np.isnan(window).any():
            continue
        if want == "low" and vals[i] == window.min() and vals[i] < vals[i - 1]:
            out.append((i, float(vals[i])))
        elif want == "high" and vals[i] == window.max() and vals[i] > vals[i - 1]:
            out.append((i, float(vals[i])))
    return out


# ── trend ─────────────────────────────────────────────────────────────────────
def signal_ma_cross(hist: pd.DataFrame) -> dict | None:
    """Golden / death cross between 50-DMA and 200-DMA in the last 30 sessions."""
    if len(hist) < 205:
        return None
    close = hist["Close"]
    dma50  = close.rolling(50).mean()
    dma200 = close.rolling(200).mean()
    diff = (dma50 - dma200).dropna()
    if len(diff) < 30:
        return None

    # Look for a sign change in the last 30 sessions
    recent = diff.iloc[-30:]
    sign = recent.apply(lambda x: 1 if x > 0 else -1 if x < 0 else 0)
    # Find the last index where sign flipped
    flipped_at = None
    for i in range(len(sign) - 1, 0, -1):
        if sign.iloc[i] != sign.iloc[i-1] and sign.iloc[i] != 0:
            flipped_at = i
            break

    if flipped_at is not None:
        days_ago = len(sign) - 1 - flipped_at
        if sign.iloc[flipped_at] > 0:
            return _mk("MA Cross", "bullish",
                       f"Golden cross {days_ago} session{'s' if days_ago != 1 else ''} ago "
                       f"(50-DMA crossed above 200-DMA)")
        else:
            return _mk("MA Cross", "bearish",
                       f"Death cross {days_ago} session{'s' if days_ago != 1 else ''} ago "
                       f"(50-DMA crossed below 200-DMA)")

    # No recent cross — report current configuration
    if diff.iloc[-1] > 0:
        return _mk("MA Cross", "bullish",
                   "50-DMA above 200-DMA — long-term uptrend intact")
    else:
        return _mk("MA Cross", "bearish",
                   "50-DMA below 200-DMA — long-term downtrend intact")


def signal_price_vs_mas(hist: pd.DataFrame) -> dict | None:
    """Where price sits relative to 50-DMA and 200-DMA."""
    if len(hist) < 50:
        return None
    close = hist["Close"].iloc[-1]
    dma50 = hist["Close"].rolling(50).mean().iloc[-1]
    have_200 = len(hist) >= 200
    dma200 = hist["Close"].rolling(200).mean().iloc[-1] if have_200 else None

    above_50  = close > dma50
    above_200 = (dma200 is not None) and (close > dma200)

    if have_200:
        if above_50 and above_200:
            return _mk("Price vs MAs", "bullish",
                       f"Price ₹{close:,.0f} above both 50-DMA (₹{dma50:,.0f}) "
                       f"and 200-DMA (₹{dma200:,.0f})")
        if not above_50 and not above_200:
            return _mk("Price vs MAs", "bearish",
                       f"Price ₹{close:,.0f} below both 50-DMA (₹{dma50:,.0f}) "
                       f"and 200-DMA (₹{dma200:,.0f})")
        return _mk("Price vs MAs", "neutral",
                   f"Mixed: price {'above' if above_50 else 'below'} 50-DMA, "
                   f"{'above' if above_200 else 'below'} 200-DMA")

    # Only 50-DMA available
    if above_50:
        return _mk("Price vs MAs", "bullish", f"Price above 50-DMA (₹{dma50:,.0f})")
    return _mk("Price vs MAs", "bearish", f"Price below 50-DMA (₹{dma50:,.0f})")


# ── momentum ──────────────────────────────────────────────────────────────────
def signal_macd(hist: pd.DataFrame) -> dict | None:
    """MACD line vs signal line — look for recent crossover, else current state."""
    if len(hist) < 35:
        return None
    close = hist["Close"]
    macd_line = _ema(close, 12) - _ema(close, 26)
    signal_line = _ema(macd_line, 9)
    hist_diff = macd_line - signal_line

    # Cross detection over last 10 sessions
    recent = hist_diff.iloc[-10:]
    crossed_up   = (recent.iloc[-1] > 0) and (recent.min() < 0)
    crossed_down = (recent.iloc[-1] < 0) and (recent.max() > 0)

    macd_val = macd_line.iloc[-1]
    if crossed_up:
        return _mk("MACD", "bullish",
                   f"MACD crossed above signal in last 10d (MACD {macd_val:+.2f}) — momentum turning up")
    if crossed_down:
        return _mk("MACD", "bearish",
                   f"MACD crossed below signal in last 10d (MACD {macd_val:+.2f}) — momentum turning down")
    if hist_diff.iloc[-1] > 0 and macd_val > 0:
        return _mk("MACD", "bullish", f"MACD above signal and above zero — momentum positive")
    if hist_diff.iloc[-1] < 0 and macd_val < 0:
        return _mk("MACD", "bearish", f"MACD below signal and below zero — momentum negative")
    return _mk("MACD", "neutral", f"MACD {macd_val:+.2f} — no clear momentum signal")


def signal_stochastic(hist: pd.DataFrame) -> dict | None:
    """Stochastic %K — overbought / oversold."""
    if len(hist) < 14:
        return None
    high14 = hist["High"].rolling(14).max().iloc[-1]
    low14  = hist["Low"].rolling(14).min().iloc[-1]
    close  = hist["Close"].iloc[-1]
    if high14 == low14:
        return None
    k = (close - low14) / (high14 - low14) * 100
    if k > 80:
        return _mk("Stochastic", "caution",   f"Stoch %K {k:.0f} — overbought")
    if k < 20:
        return _mk("Stochastic", "bullish",   f"Stoch %K {k:.0f} — oversold, mean-reversion candidate")
    return _mk("Stochastic", "neutral", f"Stoch %K {k:.0f} — neutral range")


# ── volatility / location ─────────────────────────────────────────────────────
def signal_bollinger(hist: pd.DataFrame) -> dict | None:
    """Position within 20-day, 2-sigma Bollinger Bands."""
    if len(hist) < 20:
        return None
    close = hist["Close"]
    mid   = close.rolling(20).mean().iloc[-1]
    std   = close.rolling(20).std().iloc[-1]
    if not std or pd.isna(std):
        return None
    upper = mid + 2 * std
    lower = mid - 2 * std
    px = close.iloc[-1]
    pct = (px - lower) / (upper - lower) * 100   # 0 = lower band, 100 = upper

    if px > upper:
        return _mk("Bollinger", "caution",
                   f"Price ₹{px:,.0f} above upper band — extended; pullback risk")
    if px < lower:
        return _mk("Bollinger", "bullish",
                   f"Price ₹{px:,.0f} below lower band — stretched oversold")
    if pct > 85:
        return _mk("Bollinger", "caution", f"Price in upper Bollinger zone ({pct:.0f}%)")
    if pct < 15:
        return _mk("Bollinger", "bullish", f"Price in lower Bollinger zone ({pct:.0f}%)")
    return _mk("Bollinger", "neutral", f"Price mid-band ({pct:.0f}%)")


def signal_atr_regime(hist: pd.DataFrame) -> dict | None:
    """Compare current 14d ATR to its 1-year median — vol regime."""
    if len(hist) < 60:
        return None
    high, low, close = hist["High"], hist["Low"], hist["Close"]
    prev_close = close.shift(1)
    tr = pd.concat([
        (high - low).abs(),
        (high - prev_close).abs(),
        (low  - prev_close).abs(),
    ], axis=1).max(axis=1)
    atr = tr.rolling(14).mean()
    cur = atr.iloc[-1]
    baseline = atr.iloc[-min(len(atr), 252):].median()
    if not cur or not baseline:
        return None
    ratio = cur / baseline
    last_px = close.iloc[-1]
    atr_pct = (cur / last_px) * 100 if last_px else 0

    if ratio > 1.5:
        return _mk("Volatility", "caution",
                   f"ATR {atr_pct:.1f}% of price — {ratio:.1f}× normal; volatile tape")
    if ratio < 0.7:
        return _mk("Volatility", "neutral",
                   f"ATR {atr_pct:.1f}% of price — {ratio:.1f}× normal; compression (often precedes a move)")
    return _mk("Volatility", "neutral", f"ATR {atr_pct:.1f}% of price — normal range")


# ── structure: support / resistance, breakouts ───────────────────────────────
def _swing_levels(hist: pd.DataFrame, window: int = 60, k: int = 3) -> tuple[list[float], list[float]]:
    """Crude pivot detector: a bar is a swing high if its High > the High of
    the surrounding `k` bars on each side; symmetric for lows. Returns the
    sorted unique pivot prices over the last `window` sessions."""
    if len(hist) < window + 2 * k:
        sub = hist
    else:
        sub = hist.iloc[-(window + 2 * k):]
    highs, lows = [], []
    H, L = sub["High"].values, sub["Low"].values
    for i in range(k, len(sub) - k):
        if H[i] == max(H[i-k:i+k+1]):
            highs.append(float(H[i]))
        if L[i] == min(L[i-k:i+k+1]):
            lows.append(float(L[i]))
    return sorted(set(highs)), sorted(set(lows))


def signal_support_resistance(hist: pd.DataFrame) -> dict | None:
    """Nearest pivot above (resistance) and below (support); flag tight levels."""
    if len(hist) < 30:
        return None
    highs, lows = _swing_levels(hist)
    px = float(hist["Close"].iloc[-1])
    res = min((h for h in highs if h > px), default=None)
    sup = max((l for l in lows  if l < px), default=None)
    if res is None and sup is None:
        return None
    parts = []
    if sup is not None:
        d = (px - sup) / px * 100
        parts.append(f"support ₹{sup:,.0f} (-{d:.1f}%)")
    if res is not None:
        d = (res - px) / px * 100
        parts.append(f"resistance ₹{res:,.0f} (+{d:.1f}%)")
    return _mk("Support/Resistance", "neutral", "Nearest " + ", ".join(parts))


def signal_breakout(hist: pd.DataFrame) -> dict | None:
    """Breakout above 30-day high / breakdown below 30-day low, volume-aware."""
    if len(hist) < 35:
        return None
    last_n = hist.iloc[-31:-1]                # 30 days excluding today
    range_high = float(last_n["High"].max())
    range_low  = float(last_n["Low"].min())
    px = float(hist["Close"].iloc[-1])
    last_vol = float(hist["Volume"].iloc[-1])
    avg_vol  = float(hist["Volume"].iloc[-21:-1].mean()) or 0.0

    vol_mult = (last_vol / avg_vol) if avg_vol else 0.0

    if px > range_high:
        confirm = f" on {vol_mult:.1f}× avg volume" if vol_mult >= 1.5 else " (volume light — watch for follow-through)"
        return _mk("Breakout", "bullish",
                   f"Broke 30-day high ₹{range_high:,.0f}{confirm}")
    if px < range_low:
        confirm = f" on {vol_mult:.1f}× avg volume" if vol_mult >= 1.5 else ""
        return _mk("Breakout", "bearish",
                   f"Broke 30-day low ₹{range_low:,.0f}{confirm}")

    # No breakout — show how close we are to either edge
    headroom_up   = (range_high - px) / px * 100
    headroom_down = (px - range_low)  / px * 100
    if headroom_up < 2:
        return _mk("Breakout", "caution",
                   f"Coiling under 30d high ₹{range_high:,.0f} (within {headroom_up:.1f}%)")
    if headroom_down < 2:
        return _mk("Breakout", "caution",
                   f"Coiling above 30d low ₹{range_low:,.0f} (within {headroom_down:.1f}%)")
    return None


# ── volume ────────────────────────────────────────────────────────────────────
def signal_obv(hist: pd.DataFrame) -> dict | None:
    """OBV trend over last 20 sessions — direction tells accumulation vs distribution."""
    if len(hist) < 25:
        return None
    close, vol = hist["Close"], hist["Volume"]
    direction = (close.diff() > 0).astype(int) - (close.diff() < 0).astype(int)
    obv = (direction * vol).cumsum()
    recent = obv.iloc[-20:]
    if recent.iloc[-1] > recent.iloc[0] * 1.05:
        return _mk("OBV", "bullish", "OBV trending up — accumulation over last 20 sessions")
    if recent.iloc[-1] < recent.iloc[0] * 0.95:
        return _mk("OBV", "bearish", "OBV trending down — distribution over last 20 sessions")
    return _mk("OBV", "neutral", "OBV flat — no clear accumulation/distribution")


def signal_volume_confirmation(hist: pd.DataFrame) -> dict | None:
    """Latest bar's volume relative to 20-day average, in the context of the move."""
    if len(hist) < 21:
        return None
    last_vol = float(hist["Volume"].iloc[-1])
    avg_vol  = float(hist["Volume"].iloc[-21:-1].mean()) or 0.0
    if not avg_vol:
        return None
    mult = last_vol / avg_vol
    move = float(hist["Close"].iloc[-1] - hist["Close"].iloc[-2]) if len(hist) >= 2 else 0.0
    pct  = (move / hist["Close"].iloc[-2] * 100) if len(hist) >= 2 else 0.0

    if mult >= 2.0 and pct > 0:
        return _mk("Volume", "bullish",
                   f"Today {mult:.1f}× avg volume on +{pct:.1f}% close — institutional buying")
    if mult >= 2.0 and pct < 0:
        return _mk("Volume", "bearish",
                   f"Today {mult:.1f}× avg volume on {pct:.1f}% close — distribution")
    if mult >= 1.5:
        return _mk("Volume", "neutral", f"Today {mult:.1f}× avg volume — above-average activity")
    return None


# ── candles (last 1-2 bars) ───────────────────────────────────────────────────
def signal_candles(hist: pd.DataFrame) -> dict | None:
    """Hammer / Doji / Engulfing on the latest bars. One signal max — most recent wins."""
    if len(hist) < 2:
        return None
    o, h, l, c   = (float(hist[col].iloc[-1]) for col in ("Open", "High", "Low", "Close"))
    o1, h1, l1, c1 = (float(hist[col].iloc[-2]) for col in ("Open", "High", "Low", "Close"))

    body       = abs(c - o)
    rng        = h - l
    upper_wick = h - max(o, c)
    lower_wick = min(o, c) - l
    if rng <= 0:
        return None

    # Bullish engulfing: prev red, today green, today's body engulfs prev's
    if c1 < o1 and c > o and c >= o1 and o <= c1:
        return _mk("Candle", "bullish", "Bullish engulfing — today's green candle engulfed yesterday's red")
    # Bearish engulfing
    if c1 > o1 and c < o and c <= o1 and o >= c1:
        return _mk("Candle", "bearish", "Bearish engulfing — today's red candle engulfed yesterday's green")
    # Hammer: small body in upper third, long lower wick (>=2× body)
    if body / rng < 0.35 and lower_wick >= 2 * body and upper_wick <= body:
        return _mk("Candle", "bullish", "Hammer — long lower wick, possible reversal up")
    # Shooting star: small body in lower third, long upper wick
    if body / rng < 0.35 and upper_wick >= 2 * body and lower_wick <= body:
        return _mk("Candle", "bearish", "Shooting star — long upper wick, possible reversal down")
    # Doji: body very small relative to range
    if body / rng < 0.1:
        return _mk("Candle", "caution", "Doji — open ≈ close, indecision")
    return None


# ── chart-read v2: divergences, trend channel, multi-bar candles ──────────────
# These were added in Phase 2 (chart-read v2). They are DISPLAY-ONLY (weight 0
# in SIGNAL_WEIGHTS) — the score-bonus weights were fitted on the original 11
# signals by validate_chart_signals.py, and adding new signals to the weighted
# sum without re-running that backtest would invalidate it. They enrich the
# BUY/SELL cards now; promote them to non-zero weight only after a fresh
# backtest measures their forward edge.

def signal_rsi_divergence(hist: pd.DataFrame, lookback: int = 40) -> dict | None:
    """Regular RSI/price divergence over the last `lookback` bars.

    Bullish: price prints a lower low while RSI prints a higher low (selling
    momentum fading). Bearish: price prints a higher high while RSI prints a
    lower high (buying momentum fading)."""
    if len(hist) < lookback + 15:
        return None
    close = hist["Close"].iloc[-lookback:]
    low   = hist["Low"].iloc[-lookback:]
    high  = hist["High"].iloc[-lookback:]
    rsi   = _rsi(hist["Close"]).iloc[-lookback:]

    lows  = _pivots(low,  k=3, want="low")
    highs = _pivots(high, k=3, want="high")

    if len(lows) >= 2:
        (i1, p1), (i2, p2) = lows[-2], lows[-1]
        r1, r2 = float(rsi.iloc[i1]), float(rsi.iloc[i2])
        if not (np.isnan(r1) or np.isnan(r2)) and p2 < p1 and r2 > r1 + 1:
            return _mk("RSI Divergence", "bullish",
                       f"Bullish divergence — price lower low but RSI rising "
                       f"({r1:.0f}→{r2:.0f}); selling momentum fading")
    if len(highs) >= 2:
        (i1, p1), (i2, p2) = highs[-2], highs[-1]
        r1, r2 = float(rsi.iloc[i1]), float(rsi.iloc[i2])
        if not (np.isnan(r1) or np.isnan(r2)) and p2 > p1 and r2 < r1 - 1:
            return _mk("RSI Divergence", "bearish",
                       f"Bearish divergence — price higher high but RSI falling "
                       f"({r1:.0f}→{r2:.0f}); buying momentum fading")
    return None


def signal_obv_divergence(hist: pd.DataFrame, lookback: int = 40) -> dict | None:
    """OBV/price divergence: price makes a new extreme that volume flow doesn't
    confirm. Bullish = price lower low, OBV higher low. Bearish = inverse."""
    if len(hist) < lookback + 5:
        return None
    close = hist["Close"]
    direction = (close.diff() > 0).astype(int) - (close.diff() < 0).astype(int)
    obv = (direction * hist["Volume"]).cumsum().iloc[-lookback:]
    low  = hist["Low"].iloc[-lookback:]
    high = hist["High"].iloc[-lookback:]

    lows  = _pivots(low,  k=3, want="low")
    highs = _pivots(high, k=3, want="high")

    if len(lows) >= 2:
        (i1, p1), (i2, p2) = lows[-2], lows[-1]
        o1, o2 = float(obv.iloc[i1]), float(obv.iloc[i2])
        if p2 < p1 and o2 > o1:
            return _mk("OBV Divergence", "bullish",
                       "Bullish divergence — price lower low but OBV higher low; "
                       "accumulation under weakness")
    if len(highs) >= 2:
        (i1, p1), (i2, p2) = highs[-2], highs[-1]
        o1, o2 = float(obv.iloc[i1]), float(obv.iloc[i2])
        if p2 > p1 and o2 < o1:
            return _mk("OBV Divergence", "bearish",
                       "Bearish divergence — price higher high but OBV lower high; "
                       "distribution into strength")
    return None


def signal_trend_channel(hist: pd.DataFrame, lookback: int = 90) -> dict | None:
    """Fit a least-squares line to the last `lookback` closes and report the
    channel: slope direction + where price sits within the ±2σ residual band."""
    if len(hist) < lookback:
        return None
    close = hist["Close"].iloc[-lookback:].to_numpy(dtype=float)
    if np.isnan(close).any():
        return None
    x = np.arange(len(close))
    slope, intercept = np.polyfit(x, close, 1)
    fit  = slope * x + intercept
    resid = close - fit
    sigma = resid.std()
    if sigma <= 0:
        return None

    last_price = close[-1]
    last_fit   = fit[-1]
    pos = (last_price - last_fit) / (2 * sigma)   # -1 = lower band, +1 = upper band
    pos = max(-1.5, min(1.5, pos))
    avg_price = close.mean()
    slope_pct = slope / avg_price * 100 * len(close)   # ≈ % move across the window

    if slope_pct > 5:
        trend = f"uptrend (+{slope_pct:.0f}% over {lookback}d)"
        if pos <= -0.7:
            return _mk("Trend Channel", "bullish",
                       f"Rising channel, price near lower band — pullback buy zone in an {trend}")
        if pos >= 0.7:
            return _mk("Trend Channel", "caution",
                       f"Rising channel, price near upper band — extended within {trend}")
        return _mk("Trend Channel", "bullish", f"Price tracking a {trend}")
    if slope_pct < -5:
        trend = f"downtrend ({slope_pct:.0f}% over {lookback}d)"
        if pos >= 0.7:
            return _mk("Trend Channel", "bearish",
                       f"Falling channel, price near upper band — bounce-to-sell zone in a {trend}")
        return _mk("Trend Channel", "bearish", f"Price tracking a {trend}")
    return _mk("Trend Channel", "neutral",
               f"Sideways channel (slope ~{slope_pct:+.0f}% over {lookback}d) — no trend")


def signal_multibar_candles(hist: pd.DataFrame) -> dict | None:
    """Three-bar reversal/continuation patterns the single-bar signal misses:
    morning/evening star, three white soldiers / three black crows."""
    if len(hist) < 3:
        return None
    o = hist["Open"].iloc[-3:].to_numpy(dtype=float)
    c = hist["Close"].iloc[-3:].to_numpy(dtype=float)
    body = np.abs(c - o)
    avg_body = body.mean() or 1e-9

    # Three white soldiers — three rising green candles, each opening within
    # the prior body and closing near its high.
    if all(c[i] > o[i] for i in range(3)) and c[2] > c[1] > c[0] \
       and o[1] > o[0] and o[2] > o[1]:
        return _mk("Multi-bar Candle", "bullish",
                   "Three white soldiers — three strong up days, momentum building")
    # Three black crows
    if all(c[i] < o[i] for i in range(3)) and c[2] < c[1] < c[0] \
       and o[1] < o[0] and o[2] < o[1]:
        return _mk("Multi-bar Candle", "bearish",
                   "Three black crows — three strong down days, momentum breaking")
    # Morning star — long red, small-body gap-down, long green closing into bar 1
    if c[0] < o[0] and body[0] > avg_body and body[1] < avg_body * 0.5 \
       and c[2] > o[2] and c[2] > (o[0] + c[0]) / 2:
        return _mk("Multi-bar Candle", "bullish",
                   "Morning star — bottoming reversal after a down leg")
    # Evening star — long green, small-body, long red closing into bar 1
    if c[0] > o[0] and body[0] > avg_body and body[1] < avg_body * 0.5 \
       and c[2] < o[2] and c[2] < (o[0] + c[0]) / 2:
        return _mk("Multi-bar Candle", "bearish",
                   "Evening star — topping reversal after an up leg")
    return None


# ── master ────────────────────────────────────────────────────────────────────
_SIGNAL_FUNCTIONS = [
    signal_ma_cross,
    signal_price_vs_mas,
    signal_macd,
    signal_stochastic,
    signal_bollinger,
    signal_atr_regime,
    signal_support_resistance,
    signal_breakout,
    signal_obv,
    signal_volume_confirmation,
    signal_candles,
    signal_rsi_divergence,
    signal_obv_divergence,
    signal_trend_channel,
    signal_multibar_candles,
]

# Per-signal weights, set from the 30/60/90-day market-relative backtest in
# validate_chart_signals.py against the Nifty 500. The numbers in the comments
# are the average per-signal edge (bullish-bucket excess return minus
# bearish-bucket excess return) across the three lookbacks.
#
# Positive weight → bullish verdict adds to score, bearish subtracts.
# Negative weight → signal is contrarian (false-breakout phenomenon).
# Zero weight     → signal is descriptive only; doesn't affect score.
SIGNAL_WEIGHTS: dict[str, int] = {
    "Volume":             +3,   # edge avg +9.9 across 30/60/90d
    "Stochastic":         +3,   # edge avg +7.5 — oversold bounces are real
    "Bollinger":          +2,   # edge avg +6.0 — band position predictive
    "MACD":               +1,   # edge avg +1.6 — weak but consistent positive
    "Breakout":           -2,   # edge avg -5.0 — false-breakout in Indian small/mid caps
    "Candle":              0,   # 5-10d signal tested on wrong horizon — drop
    "MA Cross":            0,   # edge ~0 — describes state, no forward predictive
    "Price vs MAs":        0,   # edge ~0 — same
    "OBV":                 0,   # edge ~0 — too noisy across windows
    "Volatility":          0,   # sample size too small to weight
    "Support/Resistance":  0,   # sample size too small to weight
    # chart-read v2 — display-only until a fresh backtest measures their edge
    "RSI Divergence":      0,
    "OBV Divergence":      0,
    "Trend Channel":       0,
    "Multi-bar Candle":    0,
}


def _weighted_bonus(signals: list[dict]) -> int:
    """Sum each signal's (weight × verdict-direction). Caution counts as half
    a bearish hit. Final value clipped to ±10 so the chart bonus can't dominate
    the factor sum."""
    total = 0.0
    for s in signals:
        w = SIGNAL_WEIGHTS.get(s["name"], 0)
        if w == 0:
            continue
        v = s["verdict"]
        if v == "bullish":
            total += w
        elif v == "bearish":
            total -= w
        elif v == "caution":
            # Caution flags overextended states — treat as half-bearish
            total -= w * 0.5
    return max(-10, min(10, round(total)))


def analyze_chart(hist: pd.DataFrame) -> dict:
    """Run every signal function; return rollup + per-signal list."""
    if hist is None or hist.empty:
        return {"signals": [], "bullish_count": 0, "bearish_count": 0,
                "neutral_count": 0, "net": 0, "verdict": "neutral", "score_bonus": 0}

    signals: list[dict] = []
    for fn in _SIGNAL_FUNCTIONS:
        try:
            sig = fn(hist)
        except Exception:
            sig = None
        if sig:
            signals.append(sig)

    b = sum(1 for s in signals if s["verdict"] == "bullish")
    r = sum(1 for s in signals if s["verdict"] == "bearish")
    n = sum(1 for s in signals if s["verdict"] in ("neutral", "caution"))
    net = b - r

    # Score-bonus + final verdict come from the weighted formula, not raw counts.
    # See SIGNAL_WEIGHTS above for the empirical basis.
    bonus = _weighted_bonus(signals)
    if bonus >= 3:
        verdict = "bullish"
    elif bonus <= -3:
        verdict = "bearish"
    else:
        verdict = "neutral"

    return {
        "signals":       signals,
        "bullish_count": b,
        "bearish_count": r,
        "neutral_count": n,
        "net":           net,
        "verdict":       verdict,
        "score_bonus":   bonus,
    }
