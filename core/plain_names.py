"""
Kinds of business in everyday words.

Yahoo calls HDFC Bank "Banks - Regional" and a car maker "Consumer Cyclical". Those are
the names of drawers in its archive, not what a person would say.
"""

from __future__ import annotations

_SECTORS = {
    "Basic Materials": "Metals, chemicals and materials",
    "Communication Services": "Telecom and media",
    "Consumer Cyclical": "Cars, clothes and leisure",
    "Consumer Defensive": "Food and daily goods",
    "Energy": "Oil, gas and coal",
    "Financial Services": "Banks and finance",
    "Healthcare": "Health",
    "Industrials": "Engineering and transport",
    "Real Estate": "Property",
    "Technology": "Technology",
    "Utilities": "Power, gas and water",
}

_INDUSTRIES = {
    "Banks - Diversified": "Bank",
    "Banks - Regional": "Bank",
    "Beverages - Brewers": "Beer",
    "Beverages - Non-Alcoholic": "Soft drinks",
    "Beverages - Wineries & Distilleries": "Alcoholic drinks",
    "Capital Markets": "Brokers and exchanges",
    "Credit Services": "Lender",
    "Drug Manufacturers - General": "Medicines",
    "Drug Manufacturers - Specialty & Generic": "Medicines",
    "Insurance - Diversified": "Insurance",
    "Insurance - Life": "Life insurance",
    "Insurance - Property & Casualty": "General insurance",
    "Insurance - Reinsurance": "Insurance for insurers",
    "Mortgage Finance": "Home loans",
    "Oil & Gas E&P": "Oil and gas wells",
    "Oil & Gas Integrated": "Oil and gas",
    "Oil & Gas Midstream": "Gas pipelines",
    "Oil & Gas Refining & Marketing": "Oil refining",
    "Other Industrial Metals & Mining": "Metals and mining",
    "Other Precious Metals & Mining": "Precious metals",
    "Real Estate - Development": "Property builder",
    "Real Estate - Diversified": "Property",
    "Software - Application": "Software",
    "Software - Infrastructure": "Software",
    "Utilities - Diversified": "Power, gas and water",
    "Utilities - Independent Power Producers": "Power plants",
    "Utilities - Regulated Electric": "Electricity supply",
    "Utilities - Regulated Gas": "Gas supply",
    "Utilities - Regulated Water": "Water supply",
    "Utilities - Renewable": "Green power",
}


def sector(name: str | None) -> str | None:
    return _SECTORS.get(name, name) if name else None


def industry(name: str | None) -> str | None:
    """'Banks - Regional' -> 'Bank', 'Auto Parts' -> 'Auto parts'."""
    if not name:
        return None
    if name in _INDUSTRIES:
        return _INDUSTRIES[name]
    first, *rest = name.replace("&", "and").replace(" - ", ": ").split(" ")
    return " ".join([first, *(w if w.isupper() else w.lower() for w in rest)])
