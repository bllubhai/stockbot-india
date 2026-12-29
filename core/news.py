"""
Recent headlines about one company, from Google News.

A news search returns a lot that is not news: pages that only show a share price, lists
of "stocks to buy today", years-old articles, and stories about another company with a
similar name. All of that is left out. What stays gets a date and a good, bad or neutral
label (``core/sentiment.py``).

News is shown beside BUY or DON'T BUY and never changes it.

Thread-safe. ``headlines()`` never raises: when Google can't be reached it hands out what
was saved before, and ``checked()`` tells whether anyone looked at all.
"""

from __future__ import annotations

import re
import threading
from datetime import datetime, timedelta, timezone

from core import paths
from core.sentiment import mood

_FEED = "https://news.google.com/rss/search"
_DAYS = 30
_MOST = 12
_PER_DAY = 3                               # one big story must not push out the rest of the month
_FORGET_AFTER_DAYS = 45                    # a company nobody looked at for this long is dropped from the file

_LEGAL = {"limited", "ltd", "the", "private", "pvt", "company", "co", "corporation", "corp", "inc", "plc", "india", "and"}
_COMMON = {"industries", "enterprises", "technologies", "technology", "services", "finance", "financial", "holdings", "international",
           "engineering", "infrastructure", "projects", "products", "solutions", "systems", "energy", "power", "global", "group", "bank"}

# Social media, and sites that let a program write a page about every share price move.
_NOT_PAPERS = {"facebook", "linkedin", "instagram", "youtube", "x.com", "reddit", "marketsmojo", "univest", "multibagg ai",
               "equitypandit", "traders union", "stockiq", "howl.link"}

# A page that exists every day, whatever happens, is not news. Neither are tips.
_NOT_NEWS = re.compile(r"""
    \b(?:share|stock)s?(?:/share|/stock)?\ price\s*(?:,|-|–|\||:|today|live|nse|bse|chart|quote|history|target|forecast|analysis|highlights|$)
  | \bstock\ price\ (?:&|and)\ chart\b | \bprice,?\ (?:news,?\ )?quote\b | \blive\ quotes?\b | \bmarket\ cap\s*[–-]
  | \b(?:share|stock)\ price,\ (?:fundamentals|financials) | \bfundamentals\ (?:&|and)\ ratios\b | \btechnical\ analysis\b
  | \binvestor\ analysis\b | \bhistorical\ (?:data|prices)\b | \boption\ chain\b | \bshareholding\ pattern\b
  | \boutlook\ for\ the\ week\b | \bis\ rated\b.{0,20}\b(?:buy|sell|hold)\b | \bmojo\b
  | \bstocks?\ (?:to\ (?:buy|watch|sell|track)|in\ (?:news|focus)\ today|recommendations?)\b | \b(?:buy,?\ sell,?\ or\ hold|buy\ or\ sell)\b\s*:
  | \btrade\ spotlight\b | \btop\ \d+\b.{0,40}\bstocks\b | \bask\ profit\b | \bhow\ should\ you\ trade\b | \bprice\ target\ (?:20\d\d|for)\b
  | \bshare\ price\ analysis\b | \bvs\.?\ .{0,60}\b(?:returns|p/e|roe|compared|better|share)\b | \bmultibagger\b
  | \bwhich\b.{0,60}\b(?:stock|share)\b.{0,40}\b(?:better|buy|prefer)\b | \bstock\ picks?\b | \bstocks?\ radar\b | \btop\ gainers\b
  | \brsi\b | \bopen\ interest\b | \btechnical\ (?:momentum|shifts?|signals?|indicators?)\b | \b(?:under|out)performs?\ (?:competitors|market|peers)\b
  | \bdisclosure\ under\ regulation\b | \btrading\ window\b | \bdemat\b
""", re.IGNORECASE | re.VERBOSE)
_MARKET_WORD = re.compile(r"\b(?:shares?|stocks?|ltd|limited|nse|bse|q[1-4]|results?|profit|revenue|orders?|dividend|buy-?back|promoters?|sebi|crore|cr|rupees|gst|tax|merger|stake|earnings|nclt)\b", re.IGNORECASE)

_lock = threading.Lock()


# ── what other modules use ───────────────────────────────────────────────────
def headlines(symbol: str, name: str, max_age_hours: float = 6) -> list[dict]:
    """News of the last 30 days about this company, newest first:
    ``[{"title", "source", "date", "url", "mood"}]``. Empty when there is none, and also
    when it could not be loaded: ``checked()`` tells the two apart."""
    symbol = paths.bare(symbol)
    saved = _read().get(symbol) or {}
    age = paths.age_hours(saved.get("checked_at"))
    if age is None or not 0 <= age <= max_age_hours:
        found = _search(symbol, name or symbol)
        if found is not None:
            saved = {"checked_at": paths.stamp(), "items": found}
            _save(symbol, saved)
    oldest = (paths.today_ist() - timedelta(days=_DAYS)).isoformat()
    return [item for item in saved.get("items") or [] if item["date"] >= oldest]


def checked(symbol: str) -> str | None:
    """When the news about this company was last looked up. None: never."""
    return (_read().get(paths.bare(symbol)) or {}).get("checked_at")


# ── asking Google ────────────────────────────────────────────────────────────
def _search(symbol: str, name: str) -> list[dict] | None:
    """The useful headlines, or None when Google could not be asked."""
    from core import net
    import feedparser

    words = _words(name) or [symbol]
    if len(words) > 1:
        query = f'"{" ".join(words)}"'
    else:                                  # a single word finds everything else with that word in it
        whole = re.sub(r"\s+(?:limited|ltd\.?)$", "", name.strip(), flags=re.IGNORECASE)
        whole = whole if " " in whole else f"{words[0]} Limited"
        query = f'"{whole}" OR "{words[0]} share" OR "{words[0]} shares"'
    try:
        answer = net.get(_FEED, params={"q": f"{query} when:{_DAYS}d", "hl": "en-IN", "gl": "IN", "ceid": "IN:en"}, waits=(2,))
    except net.Unavailable:
        return None
    feed = feedparser.parse(answer.content)
    # A blocked request can come back as an ordinary web page, which holds no feed.
    if answer.status_code != 200 or not feed.get("version"):
        return None
    return _useful(feed.entries, symbol, name)


def _useful(entries, symbol: str, name: str) -> list[dict]:
    about, own_words = _matcher(symbol, name), {symbol, *_words(name)}
    found = []
    for entry in entries:
        source = ((entry.get("source") or {}).get("title") or "").strip()
        title = " ".join((entry.get("title") or "").split())
        if source and title.endswith(f" - {source}"):
            title = title[:-len(source) - 3].rstrip()
        when = entry.get("published_parsed")
        if not title or not when:
            continue
        at = datetime(*when[:6], tzinfo=timezone.utc)
        if source.lower() in _NOT_PAPERS or not _in_english(title) or _NOT_NEWS.search(title) or not about(title):
            continue
        found.append((at, {"title": title, "source": source, "date": at.astimezone(paths.IST).date().isoformat(),
                           "url": entry.get("link") or "", "mood": mood(title, own_words)}))
    found.sort(key=lambda f: f[0], reverse=True)
    kept: list[dict] = []
    for _, item in found:
        same_day = sum(other["date"] == item["date"] for other in kept)
        if same_day < _PER_DAY and not any(_same_story(item["title"], other["title"]) for other in kept):
            kept.append(item)
    return kept[:_MOST]


def _in_english(title: str) -> bool:
    letters = [c for c in title if c.isalpha()]
    return sum(c.isascii() for c in letters) > 0.8 * len(letters)


# ── is it about this company? ────────────────────────────────────────────────
def _words(name: str) -> list[str]:
    """'The Tata Steel Limited' -> ['Tata', 'Steel']"""
    words = re.sub(r"\(.*?\)", " ", name).replace(",", " ").split()
    while words and words[-1].lower().strip(".") in _LEGAL - {"india", "and"}:
        words.pop()
    if words and words[0].lower() == "the":
        words.pop(0)
    return words


def _matcher(symbol: str, name: str):
    """A test for one headline. A full name of several words always counts. A single word
    ("Titan") or the symbol ("ACC") only counts next to a word from the stock market: it can
    mean something else, such as a cricket council."""
    words = _words(name)
    full = " ".join(words)
    longer = _longer_names(full, name)
    first = words[0] if words else ""
    alone = len(first) >= 4 and first.lower() not in _COMMON | _LEGAL and (len(words) == 1 or words[1].lower().strip(".") in _LEGAL | _COMMON)

    def about(title: str) -> bool:
        for other in longer:               # "State Bank of India" is not "Bank of India"
            title = re.sub(rf"\b{re.escape(other)}\b", " ", title, flags=re.IGNORECASE)
        if full and re.search(rf"(?<!\w){re.escape(full)}(?!\w)", title, re.IGNORECASE) and (len(words) > 1 or _MARKET_WORD.search(title)):
            return True
        if not _MARKET_WORD.search(title):
            return False
        single = [symbol] * (len(symbol) >= 3) + [first] * alone
        return any(re.search(rf"(?<!\w){re.escape(word)}(?!\w)", title) for word in single)
    return about


def _longer_names(full: str, name: str) -> list[str]:
    """The parts of other listed companies' names that contain ours, one word longer."""
    from core import universe

    inside = full.lower()
    out = set()
    for other in universe.all_stocks().values():
        theirs = _words(other.get("name") or "")
        text = " ".join(theirs).lower()
        if inside not in text or text == inside or (other.get("name") or "").lower() == name.lower():
            continue
        size = len(full.split())
        for i in range(len(theirs) - size + 1):
            if " ".join(theirs[i:i + size]).lower() == inside:
                if i:
                    out.add(" ".join(theirs[i - 1:i + size]))
                if i + size < len(theirs):
                    out.add(" ".join(theirs[i:i + size + 1]))
    return sorted(out, key=len, reverse=True)


def _same_story(one: str, other: str) -> bool:
    """Two papers often print the same agency story with a few words changed."""
    a, b = (set(re.findall(r"[a-z0-9]{3,}", t.lower())) for t in (one, other))
    return bool(a and b) and len(a & b) / min(len(a), len(b)) >= 0.7


# ── the saved headlines ──────────────────────────────────────────────────────
def _file() -> str:
    return paths.market("news.json")


def _read() -> dict:
    return paths.read_json(_file()) or {}


def _save(symbol: str, entry: dict) -> None:
    with _lock:
        # Read again first: another program may have saved other companies since.
        saved = {s: e for s, e in _read().items() if (paths.age_hours(e.get("checked_at")) or 0) < _FORGET_AFTER_DAYS * 24}
        saved[symbol] = entry
        try:
            paths.write_json(_file(), saved)
        except OSError:
            pass                           # not worth failing a page for: it is only looked up again
