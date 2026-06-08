"""
Market Timer - Tracks NSE/BSE open/close and triggers analysis
NSE Hours: 9:15 AM - 3:30 PM IST (Mon-Fri)
Pre-market: 9:00 AM - 9:15 AM
Post-market: 3:30 PM - 4:00 PM
"""

from datetime import datetime, time
import pytz

IST = pytz.timezone("Asia/Kolkata")

NSE_OPEN  = time(9, 15)
NSE_CLOSE = time(15, 30)
PRE_OPEN  = time(9, 0)
POST_CLOSE = time(16, 0)

def get_ist_now() -> datetime:
    return datetime.now(IST)

def is_market_day() -> bool:
    now = get_ist_now()
    return now.weekday() < 5  # Mon-Fri

def market_status() -> dict:
    now = get_ist_now()
    t = now.time()
    day_ok = is_market_day()

    if not day_ok:
        return {
            "status": "CLOSED",
            "label": "🔴 Weekend - Market Closed",
            "color": "red",
            "is_open": False,
        }

    if t < PRE_OPEN:
        return {
            "status": "PRE_OPEN",
            "label": "🟡 Before Market Hours",
            "color": "yellow",
            "is_open": False,
        }
    elif PRE_OPEN <= t < NSE_OPEN:
        return {
            "status": "PRE_MARKET",
            "label": "🟠 Pre-Market Session (9:00–9:15 AM)",
            "color": "orange",
            "is_open": False,
        }
    elif NSE_OPEN <= t < NSE_CLOSE:
        return {
            "status": "OPEN",
            "label": "🟢 NSE/BSE LIVE - Market Open",
            "color": "green",
            "is_open": True,
        }
    elif NSE_CLOSE <= t < POST_CLOSE:
        return {
            "status": "POST_MARKET",
            "label": "🟠 Post-Market Session (3:30–4:00 PM)",
            "color": "orange",
            "is_open": False,
        }
    else:
        return {
            "status": "CLOSED",
            "label": "🔴 Market Closed for Today",
            "color": "red",
            "is_open": False,
        }

def get_schedule_times() -> list:
    """Return analysis trigger times (IST)"""
    return [
        ("09:00", "Pre-Market Scan - Early signals before open"),
        ("09:20", "Market Open Scan - First 5 min post-open"),
        ("11:30", "Mid-Morning Scan - Trend confirmation"),
        ("13:00", "Afternoon Scan - Post-lunch momentum"),
        ("15:15", "Pre-Close Scan - Last 15 min of session"),
        ("15:45", "Post-Close Scan - EOD summary"),
        ("19:00", "Evening Scan - Next-day preparation"),
    ]
