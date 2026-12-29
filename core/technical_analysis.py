"""
What someone who reads share charts would notice, in plain sentences.

For reading only. Nothing here changes BUY or DON'T BUY: when these signals were
tested on months they had not been fitted to, they did not predict anything.

Works on daily prices alone (Open, High, Low, Close and, where known, Volume). It
expects prices that are corrected for splits, as ``prices.history`` hands them out,
and complete trading days: half a day's trading would look like a quiet day.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from core.factors import grouped

# Ordinary stocks can't move more than 20% in a day on NSE, so a bigger step is either
# rare news or a change of the company itself, such as a demerger nobody corrected for.
_STEP_DOWN, _STEP_UP = -0.30, 0.45
_FEWEST_DAYS = 30
_FRESH = 8                                 # a turning point older than this says nothing about now

# Warnings first, so that a page showing only a few lines can't hide them.
_ORDER = ("bearish", "caution", "bullish", "neutral")


def analyze_chart(hist: pd.DataFrame | None) -> dict:
    """``{"signals": [{"name", "verdict", "message"}], "summary"}``, warnings first."""
    bars = _clean(hist)
    bars, step = _after_last_step(bars)
    signals = [step] if step else []
    if len(bars) >= _FEWEST_DAYS:
        signals += [s for s in (look(bars) for look in _LOOKS) if s]
    signals.sort(key=lambda s: (s is not step, _ORDER.index(s["verdict"])))
    return {"signals": signals, "summary": _summary(signals, len(bars), step is not None)}


def rsi(close: pd.Series, days: int = 14) -> pd.Series:
    """Wilder's RSI, the one charting sites show: 0 to 100, how much of the recent movement
    was upwards. 100 when the price only rose, missing when it did not move at all."""
    move = close.diff()
    up = move.clip(lower=0).ewm(alpha=1 / days, adjust=False).mean()
    down = (-move).clip(lower=0).ewm(alpha=1 / days, adjust=False).mean()
    return 100 * up / (up + down)


# ── getting the prices ready ─────────────────────────────────────────────────
def _clean(hist) -> pd.DataFrame:
    """Only days with a complete price. One blank day would spoil every average it is in."""
    columns = ["Open", "High", "Low", "Close", "Volume"]
    if hist is None or not len(hist) or not {"Open", "High", "Low", "Close"} <= set(hist.columns):
        return pd.DataFrame(columns=columns, dtype=float)
    bars = hist.reindex(columns=columns).astype(float)
    whole = (bars[columns[:4]] > 0).all(axis=1)
    return bars[whole].sort_index()


def _after_last_step(bars: pd.DataFrame) -> tuple[pd.DataFrame, dict | None]:
    """Keep only the days after the last enormous one-day move, and say so. Averages that
    mix prices from before and after it would describe two different companies."""
    move = bars["Close"].pct_change()
    steps = np.flatnonzero((move <= _STEP_DOWN) | (move >= _STEP_UP))
    if not len(steps):
        return bars, None
    at = int(steps[-1])
    size, day = move.iloc[at], bars.index[at]
    when = f", on {day.day} {day:%b %Y}" if isinstance(day, pd.Timestamp) else ""
    message = (f"The price {'fell' if size < 0 else 'rose'} {abs(size):.0%} in one day{when}. That can be real news, or a "
               "change such as part of the company being split off. Older prices can't be compared, so only the days "
               "since then are read here.")
    return bars.iloc[at:], _signal("One huge move", "caution", message)


def _signal(name: str, verdict: str, message: str) -> dict:
    return {"name": name, "verdict": verdict, "message": message}


def _summary(signals: list[dict], days: int, stepped: bool) -> str:
    if days < _FEWEST_DAYS:
        since = " since that huge move" if stepped else ""
        return f"There are only {days} trading days{since}, which is too few to read a chart."
    count = {v: sum(s["verdict"] == v for s in signals) for v in _ORDER}
    parts = [_count(count["bullish"], "good sign"), _count(count["bearish"], "bad sign"), _count(count["caution"], "warning")]
    return f"The chart shows {parts[0]}, {parts[1]} and {parts[2]}. Charts only describe the past, so this does not change the answer."


def _count(n: int, what: str) -> str:
    return f"{n or 'no'} {what}{'' if n == 1 else 's'}"


def _price(value: float) -> str:
    """Exact enough that a price and the average just under it don't look the same."""
    return f"₹{value:.2f}" if value < 100 else f"₹{value:.1f}" if value < 1000 else f"₹{grouped(value)}"


def _days_ago(n: int) -> str:
    return "on the last trading day" if n == 0 else "1 trading day ago" if n == 1 else f"{n} trading days ago"


def _average(bars: pd.DataFrame, days: int) -> float | None:
    return float(bars["Close"].iloc[-days:].mean()) if len(bars) >= days else None


def _long_trend_is_up(bars: pd.DataFrame) -> bool:
    average = _average(bars, 200)
    return average is not None and bars["Close"].iloc[-1] > average


def _came_from(bars: pd.DataFrame, end: int = -1) -> int:
    """+1 when the price was rising into the bar at ``end``, -1 when it was falling, else 0.
    A reversal pattern means nothing without something to reverse."""
    before = bars["Close"].iloc[:end]
    if len(before) < 8:
        return 0
    change = before.iloc[-1] / before.iloc[-8] - 1
    return 1 if change > 0.02 else -1 if change < -0.02 else 0


# ── the longer trend ─────────────────────────────────────────────────────────
def _averages_cross(bars):
    if len(bars) < 200:
        return None
    close = bars["Close"]
    gap = (close.rolling(50).mean() - close.rolling(200).mean()).dropna()
    above = gap > 0
    recent = above.iloc[-31:]
    turned = np.flatnonzero(recent.to_numpy()[1:] != recent.to_numpy()[:-1])
    if len(turned):
        when = _days_ago(len(recent) - 2 - int(turned[-1]))
        if above.iloc[-1]:
            return _signal("Longer trend", "bullish", f"The average price of 50 days rose above the average of 200 days {when}. "
                                                      "Many people read that as the start of a longer rise.")
        return _signal("Longer trend", "bearish", f"The average price of 50 days fell below the average of 200 days {when}. "
                                                  "Many people read that as the start of a longer fall.")
    if above.iloc[-1]:
        return _signal("Longer trend", "bullish", "The longer trend is up: the average price of the last 50 days is above that of the last 200.")
    return _signal("Longer trend", "bearish", "The longer trend is down: the average price of the last 50 days is below that of the last 200.")


def _against_averages(bars):
    price, short, long = float(bars["Close"].iloc[-1]), _average(bars, 50), _average(bars, 200)
    if short is None:
        return None
    if long is None:
        side = "above" if price > short else "below"
        return _signal("Price and its average", "bullish" if price > short else "bearish",
                       f"At {_price(price)} the price is {side} its average of the last 50 trading days ({_price(short)}).")
    if price > short and price > long:
        return _signal("Price and its average", "bullish",
                       f"At {_price(price)} the price is above its average of the last 50 days ({_price(short)}) and of the last 200 ({_price(long)}).")
    if price <= short and price <= long:
        return _signal("Price and its average", "bearish",
                       f"At {_price(price)} the price is below its average of the last 50 days ({_price(short)}) and of the last 200 ({_price(long)}).")
    what = "a dip in a longer rise" if price > long else "a bounce in a longer fall"
    return _signal("Price and its average", "neutral",
                   f"The price is {'below' if price > long else 'above'} its 50-day average but {'above' if price > long else 'below'} its 200-day average: {what}.")


def _path(bars, days: int = 90):
    """A straight line through 90 days, and where the price is now compared with it."""
    if len(bars) < days:
        return None
    close = bars["Close"].iloc[-days:].to_numpy()
    x = np.arange(days)
    slope, start = np.polyfit(x, close, 1)
    line = slope * x + start
    spread = (close - line).std()
    if spread <= 0 or line[0] <= 0:
        return None
    place = (close[-1] - line[-1]) / (2 * spread)      # -1 and +1 are the edges of the usual band
    grew = slope * (days - 1) / close.mean() * 100
    if grew > 5:
        if place < -1:
            return _signal("90-day path", "bearish", "The price has dropped clearly below the rising path it followed for 90 trading days.")
        if place <= -0.7:
            verdict, end = ("neutral", "while the longer trend is still up") if _long_trend_is_up(bars) else ("caution", "and it is below its 200-day average")
            return _signal("90-day path", verdict, f"The price is at the low end of its rising path of the last 90 trading days, {end}.")
        if place >= 0.7:
            return _signal("90-day path", "caution", "The price is at the high end of its rising path of the last 90 trading days, so a pause is common.")
        return _signal("90-day path", "bullish", f"The price has followed a rising path for 90 trading days (about {grew:.0f}% up).")
    if grew < -5:
        if place > 1:
            return _signal("90-day path", "bullish", "The price has climbed clearly above the falling path it followed for 90 trading days.")
        return _signal("90-day path", "bearish", f"The price has followed a falling path for 90 trading days (about {-grew:.0f}% down).")
    return _signal("90-day path", "neutral", "The price has moved sideways for 90 trading days.")


# ── speed and stretch ────────────────────────────────────────────────────────
def _speed(bars):
    """MACD: is the short average pulling away from the longer one?"""
    if len(bars) < 60:
        return None
    close = bars["Close"]
    fast = close.ewm(span=12, adjust=False).mean() - close.ewm(span=26, adjust=False).mean()
    gap = (fast - fast.ewm(span=9, adjust=False).mean()).iloc[-10:]
    now, speed = gap.iloc[-1], fast.iloc[-1]
    if now > 0 and gap.min() < 0:
        return _signal("Speed", "bullish", "The price picked up speed in the last 10 trading days (MACD turned up).")
    if now < 0 and gap.max() > 0:
        return _signal("Speed", "bearish", "The price lost speed in the last 10 trading days (MACD turned down).")
    if now > 0 and speed > 0:
        return _signal("Speed", "bullish", "The price is rising, and faster than before (MACD).")
    if now < 0 and speed < 0:
        return _signal("Speed", "bearish", "The price is falling, and faster than before (MACD).")
    return _signal("Speed", "neutral", "The price has no clear speed in either direction (MACD).")


def _stretch(bars):
    """Far from its recent average. A price that fell far is a warning, never good news:
    tested against all stocks on the same dates, such stocks did no better than the rest."""
    close = bars["Close"].iloc[-20:]
    spread = close.std()
    if not spread > 0:
        return None
    place = (close.iloc[-1] - close.mean()) / spread
    if place > 2:
        return _signal("Stretch", "caution", "The price is unusually high compared with the last 20 trading days, so a pause is common.")
    if place < -2:
        return _signal("Stretch", "caution", "The price is unusually low compared with the last 20 trading days. That alone does not make it "
                                             "cheap: falling prices often keep falling.")
    high, low = bars["High"].iloc[-14:].max(), bars["Low"].iloc[-14:].min()
    if high <= low:
        return None
    part = (bars["Close"].iloc[-1] - low) / (high - low)
    where = "near the top" if part > 0.8 else "near the bottom" if part < 0.2 else "in the middle"
    return _signal("Stretch", "neutral", f"The price is {where} of its range of the last 14 trading days.")


def _daily_moves(bars):
    """Measured in percent. In rupees, a stock that doubled would look twice as wild."""
    if len(bars) < 60:
        return None
    before = bars["Close"].shift()
    reach = pd.concat([bars["High"], before], axis=1).max(axis=1) - pd.concat([bars["Low"], before], axis=1).min(axis=1)
    size = (reach / before * 100).rolling(14).mean().iloc[-252:]
    now, usual = size.iloc[-1], size.median()
    if not usual > 0:
        return None
    if now / usual > 1.5:
        return _signal("Daily moves", "caution", f"It moves far more than usual: about {now:.1f}% between a day's low and high, against {usual:.1f}% normally.")
    if now / usual < 0.7:
        return _signal("Daily moves", "neutral", f"It is quieter than usual: about {now:.1f}% between a day's low and high, against {usual:.1f}% normally.")
    return _signal("Daily moves", "neutral", f"It moves as much as usual: about {now:.1f}% between a day's low and high.")


# ── levels ───────────────────────────────────────────────────────────────────
def _turning_points(values: pd.Series, lows: bool, reach: int = 3) -> list[int]:
    """Positions of the lows (or highs) of the days around them."""
    v = values.to_numpy() if lows else -values.to_numpy()
    return [i for i in range(reach, len(v) - reach) if v[i] == v[i - reach:i + reach + 1].min() and v[i] < v[i - 1]]


def _levels(bars):
    part = bars.iloc[-66:]
    price = float(part["Close"].iloc[-1])
    highs = [part["High"].iloc[i] for i in _turning_points(part["High"], lows=False)]
    lows = [part["Low"].iloc[i] for i in _turning_points(part["Low"], lows=True)]
    said = [f"up near {_price(low)} ({1 - low / price:.0%} lower)" for low in sorted(x for x in lows if x < price * 0.99)[-1:]]
    said += [f"down near {_price(high)} ({high / price - 1:.0%} higher)" for high in sorted(x for x in highs if x > price * 1.01)[:1]]
    return _signal("Nearby levels", "neutral", f"In the last 3 months it turned {' and '.join(said)}.") if said else None


def _thirty_days(bars):
    if len(bars) < 31:
        return None
    before = bars.iloc[-31:-1]
    high, low, price = float(before["High"].max()), float(before["Low"].min()), float(bars["Close"].iloc[-1])
    busy = _busy(bars)
    crowd = f", with {busy:.1f} times the usual trading" if busy is not None and busy >= 1.5 else ""
    if price > high:
        quiet = "" if crowd or busy is None else ". Trading was not much higher than usual, so it may not last"
        return _signal("30-day range", "bullish", f"The price closed above its highest point of the 30 trading days before ({_price(high)}){crowd}{quiet}.")
    if price < low:
        return _signal("30-day range", "bearish", f"The price closed below its lowest point of the 30 trading days before ({_price(low)}){crowd}.")
    if price < low * 1.02:
        return _signal("30-day range", "caution", f"The price is close to its lowest point of the last 30 trading days ({_price(low)}).")
    if price > high * 0.98:
        return _signal("30-day range", "neutral", f"The price is close to its highest point of the last 30 trading days ({_price(high)}).")
    return None


# ── trading volume ───────────────────────────────────────────────────────────
def _busy(bars) -> float | None:
    """The last day's trading compared with the 20 days before it."""
    usual, last = bars["Volume"].iloc[-21:-1].mean(), bars["Volume"].iloc[-1]
    return float(last / usual) if len(bars) >= 21 and usual > 0 and last >= 0 else None


def _last_day(bars):
    busy = _busy(bars)
    move = (bars["Close"].iloc[-1] / bars["Close"].iloc[-2] - 1) * 100
    if busy is None or busy < 2 or abs(move) < 0.1:
        return None
    way, verdict = ("rose", "bullish") if move > 0 else ("fell", "bearish")
    return _signal("Last day's trading", verdict, f"On the last trading day the price {way} {abs(move):.1f}% with {busy:.1f} times the usual trading.")


def _buyers_or_sellers(bars):
    """How much of the trading happened on rising days. Compared with all trading in the
    same days, so it does not depend on where the price history happens to begin."""
    move, volume = bars["Close"].diff().iloc[-20:], bars["Volume"].iloc[-20:]
    total = volume[move != 0].sum()
    if len(bars) < 21 or volume.isna().any() or not total > 0:
        return None
    rising = volume[move > 0].sum() / total
    if rising >= 0.625:
        return _signal("Who is busier", "bullish", f"Over the last 20 trading days, {rising:.0%} of the trading was on days when the price rose.")
    if rising <= 0.375:
        return _signal("Who is busier", "bearish", f"Over the last 20 trading days, {1 - rising:.0%} of the trading was on days when the price fell.")
    return _signal("Who is busier", "neutral", "Over the last 20 trading days, rising and falling days had about the same amount of trading.")


# ── tiring moves ─────────────────────────────────────────────────────────────
def _tiring(bars, measure: pd.Series, name: str, low_text: str, high_text: str, days: int = 40):
    """The price reached a new extreme while ``measure`` did not go along. Both sides are
    checked and the newer one counts, and only while it is fresh."""
    if len(bars) < days + 15:
        return None
    part, m = bars.iloc[-days:], measure.iloc[-days:].to_numpy()
    found = []
    for lows, column in ((True, "Low"), (False, "High")):
        turns = _turning_points(part[column], lows)
        if len(turns) < 2 or days - 1 - turns[-1] > _FRESH:
            continue
        a, b = turns[-2:]
        price, gap = part[column].to_numpy(), m[b] - m[a]
        if lows and price[b] < price[a] and gap > 0:
            found.append((b, _signal(name, "bullish", low_text.format(m[a], m[b]))))
        elif not lows and price[b] > price[a] and gap < 0:
            found.append((b, _signal(name, "bearish", high_text.format(m[a], m[b]))))
    return max(found, key=lambda f: f[0])[1] if found else None


def _tiring_strength(bars):
    return _tiring(bars, rsi(bars["Close"]).round(), "Selling or buying is tiring",
                   "The price made a new low, but the selling was weaker than at the low before (RSI {:.0f}, then {:.0f}).",
                   "The price made a new high, but the buying was weaker than at the high before (RSI {:.0f}, then {:.0f}).")


def _tiring_volume(bars):
    if bars["Volume"].isna().any():
        return None
    flow = (np.sign(bars["Close"].diff()).fillna(0) * bars["Volume"]).cumsum()
    return _tiring(bars, flow, "Trading does not follow the price",
                   "The price made a new low, but since the low before it more shares were traded on rising days than on falling days.",
                   "The price made a new high, but since the high before it more shares were traded on falling days than on rising days.")


# ── shapes of the last days ──────────────────────────────────────────────────
def _last_candle(bars):
    if len(bars) < 10:
        return None
    o, h, l, c = bars[["Open", "High", "Low", "Close"]].iloc[-1]
    o1, c1 = bars[["Open", "Close"]].iloc[-2]
    size, body = h - l, abs(c - o)
    if size <= 0:
        return None
    above, below, before = h - max(o, c), min(o, c) - l, _came_from(bars)
    if before < 0 and c1 < o1 and c > o and c >= o1 and o <= c1:
        return _signal("Last day's shape", "bullish", "After falling for days, the price won back more than the whole fall of the day before.")
    if before > 0 and c1 > o1 and c < o and c <= o1 and o >= c1:
        return _signal("Last day's shape", "bearish", "After rising for days, the price lost more than the whole rise of the day before.")
    if before < 0 and body < 0.35 * size and below >= 2 * body and above <= body:
        return _signal("Last day's shape", "bullish", "After falling for days, the price dropped again but recovered before the close: buyers came back.")
    if before > 0 and body < 0.35 * size and above >= 2 * body and below <= body:
        return _signal("Last day's shape", "bearish", "After rising for days, the price jumped but gave it all back before the close: sellers came in.")
    return None


def _three_days(bars):
    if len(bars) < 12:
        return None
    last = bars.iloc[-3:]
    o, h, l, c = (last[k].to_numpy() for k in ("Open", "High", "Low", "Close"))
    size, body = h - l, c - o
    if (size <= 0).any():
        return None
    strong, end = np.abs(body) >= 0.5 * size, (c - l) / size
    if (strong & (body > 0) & (end >= 0.75)).all() and c[0] < c[1] < c[2]:
        return _signal("Last three days", "bullish", "Three strong rising days in a row, each closing near its high.")
    if (strong & (body < 0) & (end <= 0.25)).all() and c[0] > c[1] > c[2]:
        return _signal("Last three days", "bearish", "Three strong falling days in a row, each closing near its low.")
    usual = (bars["Close"] - bars["Open"]).abs().iloc[-23:-3].mean()
    before, middle = _came_from(bars, end=-2), (o[0] + c[0]) / 2
    if abs(body[0]) > usual > 2 * abs(body[1]):
        if before < 0 and body[0] < 0 < body[2] and c[2] > middle:
            return _signal("Last three days", "bullish", "After falling for days, the price paused and then won back most of its last big fall.")
        if before > 0 and body[2] < 0 < body[0] and c[2] < middle:
            return _signal("Last three days", "bearish", "After rising for days, the price paused and then lost most of its last big rise.")
    return None


_LOOKS = (_averages_cross, _against_averages, _path, _speed, _stretch, _thirty_days, _last_day, _buyers_or_sellers,
          _tiring_strength, _tiring_volume, _last_candle, _three_days, _daily_moves, _levels)
