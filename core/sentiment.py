"""
Is a headline good, bad or neutral news for the owner of a stock?

VADER supplies the grammar ("not", "no", "but"). Its own word list is not used, because
in finance it is wrong too often: it calls "share", "nifty" and "interest" happy words
and "limited" and "crude" sad ones, so a page that only lists a share price counted as
good news. Only the words below count. A headline without any of them is neutral.

This is a label to read beside a headline. It never changes BUY or DON'T BUY.
"""

from __future__ import annotations

import re

from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer

# How strongly a word speaks, from -4 to +4. Words that need their neighbours to mean
# something ("debt", "cut", "profit", "order") are left to _PHRASES.
_WORDS = {
    2.8: "soar soars soared surge surges surged surging breakthrough",
    2.4: "beat beats beating outperform outperforms outperformed upgrade upgraded upgrades upgrading bullish rally "
         "rallies rallied jump jumps jumped",
    1.9: "robust strong stronger win wins won bags bagged secures improves improved improving buyback profitable "
         "rebound rebounds rebounded turnaround upbeat boost boosts boosted doubles doubled triples tripled gain gains gained",
    1.5: "rise rises rose rising climb climbs climbed grows grew growth higher record dividend expands expansion "
         "milestone recovery recovers recovered tailwind tailwinds positive optimistic",
    1.1: "up bonus nod",
    -1.1: "down lower dips dip slips slip slipped eases",
    -1.5: "fall falls fell falling slide slides slid drop drops dropped decline declines declined declining weak weaker weakness weakens "
          "slows slowdown sluggish drag drags dragged delay delays delayed resigns resigned resignation quits pledged "
          "pledging pressure concern concerns dispute halts halted lost loses headwind headwinds negative cautious accident fire",
    -2.0: "loss losses miss misses missed penalty fined probe probed investigation raid raids raided lawsuit sued suspends "
          "suspended suspension ban banned recall recalls recalled warning warns layoff layoffs downturn trouble troubles woes "
          "fears worry worries underperform underperforms breach breaches hacked hackers cyberattack cyberattacks attack attacks threat threats cancels cancelled terminates "
          "terminated termination worsens",
    -2.6: "slump slumps slumped tumble tumbles tumbled sink sinks sank plunge plunges plunged crash crashes crashed bearish "
          "downgrade downgraded downgrades selloff bleed bleeds bleeding nosedive nosedives erodes crisis scandal blast explosion",
    -3.2: "fraud scam default defaults defaulted insolvency insolvent bankruptcy bankrupt liquidation embezzlement",
}

# Rewritten before scoring, in this order. The replacements are words from the list above,
# or nothing at all when the phrase says nothing about good or bad.
_NOT = r"(?:dismiss\w*|quash\w*|sets? aside|waive\w*|dropped|rejects?|rejected|overturn\w*)"
_GONE = rf"(?:{_NOT}|withdrawn|settled|closed)"
_TROUBLE = r"(?:insolvency|bankruptcy|penalty|demand|fraud|default|case|plea|petition|probe|charges?|notice|ban)"
_PHRASES = [(re.compile(pattern), instead) for pattern, instead in (
    # trouble that went away
    (rf"\b{_TROUBLE}\b(?:\W+\w+){{0,4}}?\W+{_GONE}\b", "improves"),
    (rf"\b{_NOT}\b(?:\W+\w+){{0,4}}?\W+{_TROUBLE}\b", "improves"),
    (r"\b(?:den(?:y|ies|ied)|refutes?|refuted|clears?|cleared)\b(?:\W+\w+){0,5}", " "),
    (r"\bclean chit\b", "improves"),
    # debt, costs and losses: less is better
    (r"\bdebt[- ]free\b|\b(?:debt|leverage|cost)\s+(?:reduction|cutting|optimi[sz]ation)\b", "improves"),
    (r"\b(?:reduc\w+|cuts?|cutting|lowers?|repa(?:y|ys|id)|pays? off|paid off|trims?|slash\w*|prepa(?:y|ys|id))\s+(?:its |the |all )?debt\b", "improves"),
    (r"\b(?:debt|loss|losses|bad loans|npas?)\s+(?:reduc\w+|narrows?|narrowed|shrinks?|shrank|falls?|fell|declin\w+|eases?|down)\b", "improves"),
    (r"\b(?:narrows?|narrowed|cuts?|trims?|reduces?)\s+(?:its |net |quarterly )*(?:loss|losses)\b", "improves"),
    (r"\b(?:rising|mounting|high|higher|ballooning|surging|heavy)\s+(?:debt|bad loans|npas?)\b", "worsens"),
    (r"\b(?:debt|loss|losses|bad loans|npas?)\s+(?:rises?|rose|widens?|widened|doubles?|doubled|jumps?|surges?|burden|pile|woes|trap)\b", "worsens"),
    (r"\bwid(?:er|ens?|ened)\s+(?:net )?loss(?:es)?\b", "worsens"),
    (r"\b(?:turns?|turned|returns?|returned|swings?|swung)\s+(?:to |back to |into )?(?:profit\w*|the black)\b", "improves"),
    (r"\b(?:swings?|swung|slips?|slipped|turns?)\s+(?:to |into )(?:a )?(?:net )?loss\b", "worsens"),
    (r"\bafter (?:\w+ ){0,3}loss(?:es)?\b", " "),
    # growth that stops
    (r"\bgrowth\s+(?:slows?|slowed|slowing|falls?|fell|stalls?|slump\w*)\b|\b(?:slow|slower|slowing|weak)\s+growth\b", "worsens"),
    # words with a second meaning
    (r"\brecord date\b|\bup to\b|\b(?:set|sets|setting|sign|signs|line|lines|pick|picks|back|tie|follow)[- ]?ups?\b|\bstart[- ]?ups?\b", " "),
    (r"\bdown ?payment\b|\bshut ?down\b(?= maintenance)|\bbreak ?down\b", " "),
    (r"\bstrikes?\s+(?:a |an |new )?(?:deal|pact|partnership|agreement)\b", " "),
    (r"\b(?:hits?|locked in|at)\s+(?:the )?upper circuit\b", "surges"),
    (r"\b(?:hits?|locked in|at)\s+(?:the )?lower circuit\b|\brecord low\b|\b52[- ]week low\b|\ball[- ]time low\b", "plunges"),
    (r"\b52[- ]week high\b|\ball[- ]time high\b", "record"),
    (r"\bsell[- ]?offs?\b", "selloff"),
    (r"\b(?:tax|gst|income[- ]tax|customs|duty)\s+(?:demand|notice|order)s?\b|\bshow[- ]cause\b|\b(?:slaps?|imposes?|imposed)\s+(?:a )?fine\b|\bfine of\b", "penalty"),
    (r"\b(?:cuts?|lowers?|trims?|slashes)\s+(?:its |the |fy\d+ |full[- ]year |annual |revenue |profit |earnings )*(?:target|guidance|outlook|forecast|jobs|dividend|rating)\b", "downgrade"),
    (r"\b(?:raises?|lifts?|hikes?)\s+(?:its |the |fy\d+ |full[- ]year |annual |revenue |profit |earnings )*(?:target|guidance|outlook|forecast|dividend|rating)\b", "upgrade"),
    (r"\b(?:steps?|stepped|stepping) down\b", "resigns"),
    (r"\bcrude (?:prices?|oil)\b(?:\W+\w+){0,3}", " "),
)]


def _reader() -> SentimentIntensityAnalyzer:
    reader = SentimentIntensityAnalyzer()
    reader.lexicon = {word: weight for weight, words in _WORDS.items() for word in words.split()}
    return reader


_READER = _reader()


def mood(text: str, ignore=()) -> str:
    """"good", "bad" or "neutral". ``ignore`` holds words that are part of the company's
    name, so that a headline about Record Rises Ltd is not good news by itself."""
    text = (text or "").lower().replace("’", "'")
    for word in sorted({str(w).lower() for w in ignore if w}, key=len, reverse=True):
        text = re.sub(rf"\b{re.escape(word)}\b", " ", text)
    for pattern, instead in _PHRASES:
        text = pattern.sub(instead, text)
    tone = _READER.polarity_scores(text)["compound"]
    return "good" if tone >= 0.2 else "bad" if tone <= -0.2 else "neutral"
