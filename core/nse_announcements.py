"""
What companies tell NSE, in plain words.

A listed company must report orders, results, resignations, tax demands and trouble to
NSE. Most of it is routine paper. This module downloads the filings of all companies
together, keeps the ones an owner would want to know about and says what each one is.

Two mistakes are easy to make here and both would hurt:

- Reading trouble into a filing that says the trouble is over. "Penalty set aside" is
  good news, and so is a court cancelling an insolvency case.
- Trusting single words. A tax "Commissioner" is not a "commission", and a court that
  approves mergers is the same one that handles bankruptcies.

So the subject NSE files it under decides first, and words only refine it. Filings are
shown beside BUY or DON'T BUY and never change it.

Thread-safe. Only ``refresh()`` uses the internet.
"""

from __future__ import annotations

import html
import os
import re
import threading
from datetime import date, datetime, timedelta

from core import paths

_API = "https://www.nseindia.com/api/corporate-announcements"
_PAGE = "https://www.nseindia.com/companies-listing/corporate-filings-announcements"

_ASK_EVERY_HOURS = 6
_FIRST_LOOK = 14                           # days of ordinary filings loaded the first time
_KEEP = 30                                 # days an ordinary filing is kept
_SERIOUS_DAYS = 90
_VAGUE_DAYS = 30                           # an insolvency case that is really running files again every few weeks
_CHUNK = 7                                 # days per request, about 3,000 filings
_BIG_CRORE = 100                           # a tax demand below this rarely matters to an owner

_asking = threading.Lock()
_reading = threading.Lock()
_held: dict = {"mark": None, "saved": {}}


# ── what a filing can be: title, mood, does it matter? ───────────────────────
_KINDS = {
    "INSOLVENCY": ("Insolvency case (a court process for companies that can't pay their debts)", "bad", True),
    "INSOLVENCY_OVER": ("An insolvency case against it was stopped", "good", True),
    "DEFAULT": ("Did not pay a loan or interest on time", "bad", True),
    "FRAUD": ("Reported a fraud, an unpaid loan or an arrest", "bad", True),
    "FRAUD_BANK": ("Reported a fraud by a borrower, which banks do regularly", "neutral", False),
    "FORENSIC": ("A forensic audit, a special check of its accounts for fraud", "bad", True),
    "RAID": ("Searched by a crime-fighting agency", "bad", True),
    "TAX_SEARCH": ("Searched by the tax department", "bad", True),
    "AUDITOR": ("The firm that checks its accounts resigned", "bad", True),
    "AUDITOR_CHANGE": ("A new firm checks its accounts, a normal change", "neutral", False),
    "LATE": ("Its results are late", "bad", True),
    "HALTED": ("NSE is suspending trading in its shares", "bad", True),
    "PAUSE": ("Trading stops for a few days because its shares are being changed", "neutral", True),
    "WON": ("Won an order", "good", True),
    "GAVE_ORDER": ("Placed an order with a supplier", "neutral", False),
    "BUYBACK": ("Buying back its own shares", "good", True),
    "BUYBACK_DONE": ("Finished buying back its own shares", "neutral", False),
    "BONUS": ("Bonus shares: you get more shares, each worth less", "neutral", True),
    "SPLIT": ("Splitting its shares: you get more shares, each worth less", "neutral", True),
    "DIVIDEND": ("Paying a dividend, cash for shareholders", "good", True),
    "RESULTS": ("Published its results", "neutral", True),
    "STARTED": ("New capacity or a new plant", "good", True),
    "POSTPONED": ("A new plant is delayed", "bad", True),
    "TROUBLE": ("Work was disrupted (fire, strike, accident or computer attack)", "bad", True),
    "RESUMED": ("Work has started again after a disruption", "good", False),
    "CLOSED": ("Closing a unit or shop", "bad", True),
    "BOSS_LEFT": ("The chief executive, finance chief or chairman resigned", "bad", True),
    "BOSS_ENDS": ("The time of the chief executive, finance chief or chairman ends", "neutral", True),
    "LEFT": ("A director or manager is leaving", "neutral", False),
    "RATED_UP": ("Its credit rating was raised", "good", True),
    "RATED_DOWN": ("Its credit rating was cut", "bad", True),
    "RATED": ("News about its credit rating", "neutral", False),
    "TAX": ("Tax demand", "bad", False),
    "FINED": ("Fined or ordered to pay", "bad", False),
    "CASE": ("Court case or official order", "neutral", False),
    "CASE_WON": ("A case or demand against it was dropped", "good", False),
    "LICENCE": ("Got a licence or approval", "good", True),
    "LICENCE_LOST": ("Lost a licence or approval", "bad", True),
    "INSPECTED": ("A drug inspector found problems", "bad", True),
    "INSPECTED_OK": ("A drug inspector found no problems", "good", True),
    "WARNED": ("Warned by SEBI or a stock exchange", "bad", True),
    "BUYING": ("Buying another company or a stake in one", "neutral", True),
    "SELLING": ("Selling a part of its business", "neutral", True),
    "MERGER": ("Merger, split-up or restructuring", "neutral", True),
    "NEW_SHARES": ("Raising money by selling new shares", "neutral", True),
    "OPEN_OFFER": ("Someone offers to buy shares from the public (an open offer)", "neutral", True),
    "LEAVING": ("Plans to leave the stock exchange", "neutral", True),
    "LOANS": ("Settling or rearranging its loans", "neutral", True),
    "DEAL": ("Signed an agreement", "neutral", False),
    "RENAMED": ("Changed its name or symbol", "neutral", True),
    "ASKED": ("NSE asked why the price or trading jumped", "neutral", False),
    "RUMOUR": ("Answered a rumour or a news report", "neutral", False),
}

# NSE's own subject -> what it is. None: decide by the text.
_SUBJECTS = {
    "corporate insolvency resolution process": "INSOLVENCY", "liquidation": "INSOLVENCY", "winding up": "INSOLVENCY",
    "defaults on payment of interest/principal": "DEFAULT",
    "fraud/default/arrest": "FRAUD", "frauds/default by employees": "FRAUD",
    "initiation of forensic audit": "FORENSIC", "final forensic audit report": "FORENSIC",
    "resignation of statutory auditor": "AUDITOR", "change in auditors": "AUDITOR_CHANGE",
    "reasons for delayed/non-submission of financial results": "LATE", "suspension of trading": "HALTED",
    "bagging/receiving of orders/contracts": "WON", "awarding of order(s)/contract(s)": "GAVE_ORDER",
    "buyback": "BUYBACK", "public announcement - buyback of shares": "BUYBACK",
    "closure of buy back": "BUYBACK_DONE", "post buyback public announcement": "BUYBACK_DONE",
    "bonus": "BONUS", "stock split": "SPLIT", "dividend": "DIVIDEND",
    "capacity addition": "STARTED", "commencement of commercial production/operations": "STARTED",
    "postponement of commercial production/operations": "POSTPONED",
    "disruption of operations": "TROUBLE", "strikes/lockouts/disturbances": "TROUBLE", "closure of operations": "CLOSED",
    "resignation": "LEFT", "resignation of director/kmp/smp": "LEFT", "cessation": "LEFT",
    "credit rating": "RATED", "credit rating- new": "RATED", "credit rating- revision": "RATED", "credit rating- others": "RATED",
    "action(s) taken or orders passed": "CASE", "action(s) initiated or orders passed": "CASE",
    "pendency of litigation(s)/dispute(s) or the outcome impacting the company": "CASE",
    "delay/default in the payment of fines/penalties/dues etc. to authority": "CASE",
    "granting/withdrawal/surrender/cancellation/suspension of key licenses/ regulatory approvals": "LICENCE",
    "acquisition": "BUYING", "sale or disposal": "SELLING", "diversification/disinvestment": "SELLING",
    "amalgamation/merger": "MERGER", "scheme of arrangement": "MERGER", "demerger": "MERGER", "other restructuring": "MERGER",
    "qualified institutional placement": "NEW_SHARES", "preferential issue": "NEW_SHARES", "rights issue": "NEW_SHARES",
    "open offer": "OPEN_OFFER", "public announcement-open offer": "OPEN_OFFER",
    "voluntary delisting": "LEAVING", "delisting": "LEAVING",
    "one time settlement": "LOANS", "corporate debt restructuring": "LOANS",
    "agreements": "DEAL", "memorandum of understanding/agreements": "DEAL",
    "arrangements for strategic, technical, manufacturing, or marketing tie up": "DEAL",
    "name change": "RENAMED", "symbol change of company": "RENAMED",
    "price movement": "ASKED", "spurt in volume": "ASKED",
    "news verification": "RUMOUR", "rumour verification - regulation 30(11)": "RUMOUR",
    "general updates": None, "updates": None, "press release": None, "press release (revised)": None,
    "outcome of board meeting": None, "disclosure of material issue": None, "disclosure of other upsi/material event": None,
}

# Loaded for the full 90 days, one small request each: NSE can filter by subject.
_SERIOUS_SUBJECTS = ("Corporate Insolvency Resolution Process", "Liquidation", "Defaults on Payment of Interest/Principal",
                     "Fraud/Default/Arrest", "Initiation of Forensic Audit", "Resignation of Statutory Auditor")

_SERIOUS = {       # kind -> what serious() says. Two forms for insolvency: is it running, or is that unclear?
    "INSOLVENCY": "It is in insolvency, a court process for companies that can't pay their debts. Shareholders can lose everything ({day})",
    "INSOLVENCY?": "It told NSE about an insolvency case on {day}. Read the filing to see if it is still open",
    "DEFAULT": "It did not pay a loan or interest on time ({day})",
    "FRAUD": "It reported a fraud, an unpaid loan or an arrest to NSE ({day})",
    "FORENSIC": "Its accounts were put under a forensic audit, a special check for fraud ({day})",
    "RAID": "A crime-fighting agency searched its offices ({day})",
    "AUDITOR": "The firm that checks its accounts resigned before its time was up ({day})",
}

# ── words that decide when the subject says nothing ──────────────────────────
_I = re.IGNORECASE
_UNTRUE = re.compile(r"\b(?:false|falsely|rumou?rs?|baseless|unfounded|not (?:been )?(?:involved|linked|subject|connected)|no (?:such )?(?:search|raid))\b", _I)
# "Appeal dismissed" is left out on purpose: that is how an insolvency case goes on.
_CASE = r"(?:order|petition|plea|cirp|insolvency|admission|section [79])"
_ENDED = r"(?:set(?:ting|s)? aside|quash(?:ed|es|ing)|dismiss(?:ed|es|ing)|withdrawn|withdrew|stay(?:ed)?|terminat(?:ed|es|ion))"
_OVER = re.compile(rf"\b{_CASE}\b(?:\W+\w+){{0,6}}?\W+{_ENDED}\b|\b{_ENDED}\b(?:\W+\w+){{0,6}}?\W+{_CASE}\b", _I)
_RUNNING = re.compile(r"\bcommittee of creditors\b|\bcoc\b|\bresolution (?:professional|plan|applicant)|\bliquidat\w+|\bin cirp\b|\bundergoing\b|\bunder (?:the )?(?:cirp|corporate insolvency)|"
                      r"\bcorporate debtor\b|\bcreditors\b|\badmi(?:tted|ssion)\b", _I)
_DROPPED = re.compile(r"\bset(?:ting)? aside\b|\bquash\w*|\bdropp(?:ed|ing)\b|\bwaived\b|\bin (?:its|our|the) favou?r\b|\bin favou?r of the company\b|\ballowed the appeal\b|"
                      r"\bnil (?:demand|penalty)\b|\bdemand (?:was |is |has been )?(?:deleted|reduced to nil|withdrawn)\b|\bappeal (?:was |is |has been )?allowed\b", _I)
_NORMAL_EXIT = re.compile(r"\b(?:complet\w+|end|expiry|expiration|conclusion) of (?:\w+ ){0,3}(?:term|tenure)|\brotation\b|\bmandatory\b|\balign\w*|\bscheme of|\bdemerger|"
                          r"\bmerger of|\breappoint|\bterm (?:has |had )?(?:ended|expired)", _I)
_BOSS = re.compile(r"\bmanaging director\b|\bchief executive\b|\bceo\b|\bchief financial officer\b|\bcfo\b|\bchair(?:man|person)\b(?! of (?:the )?(?:\w+ ){0,8}committee)", _I)
_LEAVES = re.compile(r"\bresign\w*|\bstep\w* down\b|\bceas\w+|\bcessation\b|\brelinquish\w*|\bretire\w*", _I)
_BOSS_LEAVES = re.compile(rf"(?:{_BOSS.pattern}).{{0,80}}(?:{_LEAVES.pattern})|(?:{_LEAVES.pattern}).{{0,120}}(?:{_BOSS.pattern})", _I)
_STAYS = re.compile(r"\b(?:withdraw\w*|recall\w*|revocation|revok\w+)\b.{0,20}\bresignation\b", _I)
_TAXED = re.compile(r"\bgst\b|\bcgst\b|\bsgst\b|\bigst\b|\bincome[- ]tax\b|\bstate tax\b|\bcommercial tax\b|\bcustoms\b|\bexcise\b|\binput tax credit\b|\btax demand\b|\bcommissioner\b", _I)
_PUNISHED = re.compile(r"\bpenalt\w+|\bfined?\b|\bfines\b|\bdemand\w*|\bshow[- ]cause\b|\bcompound\w+ fee", _I)
_NOT_PUNISHED = re.compile(r"\bno (?:[\w-]+ ){0,8}(?:penalt\w+|fines?|demand)\b[^.]*", _I)
_FINED_BY_EXCHANGE = re.compile(r"\bfines?\b.{0,60}\b(?:exchanges?|NSE|BSE|SEBI)\b|\b(?:exchanges?|NSE|BSE|SEBI)\b.{0,60}\bfines?\b", _I)
_AGENCY = re.compile(r"\b(?i:enforcement directorate|directorate of enforcement|central bureau of investigation|serious fraud investigation office)\b|\b(?:ED|CBI|SFIO)\b")
_SEARCHED = re.compile(r"\bsearch(?:es|ed)?\b|\braid(?:s|ed)?\b|\bseiz\w+|\barrest\w*", _I)

_BY_TEXT = [(kind, re.compile(pattern, _I)) for kind, pattern in (
    ("TAX_SEARCH", r"\bincome[- ]tax\b.{0,60}\b(?:search|survey|raid)\b|\b(?:search|survey|raid)\b.{0,60}\bincome[- ]tax\b"),
    ("SKIP", r"\binsider trading\b|\bregulation 7\(2\)|\bSEBI \(?(?:SAST|substantial acquisition)|\btimely payment\b|\biepf\b|\bunclaimed\b|\btds\b|\bre-?classification\b|\besop\b|\bstock option|\bcontact details\b|\btrading window\b|\bpostal ballot\b"),
    ("RESULTS", r"\bfinancial results\b|\bearnings call\b"),
    ("WON", r"\b(?:work|purchase|supply|service|export|repeat|new|first|largest|additional|domestic|international)s? orders?\b|\bletters? of (?:award|intent|acceptance)\b|"
            r"\b(?:orders?|contracts?) (?:worth|valued|aggregating|totall?ing|win)\b|\b(?:secur|bag|w[io]n)\w* .{0,60}\b(?:orders?|contracts?)\b|\b(?:L1|lowest|preferred) bidder\b"),
    ("RESUMED", r"\b(?:resum\w+|restor\w+)\b.{0,60}\b(?:operations?|production|power|connectivity)\b"),
    ("TROUBLE", r"\bfire (?:incident|broke|accident|at)\b|\bexplosion\b|\bcyber\w* ?(?:attack|event|incident|security incident)\b|\bdata breach\b|\bstrike\b(?! ?-?off)|\block-?out\b"),
    ("INSPECTED_OK", r"\b(?:us ?fda|drug|inspection)\b.{0,160}\b(?:no|zero|nil|without any) (?:form[- ]?483|observations?)\b|\bestablishment inspection report\b"),
    ("INSPECTED", r"\bimport alert\b|\bform[- ]?483\b|\bofficial action indicated\b|\bus ?fda\b.{0,120}\bwarning letter\b|\bwarning letter\b.{0,120}\bus ?fda\b"),
    ("WARNED", r"\bwarning letter\b|\badministrative warning\b"),
    ("LICENCE", r"\bus ?fda\b.{0,80}\b(?:approv\w+|clearance)\b"),
    ("BUYBACK", r"\bbuy[- ]?back\b"),
    ("BONUS", r"\bbonus (?:issue|shares?|equity)\b"),
    ("SPLIT", r"\bstock split\b|\bsub-?division of\b|\bsplit of (?:equity|shares)\b"),
    ("DIVIDEND", r"\b(?:interim|final|special) dividend\b"),
    ("STARTED", r"\bcommenc\w+\b.{0,40}\b(?:commercial )?(?:operations|production)\b|\bcommission(?:ed|ing)\b"),
    ("MERGER", r"\b(?:amalgamation|merger|demerger|scheme of arrangement)\b"),
    ("NEW_SHARES", r"\bqualified institutions? placement\b|\bpreferential (?:issue|allotment|basis)\b|\brights issue\b"),
    ("BUYING", r"\bacquisition of\b|\bto acquire\b|\bacquires?\b|\bacquired\b"),
    ("SELLING", r"\b(?:sale|disposal|divestment) of\b.{0,60}\b(?:business|undertaking|subsidiary|stake|land|unit)\b"),
    ("DEAL", r"\bmemorandum of understanding\b|\bentered into an? (?:\w+ ){0,3}agreement\b|\bconcession agreement\b"),
)]
_CASES = {"CASE", "TAX", "FINED", "CASE_WON"}

_RATINGS = ["D", "C", "B-", "B", "B+", "BB-", "BB", "BB+", "BBB-", "BBB", "BBB+", "A-", "A", "A+", "AA-", "AA", "AA+", "AAA"]
_AGENCY_NAME = r"['\"\[]?(?:CARE|CRISIL|Crisil|ICRA|IND|IVR|BWR|ACUITE)\]? ?"
_GRADE = rf"(?:(?:{_AGENCY_NAME})(AAA|AA[+-]?|A[+-]?|BBB[+-]?|BB[+-]?|B[+-]?|C|D)|(AAA|AA[+-]?|A[+-]|BBB[+-]?|BB[+-]?|B[+-]))(?![A-Za-z0-9+-])"
_FROM_TO = re.compile(rf"\bfrom {_GRADE}.{{0,40}}?\bto {_GRADE}")
_TO_FROM = re.compile(rf"\bto {_GRADE}.{{0,40}}?,? (?:up |down |upgraded |revised )?from {_GRADE}")
_MONEY = re.compile(r"(?:(?:rs\.?|inr|₹|rupees)\s*([\d,]+(?:\.\d+)?)\s*(crores?|cr|lakhs?|lacs?|million|billion)?)|(?:([\d,]+(?:\.\d+)?)\s*(crores?|lakhs?|million|billion) rupees)", _I)


# kind -> the sentence worth showing. Others show the first one.
_PROOF = {
    "CASE_WON": _DROPPED, "INSOLVENCY_OVER": _OVER, "RAID": _SEARCHED, "TAX": _PUNISHED, "FINED": _PUNISHED,
    "BOSS_LEFT": _BOSS_LEAVES, "BOSS_ENDS": _BOSS_LEAVES,
    "RATED_UP": re.compile(r"\bupgrad\w+|\brevis\w+", _I), "RATED_DOWN": re.compile(r"\bdowngrad\w+|\brevis\w+", _I),
    **{kind: pattern for kind, pattern in _BY_TEXT if kind in ("WON", "INSPECTED", "INSPECTED_OK", "WARNED", "TROUBLE", "STARTED", "DIVIDEND", "BUYBACK")},
}


# ── asking NSE ───────────────────────────────────────────────────────────────
def refresh(force: bool = False) -> dict:
    """Load new filings, at most every 6 hours: ``{"checked_at", "new", "companies"}``.

    Raises ``net.Unavailable`` when NSE can't be reached. What arrived before that is
    kept, and the next refresh goes on from there.
    """
    with _asking:
        saved = dict(_load())
        age = paths.age_hours(saved.get("checked_at"))
        if not force and age is not None and 0 <= age < _ASK_EVERY_HOURS:
            return _summary(saved, 0)
        today, found = paths.today_ist(), {f["id"]: (s, f) for s, fs in (saved.get("filings") or {}).items() for f in fs}
        before = len(found)
        oldest = today - timedelta(days=_FIRST_LOOK)
        until = _date(saved.get("until"))
        gap = until is None or until < oldest
        try:
            if gap:
                for subject in _SERIOUS_SUBJECTS:
                    _take(found, _ask(today - timedelta(days=_SERIOUS_DAYS), today, subject))
            start = oldest if gap else until     # the last day may have been read before it was over
            while start <= today:
                end = min(start + timedelta(days=_CHUNK - 1), today)
                _take(found, _ask(start, end))
                until, start = end, end + timedelta(days=1)
            saved["checked_at"] = paths.stamp()
        finally:
            saved["until"] = until.isoformat() if until else None
            saved["filings"] = _sorted_by_company(found, today)
            if found:
                paths.write_json(_file(), saved)
        return _summary(saved, len(found) - before)


def _ask(start: date, end: date, subject: str | None = None) -> list[dict]:
    from core import net
    params = {"index": "equities", "from_date": f"{start:%d-%m-%Y}", "to_date": f"{end:%d-%m-%Y}"}
    if subject:
        params["subject"] = subject
    answer = net.nse_json(_API, params=params, referer=_PAGE, timeout=60)
    rows = answer if isinstance(answer, list) else (answer or {}).get("data")
    if not isinstance(rows, list):
        raise net.Unavailable("NSE sent filings in a form that can't be read")
    return rows


def _take(found: dict, rows: list[dict]) -> None:
    for row in rows:
        filing = read_filing(row)
        # NSE adds a spoken summary only for some days. Keep the version that had one.
        if filing and (row.get("voiceSummary") or filing["id"] not in found):
            found[filing["id"]] = (paths.bare(row.get("symbol")), filing)


def _sorted_by_company(found: dict, today: date) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for symbol, filing in sorted(found.values(), key=lambda x: x[1]["at"], reverse=True):
        limit = _SERIOUS_DAYS if filing["kind"] in _SERIOUS or filing["kind"] == "INSOLVENCY_OVER" else _KEEP
        if symbol and filing["at"][:10] >= (today - timedelta(days=limit)).isoformat():
            out.setdefault(symbol, []).append(filing)
    return out


def _summary(saved: dict, new: int) -> dict:
    return {"checked_at": saved.get("checked_at"), "new": new, "companies": len(saved.get("filings") or {})}


# ── questions about one company ──────────────────────────────────────────────
def checked_at() -> str | None:
    """When the filings were last loaded. None: never, so "no filings" means nothing."""
    return _load().get("checked_at")


def filings(symbol: str, days: int = 14) -> list[dict]:
    """What the company told NSE lately, newest first. Routine paper is left out."""
    since = (paths.today_ist() - timedelta(days=days)).isoformat()
    out, seen = [], set()
    for f in _of(symbol):
        same = (f["at"][:10], f["kind"], f["title"] if ":" in f["title"] else "")
        if f["at"][:10] >= since and same not in seen:
            seen.add(same)
            out.append({"title": f["title"], "date": f["at"][:10], "mood": f["mood"], "material": f["material"], "url": f["url"]})
    return out


def serious(symbol: str) -> list[str]:
    """Plain sentences about real trouble in the last 90 days that we know of: insolvency,
    unpaid loans, fraud, a forensic audit, a raid, an auditor who left early."""
    today, out, told = paths.today_ist(), [], set()
    for f in _of(symbol):                  # newest first, so the last word on a case counts
        kind, day = f["kind"], _date(f["at"][:10])
        case = "INSOLVENCY" if kind == "INSOLVENCY_OVER" else kind
        if case in told or case not in _SERIOUS or day is None or (today - day).days > _SERIOUS_DAYS:
            continue
        if kind == "INSOLVENCY_OVER":
            told.add(case)
            continue
        text = _SERIOUS[kind]
        if kind == "INSOLVENCY" and not f.get("running"):
            if any(g["kind"] == "INSOLVENCY" and g.get("running") for g in _of(symbol)):
                continue                   # an older filing says more
            if (today - day).days > _VAGUE_DAYS:
                continue
            text = _SERIOUS["INSOLVENCY?"]
        told.add(case)
        out.append((list(_SERIOUS).index(case), text.format(day=f"{day.day} {day:%b %Y}") + "."))
    return [text for _, text in sorted(out)]


def _of(symbol: str) -> list[dict]:
    """Every saved filing, also from before the stock changed its symbol, newest first."""
    from core import universe
    symbol, saved = paths.bare(symbol), _load().get("filings") or {}
    if not saved:
        return []
    names = dict.fromkeys([symbol, *universe.former_names(symbol)])
    found = [f for name in names for f in saved.get(name, [])]
    return sorted(found, key=lambda f: f["at"], reverse=True) if len(names) > 1 else found


def _file() -> str:
    return paths.market("filings.json")


def _load() -> dict:
    """The saved filings, read again only when the file changed."""
    path = _file()
    try:
        info = os.stat(path)
    except OSError:
        return {}
    mark = (path, info.st_mtime_ns, info.st_size)
    with _reading:
        if _held["mark"] != mark:
            _held.update(mark=mark, saved=paths.read_json(path) or {})
        return _held["saved"]


def _date(value) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


# ── reading one filing ───────────────────────────────────────────────────────
def read_filing(row: dict) -> dict | None:
    """NSE's record of one filing in our own form, or None when it is routine paper."""
    subject = " ".join((row.get("desc") or "").split()).lower()
    at = _when(row)
    if subject not in _SUBJECTS or at is None or not row.get("symbol"):
        return None
    summary, said = _clean(row.get("voiceSummary")), _clean(row.get("attchmntText"))
    text = f"{said} {summary}"
    kind = _refine(_SUBJECTS[subject] or _by_text(text), text, row.get("sm_name") or "")
    if kind is None:
        return None
    title, mood, material = _KINDS[kind]
    if kind in _CASES and _biggest_amount(text) >= _BIG_CRORE:
        material = True
    detail = _detail(summary, said, subject, _PROOF.get(kind))
    filing = {"id": str(row.get("seq_id") or f"{row['symbol']}-{at}-{subject}"), "at": at, "kind": kind,
              "title": f"{title}: {detail}" if detail else title, "mood": mood, "material": material,
              "url": _link(row.get("attchmntFile"))}
    if kind == "INSOLVENCY":
        filing["running"] = bool(_RUNNING.search(text))
    return filing


def _when(row: dict) -> str | None:
    for value, form in ((row.get("sort_date"), "%Y-%m-%d %H:%M:%S"), (row.get("an_dt"), "%d-%b-%Y %H:%M:%S")):
        try:
            return datetime.strptime(str(value), form).isoformat()
        except ValueError:
            continue
    return None


def _by_text(text: str) -> str | None:
    if _raided(text):
        return "RAID"
    if _TAXED.search(text) and _PUNISHED.search(text):
        return "CASE"
    if _BOSS_LEAVES.search(text):
        return "LEFT"
    kind = next((kind for kind, pattern in _BY_TEXT if pattern.search(text)), None)
    return None if kind == "SKIP" else kind


def _raided(text: str) -> bool:
    return bool(_AGENCY.search(text) and _SEARCHED.search(text) and not _UNTRUE.search(text))


def _refine(kind: str | None, text: str, company: str) -> str | None:
    """The subject says what a filing is about. The words say which way it went."""
    if kind in (None, "RUMOUR", "CASE") and _raided(text):
        return "RAID"
    if kind == "INSOLVENCY":
        return "INSOLVENCY_OVER" if _OVER.search(text) else kind
    if kind == "DEFAULT" and re.search(r"\b(?:no|nil|not) default|\bnot defaulted\b", text, _I):
        return None
    if kind == "FRAUD" and re.search(r"\bbank\b", company, _I):
        return "FRAUD_BANK"
    if kind == "AUDITOR" and _NORMAL_EXIT.search(text):
        return "AUDITOR_CHANGE"
    if kind == "LATE" and re.search(r"\bfine levied\b", text, _I):
        return "FINED"
    if kind == "HALTED":
        if re.search(r"debenture|partly paid|warrant|bond|preference share|commercial paper", text, _I):
            return None
        return "PAUSE" if re.search(r"consolidation|sub-?division|split|scheme of|face value|reduction of", text, _I) else kind
    if kind == "GAVE_ORDER" and re.search(r"\breceived\b.{0,40}\b(?:orders?|letters? of)\b|\bhas been awarded\b|\bbagged\b|\bsecured\b", text, _I):
        return "WON"
    if kind == "LEFT":
        if _STAYS.search(text):
            return None
        if not _BOSS_LEAVES.search(text):
            return kind
        return "BOSS_LEFT" if re.search(r"\bresign\w*|\bstep\w* down\b", text, _I) else "BOSS_ENDS"
    if kind == "RATED":
        return _rating(text)
    if kind == "LICENCE" and re.search(r"\b(?:cancel\w+|suspen\w+|withdraw\w+|revok\w+|reject\w+)\b", _without_subject(text), _I):
        return "LICENCE_LOST"
    if kind == "TROUBLE" and re.search(r"\b(?:resum\w+|fully restored|called off)\b", text, _I):
        return "RESUMED"
    if kind in _CASES:
        told = _NOT_PUNISHED.sub("", _without_subject(text))
        return ("CASE_WON" if _DROPPED.search(told) else "FINED" if _FINED_BY_EXCHANGE.search(told)
                else "CASE" if not _PUNISHED.search(told) else "TAX" if _TAXED.search(told) else "FINED")
    return kind


def _without_subject(text: str) -> str:
    """Drop NSE's own subject line. It lists every possibility: "Granting/withdrawal/..."."""
    return re.sub(r"\S*(?:/\S*){2,}(?: etc\. to authority)?", " ", text)


def _rating(text: str) -> str | None:
    if re.search(r"\besg\b|\bsustainability\b|\bgovernance\b", text, _I):
        return None                        # how green a company is says nothing about its loans
    for pattern, order in ((_FROM_TO, 1), (_TO_FROM, -1)):
        moved = pattern.search(text)
        if moved:
            old, new = [_RATINGS.index(g) for g in moved.groups() if g][::order]
            if new != old:
                return "RATED_UP" if new > old else "RATED_DOWN"
    if re.search(r"\bdowngrad\w+", text, _I):
        return "RATED_DOWN"
    return "RATED_UP" if re.search(r"\bupgrad\w+", text, _I) else "RATED"


def _biggest_amount(text: str) -> float:
    """The largest rupee amount in the text, in crore."""
    units = {"c": 1, "l": 0.01, "m": 0.1, "b": 100, "": 1e-7}
    found = [0.0]
    for a, unit_a, b, unit_b in _MONEY.findall(text):
        digits, unit = (a or b).replace(",", "").strip("."), (unit_a or unit_b)[:1].lower()
        if digits:
            found.append(float(digits) * units[unit])
    return max(found)


# ── making it readable ───────────────────────────────────────────────────────
_BOILERPLATE = re.compile(r"^.*?\bhas (?:informed|submitted to|intimated)(?: to)?(?: the)?(?: stock)?(?: exchanges?)?,?\s*(?:about|regarding|that|of)?\s*|"
                          r"^pursuant to .{0,300}?\b(?:inform|update|intimate)\b(?: you| the exchanges?| the stock exchanges?)?(?: that)? ", _I)
_COMPANY = re.compile(r"^(?:M/s\.? )?[A-Z0-9][^.]{1,80}?\b(?:Limited|LIMITED|Ltd|Bank of India|Bank)\b\.?(?:,[^,]{0,60}under Corporate Insolvency[^,]*,)?")
_SENTENCE_END = re.compile(r"(?<!\bMr)(?<!\bMrs)(?<!\bMs)(?<!\bDr)(?<!\bRs)(?<!\bNo)(?<!\bShri)(?<!\bSmt)(?<!\bCo)(?<!\bLtd)(?<!\bPvt)(?<!\bvs)(?<!\b[A-Z])\. (?=[A-Z0-9])")
_PRIVATE = re.compile(r"\S+@\S+|\+?\d[\d -]{8,}\d")


def _clean(text) -> str:
    text = html.unescape(str(text or ""))
    text = "".join(c if c.isprintable() else " " for c in text)
    return " ".join(text.split())


def _detail(summary: str, said: str, subject: str, proof: re.Pattern | None) -> str | None:
    """One sentence about this filing, the one with the ``proof`` if there is one. None when
    the filing only repeats its subject."""
    if summary:
        sentences = _SENTENCE_END.split(summary)
        chosen = next((s for s in sentences if proof and proof.search(s)), sentences[0]).rstrip(".")
        text = re.sub(r"^It(?:'s)?,? (?=(?:board|shareholders|subsidiary|promoters?)\b)", "Its ", _COMPANY.sub("It", chosen), flags=_I)
    else:
        text = _BOILERPLATE.sub("", said).strip(" .:-'\"")
        bare = re.sub(r"[^a-z]", "", text.lower())
        if len(bare) < 12 or bare in re.sub(r"[^a-z]", "", subject) or re.match(r"(?:disclosure|intimation|submission|members|significant)\b", text, _I):
            return None
        text = text[0].upper() + text[1:]
    text = _PRIVATE.sub("", text).strip()
    return text if len(text) <= 180 else text[:180].rsplit(" ", 1)[0].rstrip(",;:") + "…"


def _link(url) -> str | None:
    url = str(url or "")
    return url if re.match(r"https://[\w.-]*nseindia\.(?:com|in)/", url) else None
