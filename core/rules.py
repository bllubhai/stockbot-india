"""
The numbers StockBot decides with, read from ``core/rules.json``.

They sit in one dated file so that nobody, including future code, can quietly
change a rule and keep the track record the old rule earned.
"""

from __future__ import annotations

import json
import os
from functools import lru_cache

_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "rules.json")


@lru_cache(maxsize=1)
def load() -> dict:
    with open(_FILE, encoding="utf-8") as f:
        return json.load(f)


def name() -> str:
    return load()["name"]


def section(key: str) -> dict:
    """One group of numbers, for example ``section("sell")``."""
    return dict(load()[key])
