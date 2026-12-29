"""
Where downloaded facts about companies are kept: ``data/market/company.db`` (SQLite).

Each answer is saved the moment it arrives, as the site gave it. So an update that is
stopped, blocked or crashes keeps everything it had read, and a better way of cleaning
the numbers works on saved answers without downloading them again.

One table holds every kind of answer: ``yahoo``, ``yearly``, ``gains`` (one-time profits),
``nse`` (share counts), ``owners`` (promoters and pledges), ``screener``, ``bank`` and
``rate`` (currencies).
Several threads and programs may use it at once.
"""

from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import threading
import time

from core import paths

_TABLE = """CREATE TABLE IF NOT EXISTS answers (
    kind TEXT NOT NULL, symbol TEXT NOT NULL, asked_at TEXT NOT NULL, body TEXT NOT NULL,
    PRIMARY KEY (kind, symbol)) WITHOUT ROWID"""

_local = threading.local()
_opening = threading.Lock()


def load(kind: str, symbols=None) -> dict[str, dict]:
    """``{symbol: {"at": when it was asked, "body": the answer}}``, all of them by default."""
    query, values = "SELECT symbol, asked_at, body FROM answers WHERE kind = ?", [kind]
    if symbols is not None:
        query += " AND symbol IN (SELECT value FROM json_each(?))"
        values.append(json.dumps(list(symbols)))
    rows = _do(lambda db: db.execute(query, values).fetchall())
    return {symbol: {"at": at, "body": json.loads(body)} for symbol, at, body in rows}


def one(kind: str, symbol: str) -> dict | None:
    symbol = paths.bare(symbol)
    return load(kind, [symbol]).get(symbol)


def save(kind: str, answers: dict[str, dict]) -> None:
    """Save answers, asked just now. Either all of them are saved or none."""
    now = paths.stamp()
    rows = [(kind, symbol, now, json.dumps(paths.plain(body), ensure_ascii=False))
            for symbol, body in answers.items()]

    def write(db):
        with db:
            db.executemany("INSERT OR REPLACE INTO answers VALUES (?, ?, ?, ?)", rows)

    _do(write)


def _do(work):
    try:
        return work(_db())
    except sqlite3.DatabaseError as e:
        if type(e) is not sqlite3.DatabaseError:
            raise                           # busy or not allowed: the file itself is fine
        # A damaged file would stop StockBot for good, and everything in it downloads again.
        path = paths.market("company.db")
        _local.held = None
        os.replace(path, path + ".damaged")
        for extra in ("-wal", "-shm"):
            with contextlib.suppress(OSError):
                os.unlink(path + extra)
        return work(_db())


def _db() -> sqlite3.Connection:
    """This thread's connection. Opened again when the file was moved or deleted."""
    path = paths.market("company.db")
    held = getattr(_local, "held", None)
    if held is None or held[0] != path or not os.path.exists(path):
        with _opening:
            held = _local.held = (path, _open(path))
    return held[1]


def _open(path: str) -> sqlite3.Connection:
    db = sqlite3.connect(path, timeout=30)
    for attempt in range(20):
        try:
            # With a write-ahead log, reading never waits for writing. Switching it on needs
            # the file for itself, and SQLite does not wait for that when it is taken.
            if db.execute("PRAGMA journal_mode").fetchone()[0] != "wal":
                db.execute("PRAGMA journal_mode = WAL")
            db.execute("PRAGMA synchronous = NORMAL")
            db.execute(_TABLE)
            return db
        except sqlite3.OperationalError:
            if attempt == 19:
                raise
            time.sleep(0.05)
