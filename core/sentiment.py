"""
Finance-aware news sentiment scoring (Phase 2 — replaces keyword counting).
================================================================================

The old approach counted hits against a flat POSITIVE_WORDS / NEGATIVE_WORDS
list. It had two well-known failure modes:

  1. No grammar — "debt" scored negative even inside "debt reduction"
     (a *positive* development), and negations like "no fraud found" scored
     negative.
  2. No intensity — "shares jump 1%" and "shares jump 20%" scored identically.

This module layers two fixes on top of VADER (Valence Aware Dictionary for
sEntiment Reasoning), which already handles negation, intensifiers, caps and
punctuation:

  * A **finance lexicon boost** — VADER's general lexicon doesn't know that
    "beat", "downgrade", "buyback" or "default" carry sentiment, so we inject
    finance-specific valences (Loughran-McDonald-inspired).
  * **Phrase normalisation** — a handful of finance bigrams that flip meaning
    ("debt reduction" vs "rising debt") are rewritten to an unambiguous token
    BEFORE scoring, because VADER is fundamentally a unigram model.

`score_text()` returns a small signed integer on roughly the same scale as the
old `pos - neg` count (≈ -3..+3), so the existing ±15 per-article and ±20/±30
aggregate caps in `analyzer.py` keep working unchanged — this is a drop-in
replacement for the two `pos = sum(...); neg = sum(...); net = pos - neg` blocks.

Pure function, no network, no shared state — safe to call from the parallel
scan threads.
"""

from __future__ import annotations

import re

from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer

# ──────────────────────────────────────────────────────────────────────────────
# Finance lexicon boost. Values are on VADER's native scale (roughly -4..+4).
# These OVERRIDE / EXTEND VADER's built-in lexicon. Deliberately we do NOT add
# bare ambiguous words like "debt" or "cut" — their sentiment depends on the
# surrounding phrase, which _PHRASE_FIXES handles instead.
# ──────────────────────────────────────────────────────────────────────────────
_FINANCE_LEXICON: dict[str, float] = {
    # — bullish —
    "beat": 2.5, "beats": 2.5, "beating": 2.5, "outperform": 2.5,
    "outperforms": 2.5, "upgrade": 2.6, "upgraded": 2.6, "upgrades": 2.6,
    "surge": 3.0, "surges": 3.0, "surged": 3.0, "soar": 3.1, "soars": 3.1,
    "soared": 3.1, "rally": 2.5, "rallies": 2.5, "rallied": 2.5,
    "jump": 2.3, "jumps": 2.3, "jumped": 2.3, "rises": 1.6, "rose": 1.6,
    "gains": 2.0, "gained": 2.0, "profit": 2.0, "profits": 2.0,
    "profitable": 2.2, "growth": 1.6, "robust": 2.2, "record": 1.8,
    "dividend": 1.6, "buyback": 2.2, "bullish": 2.6, "expansion": 1.6,
    "approval": 1.8, "approved": 1.8, "milestone": 1.6, "breakthrough": 2.6,
    "wins": 2.0, "won": 1.8, "secures": 1.8, "secured": 1.8, "bonus": 1.4,
    "tailwind": 1.6, "tailwinds": 1.6, "rerating": 2.0, "multibagger": 2.5,
    # — bearish —
    "miss": -2.4, "misses": -2.4, "missed": -2.4, "downgrade": -2.6,
    "downgraded": -2.6, "downgrades": -2.6, "plunge": -3.0, "plunges": -3.0,
    "plunged": -3.0, "slump": -2.6, "slumps": -2.6, "slumped": -2.6,
    "tumble": -2.6, "tumbles": -2.6, "tumbled": -2.6, "sinks": -2.5,
    "crash": -3.2, "crashes": -3.2, "crashed": -3.2, "bearish": -2.6,
    "loss": -2.0, "losses": -2.0, "decline": -1.6, "declines": -1.6,
    "fraud": -3.6, "scam": -3.6, "scandal": -3.0, "probe": -2.2,
    "lawsuit": -2.5, "default": -3.0, "defaults": -3.0, "insolvency": -3.2,
    "bankruptcy": -3.6, "bankrupt": -3.6, "layoff": -2.2, "layoffs": -2.2,
    "penalty": -2.0, "fine": -1.4, "raid": -2.6, "warning": -1.8,
    "warns": -1.8, "halt": -1.6, "halts": -1.6, "recall": -2.0,
    "resign": -1.6, "resigns": -1.6, "resigned": -1.6, "downturn": -2.0,
    "headwind": -1.6, "headwinds": -1.6, "pledged": -1.4, "pledging": -1.6,
    "stake sale": -1.0, "weak": -1.6, "sluggish": -1.8,
    "bleed": -2.4, "bleeds": -2.4, "bleeding": -2.4, "selloff": -2.6,
    "drag": -1.6, "drags": -1.6, "dragged": -1.6, "slip": -1.4,
    "slips": -1.4, "slipped": -1.4, "down": -1.2, "drop": -1.6,
    "drops": -1.6, "dropped": -1.6, "fall": -1.5, "falls": -1.5,
    "fell": -1.5, "skid": -2.0, "skids": -2.0, "dips": -1.2, "dip": -1.2,
}

# ──────────────────────────────────────────────────────────────────────────────
# Phrase normalisation. Finance bigrams whose meaning is the OPPOSITE of their
# parts. Applied (lowercased, regex word-boundary) before VADER sees the text.
# "improves"/"worsens" are strong VADER-native sentiment words, so rewriting to
# them injects the correct valence the unigram model would otherwise miss.
# ──────────────────────────────────────────────────────────────────────────────
_PHRASE_FIXES: list[tuple[re.Pattern, str]] = [
    # debt going DOWN = good
    (re.compile(r"\bdebt[- ]free\b"), "improves"),
    (re.compile(r"\b(debt|leverage)\s+reduction\b"), "improves"),
    (re.compile(r"\b(reduc\w+|cut\w*|lower\w*|pay\w*\s+off|trims?|slash\w*)\s+(its\s+|the\s+)?debt\b"), "improves"),
    (re.compile(r"\bdebt\s+(reduc\w+|down|falls?|fell|declin\w+)\b"), "improves"),
    (re.compile(r"\bcost\s+(reduction|cutting|optimi[sz]ation)\b"), "improves"),
    (re.compile(r"\bturn(s|ed)?\s+profitable\b"), "improves"),
    (re.compile(r"\bnarrow(s|ed|ing)?\s+loss\b"), "improves"),
    # debt going UP = bad
    (re.compile(r"\b(rising|mounting|high|ballooning|surging)\s+debt\b"), "worsens"),
    (re.compile(r"\bdebt\s+(rises?|rose|burden|pile|woes|crisis|trap)\b"), "worsens"),
    (re.compile(r"\bprofit\s+(falls?|fell|drops?|declin\w+|slumps?)\b"), "worsens"),
    (re.compile(r"\bsell[- ]off\b"), "selloff"),
]


_analyzer = SentimentIntensityAnalyzer()
_analyzer.lexicon.update(_FINANCE_LEXICON)


def _normalise(text: str) -> str:
    text = text.lower()
    for pattern, repl in _PHRASE_FIXES:
        text = pattern.sub(repl, text)
    return text


def score_text(text: str) -> int:
    """Net sentiment for one headline/summary, on the legacy ``pos - neg`` scale.

    Returns an int in roughly [-3, 3]. 0 = neutral / no clear sentiment.
    Downstream code multiplies by 5 and caps at ±15 per article, exactly as it
    did with the old keyword counts — so callers need no other changes.
    """
    if not text:
        return 0
    compound = _analyzer.polarity_scores(_normalise(text))["compound"]
    # Map VADER compound [-1, 1] → net [-3, 3]. ×3 keeps a strongly-worded
    # single headline able to hit the ±15 per-article cap (net 3 × 5 = 15).
    return round(compound * 3)


if __name__ == "__main__":
    # Quick self-check — run: python -m core.sentiment
    samples = [
        ("Company announces major debt reduction",            "+"),
        ("Firm struggles under rising debt and weak demand",  "-"),
        ("Q4 profit beats estimates, shares surge 12%",       "+"),
        ("Stock plunges after earnings miss and downgrade",   "-"),
        ("No fraud found in audit, company cleared",          "+/0"),
        ("Board approves share buyback and higher dividend",  "+"),
        ("Promoter pledging rises amid insolvency fears",     "-"),
        ("Company turns profitable after years of losses",    "+"),
    ]
    for text, expect in samples:
        print(f"  {score_text(text):+d}  (expect {expect:>3})  {text}")
