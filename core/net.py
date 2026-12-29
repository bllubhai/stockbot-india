"""
Polite downloads, shared by everything that talks to the internet.

One rule matters most: *"the site refused"* and *"there is no such company"* are
different answers. The old scan mixed them up, so when Yahoo blocked it halfway,
900 good companies were saved as if they had no data. Here a refusal always
raises ``Blocked`` (after waiting and trying again), and callers must not save it.
"""

from __future__ import annotations

import threading
import time
from urllib.parse import urlsplit

import requests

BROWSER = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}

# Seconds to leave between two requests to the same site.
GAPS = {
    "www.nseindia.com": 0.5,
    "nsearchives.nseindia.com": 0.25,
    "www.screener.in": 1.2,
    "news.google.com": 0.5,
}
_DEFAULT_GAP = 0.2
_WAITS = (2, 6, 15)                       # pauses before trying again
_BUSY = {429, 500, 502, 503, 504}


class Unavailable(RuntimeError):
    """The site could not be reached. Says nothing about the company asked for."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class Blocked(Unavailable):
    """The site told us to slow down or refused us."""


_next_at: dict[str, float] = {}
_gap_lock = threading.Lock()
_local = threading.local()
_seed_lock = threading.Lock()
_cookies = requests.cookies.RequestsCookieJar()
_seeded_at = 0.0


def wait_turn(host: str, gap: float | None = None) -> None:
    """Sleep until this thread may call ``host`` again. Shared by all threads."""
    gap = GAPS.get(host, _DEFAULT_GAP) if gap is None else gap
    with _gap_lock:
        now = time.monotonic()
        at = max(now, _next_at.get(host, 0.0))
        _next_at[host] = at + gap
    if at > now:
        time.sleep(at - now)


def _session() -> requests.Session:
    if not hasattr(_local, "session"):
        _local.session = requests.Session()
        _local.session.headers.update(BROWSER)
    return _local.session


def _seed_nse(force: bool = False) -> None:
    """NSE's data pages want the cookies its normal pages hand out."""
    global _seeded_at
    with _seed_lock:
        if not force and time.monotonic() - _seeded_at < 900 and len(_cookies):
            return
        for page in ("https://www.nseindia.com/reports/asm", "https://www.nseindia.com/"):
            try:
                wait_turn("www.nseindia.com")
                r = _session().get(page, headers={"Accept": "text/html,*/*"}, timeout=15)
                _cookies.update(r.cookies)
                if r.status_code == 200:
                    break
            except requests.RequestException:
                continue
        _seeded_at = time.monotonic()


def get(url: str, *, params=None, headers: dict | None = None, timeout: float = 20,
        gap: float | None = None, waits=_WAITS) -> requests.Response:
    """GET a page. Returns any real answer, including 404. Raises ``Blocked`` or
    ``Unavailable`` once patience runs out."""
    host = urlsplit(url).netloc
    nse_api = host == "www.nseindia.com" and "/api/" in url
    if nse_api:
        _seed_nse()
    reseeded = False
    last: Unavailable | None = None
    attempt = 0
    while True:
        wait_turn(host, gap)
        try:
            r = _session().get(url, params=params, timeout=timeout,
                               headers=headers or {},
                               cookies=_cookies if host.endswith("nseindia.com") else None)
        except requests.RequestException as e:
            last = Unavailable(f"{host} could not be reached ({type(e).__name__})")
        else:
            if r.status_code in (401, 403):
                if nse_api and not reseeded:
                    reseeded = True
                    _seed_nse(force=True)
                    continue
                raise Blocked(f"{host} refused the request ({r.status_code})", r.status_code)
            if r.status_code not in _BUSY:
                return r
            last = Blocked(f"{host} is busy or limiting us ({r.status_code})", r.status_code)
        if attempt >= len(waits):
            raise last
        time.sleep(waits[attempt])
        attempt += 1


def nse_json(url: str, *, params=None, referer: str = "https://www.nseindia.com/",
             timeout: float = 20):
    """JSON from one of NSE's data pages."""
    r = get(url, params=params, timeout=timeout,
            headers={"Accept": "application/json", "Referer": referer})
    if r.status_code != 200:
        raise Unavailable(f"NSE answered {r.status_code}", r.status_code)
    try:
        return r.json()
    except ValueError as e:
        raise Blocked("NSE sent a web page instead of data") from e
