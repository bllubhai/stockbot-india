"""
Where StockBot keeps its files, and the only safe ways to read and write them.

Every module asks this one for a path *when it needs it* (``paths.market("x.json")``)
instead of building its own, so the tool works from any folder and the tests can
point everything at a temporary folder with ``set_data_root()``.

    data/            shared results (last_scan.json, universe.json ...)
    data/market/     downloaded market data, safe to delete, downloads again
    data/private/    what the owner owns, planned and decided. Never goes to git.
    data/track/      frozen rules and the record of every call
    data/run/        progress and lock files of the scan that is running now
"""

from __future__ import annotations

import contextlib
import json
import math
import os
import tempfile
from datetime import date, datetime
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IST = ZoneInfo("Asia/Kolkata")

_data_root = os.environ.get("STOCKBOT_DATA") or os.path.join(ROOT, "data")


# ── folders ──────────────────────────────────────────────────────────────────
def set_data_root(folder: str) -> None:
    """Send every read and write somewhere else. Used by the tests."""
    global _data_root
    _data_root = os.path.abspath(folder)


def data(*parts: str) -> str:
    return _join(_data_root, *parts)


def market(*parts: str) -> str:
    return _join(_data_root, "market", *parts)


def private(*parts: str) -> str:
    return _join(_data_root, "private", *parts)


def track(*parts: str) -> str:
    return _join(_data_root, "track", *parts)


def run(*parts: str) -> str:
    return _join(_data_root, "run", *parts)


def _join(*parts: str) -> str:
    path = os.path.join(*parts)
    os.makedirs(os.path.dirname(path) if len(parts) > 1 else path, exist_ok=True)
    return path


# ── time ─────────────────────────────────────────────────────────────────────
def now_ist() -> datetime:
    return datetime.now(IST)


def today_ist() -> date:
    return now_ist().date()


def stamp() -> str:
    """Current Indian time, to the second, for saving in files."""
    return now_ist().isoformat(timespec="seconds")


def age_hours(iso: str | None) -> float | None:
    """Hours since a saved ``stamp()``. None when it is missing or unreadable."""
    if not iso:
        return None
    try:
        then = datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return None
    if then.tzinfo is None:
        then = then.replace(tzinfo=IST)
    return (now_ist() - then).total_seconds() / 3600


# ── symbols ──────────────────────────────────────────────────────────────────
def bare(ticker: str) -> str:
    """' reliance.ns ' -> 'RELIANCE'. The form used everywhere inside StockBot."""
    t = (ticker or "").strip().upper()
    return t[:-3] if t.endswith(".NS") else t


def yahoo(symbol: str) -> str:
    """'M&M' -> 'M&M.NS'. Only for talking to Yahoo."""
    return f"{bare(symbol)}.NS"


# ── reading and writing ──────────────────────────────────────────────────────
def plain(value):
    """Turn numpy, pandas and dates into ordinary JSON values. NaN and infinity
    become None, because a missing number must never look like a real one."""
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [plain(v) for v in value]
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if hasattr(value, "item"):          # numpy scalar
        try:
            return plain(value.item())
        except (TypeError, ValueError):
            pass
    if hasattr(value, "tolist"):        # numpy array
        return plain(value.tolist())
    if str(value) in ("NaT", "<NA>"):
        return None
    return str(value)


def read_json(path: str, default=None):
    """The saved value, or ``default`` when the file is missing or damaged."""
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json(path: str, value, indent: int | None = None) -> None:
    """Replace a file in one step, so a crash can never leave half a file.

    Raises OSError when it cannot save: losing data silently is worse than an error.
    """
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", suffix=".json", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(plain(value), f, ensure_ascii=False, indent=indent, allow_nan=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def append_jsonl(path: str, rows) -> int:
    """Add one JSON line per row. Returns how many were written."""
    lines = [json.dumps(plain(r), ensure_ascii=False, allow_nan=False) for r in rows]
    if not lines:
        return 0
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return len(lines)


def read_jsonl(path: str) -> list[dict]:
    """Every readable line. A damaged line is skipped, not fatal."""
    out: list[dict] = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        pass
    return out


# ── one scan at a time ───────────────────────────────────────────────────────
class AlreadyRunning(RuntimeError):
    """Another StockBot update is running right now."""


@contextlib.contextmanager
def only_one(name: str = "scan"):
    """Hold a lock while the block runs. Raises AlreadyRunning if it is taken.

    The system drops the lock when the program ends, however it ends, so a crash
    can never leave StockBot stuck.
    """
    handle = open(run(f"{name}.lock"), "a+")
    try:
        try:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            raise AlreadyRunning("StockBot is already updating.") from e
        yield
    finally:
        handle.close()


def is_running(name: str = "scan") -> bool:
    try:
        with only_one(name):
            return False
    except AlreadyRunning:
        return True
