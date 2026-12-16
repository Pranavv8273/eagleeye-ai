"""Deterministic, evidence-preserving enrichment for EagleEye RSS headlines.

This module classifies headline topics and maps only explicitly curated company aliases.
It does not verify claims, infer price direction, or generate trading signals.
"""
from __future__ import annotations

import re

# Curated, high-confidence aliases only. Extend after validating against official
# exchange security masters; never guess symbols from arbitrary headline words.
COMPANIES = {
    "RELIANCE": {"aliases": ["Reliance Industries", "Reliance Jio", "Reliance Retail"], "sector": "Energy/Retail/Telecom"},
    "TCS": {"aliases": ["Tata Consultancy Services", "TCS"], "sector": "Information Technology"},
    "INFY": {"aliases": ["Infosys"], "sector": "Information Technology"},
    "HDFCBANK": {"aliases": ["HDFC Bank"], "sector": "Banking"},
    "ICICIBANK": {"aliases": ["ICICI Bank"], "sector": "Banking"},
    "SBIN": {"aliases": ["State Bank of India", "SBI"], "sector": "Banking"},
    "ITC": {"aliases": ["ITC Limited", "ITC Ltd"], "sector": "FMCG"},
    "LT": {"aliases": ["Larsen & Toubro", "Larsen and Toubro"], "sector": "Capital Goods"},
    "BHARTIARTL": {"aliases": ["Bharti Airtel", "Airtel"], "sector": "Telecom"},
    "HINDUNILVR": {"aliases": ["Hindustan Unilever", "HUL"], "sector": "FMCG"},
    "WIPRO": {"aliases": ["Wipro"], "sector": "Information Technology"},
    "AXISBANK": {"aliases": ["Axis Bank"], "sector": "Banking"},
    "KOTAKBANK": {"aliases": ["Kotak Mahindra Bank", "Kotak Bank"], "sector": "Banking"},
    "BAJFINANCE": {"aliases": ["Bajaj Finance"], "sector": "NBFC"},
    "MARUTI": {"aliases": ["Maruti Suzuki"], "sector": "Automobile"},
    "TATAMOTORS": {"aliases": ["Tata Motors"], "sector": "Automobile"},
    "SUNPHARMA": {"aliases": ["Sun Pharmaceutical", "Sun Pharma"], "sector": "Pharmaceuticals"},
    "ONGC": {"aliases": ["Oil and Natural Gas Corporation", "ONGC"], "sector": "Energy"},
    "NTPC": {"aliases": ["NTPC Limited", "NTPC"], "sector": "Power"},
    "POWERGRID": {"aliases": ["Power Grid Corporation", "PowerGrid"], "sector": "Power"},
}

EVENT_RULES = [
    ("quarterly_results", ("quarterly results", "financial results", " Q1 results", " Q2 results", " Q3 results", " Q4 results", "earnings", "profit rises", "profit falls", "net profit")),
    ("tender_or_procurement", ("tender", "request for proposal", "request for quotation", "e-tender", "procurement", "bid submission", "expression of interest")),
    ("order_or_contract", ("order win", "bags order", " secures order", "receives order", "contract worth", "work order", "letter of award")),
    ("macro_or_monetary_policy", ("repo rate", "monetary policy", "inflation", "cpi", "gdp", "fiscal deficit", "policy rate", "liquidity adjustment", "cash reserve ratio", "statutory liquidity ratio")),
    ("regulatory_action", (" sebi ", " rbi ", "regulator", "regulatory", "penalty", "fine imposed", "show cause", "suspension", "restriction", "compliance")),
    ("fundraising_or_debt", ("fund raise", "fundraising", "qualified institutional", " qip ", "preferential issue", "rights issue", "NCD", "debenture", "borrowing", "bond issue")),
    ("merger_or_acquisition", ("acquisition", "acquires", "to acquire", "merger", "amalgamation", "stake sale", "divestment")),
    ("promoter_or_insider_activity", ("promoter stake", "promoter holding", "insider trading", "bulk deal", "block deal", "pledge", "shareholding pattern")),
    ("dividend_or_corporate_action", ("dividend", "bonus issue", "stock split", "buyback", "record date", "rights entitlement")),
    ("management_change", ("appointed as", "resigns", "resignation", "ceo", "chief executive", "managing director", "board approves appointment")),
    ("operational_disruption", ("fire at", "plant shutdown", "production halted", "outage", "accident", "operations disrupted", "force majeure")),
    ("guidance_or_outlook", ("guidance", "outlook", "forecast", "raises its forecast", "cuts its forecast", "capex plan")),
]

def _contains_phrase(text: str, phrase: str) -> bool:
    phrase = phrase.strip().lower()
    if not phrase:
        return False
    if len(phrase) <= 4 and phrase.isalnum():
        return re.search(r"(?<![A-Za-z0-9])" + re.escape(phrase) + r"(?![A-Za-z0-9])", text, re.I) is not None
    return phrase in text

def enrich(item: dict) -> dict:
    headline = " " + " ".join(str(item.get("headline", "")).split()).lower() + " "
    event_type = "unclassified"
    for category, phrases in EVENT_RULES:
        if any(_contains_phrase(headline, phrase) for phrase in phrases):
            event_type = category
            break

    symbols = []
    companies = []
    sectors = []
    for symbol, info in COMPANIES.items():
        if any(_contains_phrase(headline, alias) for alias in info["aliases"]):
            symbols.append(symbol)
            companies.append(info["aliases"][0])
            sectors.append(info["sector"])

    source = str(item.get("source_name", "")).strip().lower()
    provider = str(item.get("provider", "")).strip().lower()
    official_feed = provider == "rss:official" and (
        source == "nse" or source == "sebi" or source.startswith("rbi ")
    )
    if official_feed:
        verification = "primary_source"
    elif source:
        verification = "secondary_only"
    else:
        verification = "unverified"

    # RBI feeds are separated at source level. Use the feed category only as a
    # fallback; headline keyword classification takes precedence.
    if event_type == "unclassified":
        if source == "rbi tenders":
            event_type = "tender_or_procurement"
        elif source == "rbi notifications":
            event_type = "regulatory_action"
        elif source == "rbi speeches":
            event_type = "central_bank_communication"
        elif source == "rbi publications":
            event_type = "economic_research_or_data"
        elif source == "rbi press releases":
            event_type = "central_bank_announcement"

    enriched = dict(item)
    enriched.update({
        "company_names": companies,
        "symbols": symbols,
        "sectors": sorted(set(sectors)),
        "event_type": event_type,
        "verification_status": verification,
        # Market impact is deliberately not inferred from headline keywords.
        "market_impact": "not_assessed",
    })
    return enriched
