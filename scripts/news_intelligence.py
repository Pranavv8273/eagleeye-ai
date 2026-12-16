"""Deterministic, evidence-preserving enrichment for EagleEye RSS headlines.

Classifies headline topics and maps curated company aliases. This is screening,
not fact verification, materiality analysis, price prediction, or a trading signal.
"""
from __future__ import annotations

import csv
import io
import re
from urllib.parse import urlsplit

# A primary-source label is assigned only when the article URL itself is hosted
# on an official exchange or regulator domain. Feed names alone are not proof.
PRIMARY_SOURCE_DOMAINS = {
    "nseindia.com",
    "bseindia.com",
    "sebi.gov.in",
    "rbi.org.in",
}

def _is_domain_or_subdomain(host: str, domain: str) -> bool:
    return host == domain or host.endswith("." + domain)

def source_verification(item: dict) -> str:
    raw_url = str(item.get("source_url", "")).strip()
    try:
        host = (urlsplit(raw_url).hostname or "").lower().rstrip(".")
    except ValueError:
        host = ""
    if not host:
        return "unverified"
    if any(_is_domain_or_subdomain(host, domain) for domain in PRIMARY_SOURCE_DOMAINS):
        return "primary_source"
    return "secondary_only"

NSE_EQUITY_MASTER_URLS = (
    "https://archives.nseindia.com/content/equities/EQUITY_L.csv",
    "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv",
)
NSE_NIFTY500_URLS = (
    "https://archives.nseindia.com/content/indices/ind_nifty500list.csv",
    "https://nsearchives.nseindia.com/content/indices/ind_nifty500list.csv",
)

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

# Heuristic macro transmission channels; not measured exposures or price forecasts.
MACRO_SECTOR_RULES = [
    (("crude oil", "brent", "oil prices"), ("Potential exposure: Oil & Gas", "Potential exposure: Aviation", "Potential exposure: Paints & Chemicals")),
    (("repo rate", "monetary policy", "cash reserve ratio", "crr"), ("Potential exposure: Banking", "Potential exposure: NBFC", "Potential exposure: Real Estate")),
    (("rupee depreciation", "rupee weakens", "currency depreciation"), ("Potential exposure: IT Services", "Potential exposure: Pharmaceuticals", "Potential exposure: Oil & Gas")),
    (("monsoon", "rainfall deficit", "drought"), ("Potential exposure: Agriculture", "Potential exposure: Fertilisers", "Potential exposure: Rural Consumption")),
    (("government capex", "capital expenditure", "infrastructure spending"), ("Potential exposure: Capital Goods", "Potential exposure: Infrastructure", "Potential exposure: Cement & Steel")),
    (("bond yields", "government bond yield", "g-sec yield"), ("Potential exposure: Banking", "Potential exposure: NBFC", "Potential exposure: Real Estate")),
    (("cpi inflation", "consumer price inflation", "food inflation"), ("Potential exposure: Consumer Staples", "Potential exposure: Consumer Discretionary")),
]

EVENT_RULES = [
    ("quarterly_results", ("quarterly results", "financial results", " q1 results", " q2 results", " q3 results", " q4 results", "earnings", "net profit", "profit rises", "profit falls")),
    ("order_or_contract", ("order win", "bags order", "secures order", "receives order", "contract worth", "work order", "letter of award")),
    ("operational_disruption", ("fire at", "plant shutdown", "production halted", "outage", "accident", "operations disrupted", "force majeure")),
    ("merger_or_acquisition", ("acquisition", "acquires", "to acquire", "merger", "amalgamation", "stake sale", "divestment")),
    ("fundraising_or_debt", ("fund raise", "fundraising", "qualified institutional", "qip", "preferential issue", "rights issue", "ncd", "debenture", "borrowing", "bond issue")),
    ("promoter_or_insider_activity", ("promoter stake", "promoter holding", "insider trading", "bulk deal", "block deal", "pledge", "shareholding pattern")),
    ("dividend_or_corporate_action", ("dividend", "bonus issue", "stock split", "buyback", "record date", "rights entitlement")),
    ("management_change", ("appointed as", "resigns", "resignation", "ceo", "chief executive", "managing director", "board approves appointment")),
    ("guidance_or_outlook", ("guidance", "outlook", "forecast", "raises its forecast", "cuts its forecast", "capex plan")),
    ("macro_or_monetary_policy", ("repo rate", "monetary policy", "inflation", "consumer price index", "cpi", "gross domestic product", "gdp", "fiscal deficit", "policy rate", "liquidity adjustment", "cash reserve ratio", "crr", "statutory liquidity ratio", "slr")),
    ("regulatory_action", (" sebi ", " rbi ", "regulator", "regulatory", "penalty", "fine imposed", "show cause", "suspension", "restriction", "compliance", "directions issued")),
    ("tender_or_procurement", ("tender", "request for proposal", "request for quotation", "e-tender", "procurement", "bid submission", "expression of interest")),
]

def _contains_phrase(text: str, phrase: str) -> bool:
    phrase = phrase.strip().lower()
    if not phrase:
        return False
    if len(phrase) <= 4 and phrase.isalnum():
        return re.search(r"(?<![A-Za-z0-9])" + re.escape(phrase) + r"(?![A-Za-z0-9])", text, re.I) is not None
    return phrase in text

def parse_nse_equity_master(csv_text: str) -> dict[str, dict]:
    """Parse NSE's public equity list and retain ordinary EQ-series shares."""
    reader = csv.DictReader(io.StringIO(csv_text))
    if not reader.fieldnames:
        raise ValueError("NSE equity master has no CSV header")
    columns = {name.strip().upper(): name for name in reader.fieldnames if name}
    symbol_col = columns.get("SYMBOL")
    company_col = columns.get("NAME OF COMPANY") or columns.get("COMPANY NAME")
    series_col = columns.get("SERIES")
    if not symbol_col or not company_col or not series_col:
        raise ValueError("NSE equity master schema is not recognised")
    master = {}
    for row in reader:
        symbol = (row.get(symbol_col) or "").strip().upper()
        company = " ".join((row.get(company_col) or "").strip().split())
        series = (row.get(series_col) or "").strip().upper()
        if symbol and company and series == "EQ":
            master[symbol] = {"company_name": company, "sector": ""}
    if len(master) < 100:
        raise ValueError(f"NSE equity master unexpectedly small: {len(master)} rows")
    return master


def parse_nifty500_industries(csv_text: str) -> dict[str, str]:
    """Parse NSE Nifty 500 constituents and their published industry labels."""
    reader = csv.DictReader(io.StringIO(csv_text))
    if not reader.fieldnames:
        raise ValueError("Nifty 500 file has no CSV header")
    columns = {name.strip().upper(): name for name in reader.fieldnames if name}
    symbol_col = columns.get("SYMBOL")
    industry_col = columns.get("INDUSTRY")
    if not symbol_col or not industry_col:
        raise ValueError("Nifty 500 industry file schema is not recognised")
    industries = {}
    for row in reader:
        symbol = (row.get(symbol_col) or "").strip().upper()
        industry = " ".join((row.get(industry_col) or "").strip().split())
        if symbol and industry and not symbol.startswith("DUMMY"):
            industries[symbol] = industry
    if len(industries) < 100:
        raise ValueError(f"Nifty 500 industry file unexpectedly small: {len(industries)} rows")
    return industries


def enrich(item: dict, company_master: dict[str, dict] | None = None) -> dict:
    headline = " " + " ".join(str(item.get("headline", "")).split()).lower() + " "
    event_type = "unclassified"
    for category, phrases in EVENT_RULES:
        if any(_contains_phrase(headline, phrase) for phrase in phrases):
            event_type = category
            break

    symbols, companies, sectors = [], [], []
    for symbol, info in COMPANIES.items():
        if any(_contains_phrase(headline, alias) for alias in info["aliases"]):
            symbols.append(symbol)
            companies.append(info["aliases"][0])
            sectors.append(info["sector"])

    # Match full registered names from NSE's current EQ list; never match bare tickers.
    for symbol, info in (company_master or {}).items():
        if symbol in symbols:
            continue
        company_name = info.get("company_name", "")
        if company_name and _contains_phrase(headline, company_name):
            symbols.append(symbol)
            companies.append(company_name)
            if info.get("sector"):
                sectors.append(info["sector"])

    # Labelled macro transmission channels; these are watchlist links only.
    for phrases, labels in MACRO_SECTOR_RULES:
        if any(_contains_phrase(headline, phrase) for phrase in phrases):
            sectors.extend(labels)

    source = str(item.get("source_name", "")).strip().lower()
    verification = source_verification(item)

    if event_type == "unclassified":
        feed_fallbacks = {
            "rbi tenders": "tender_or_procurement",
            "rbi notifications": "regulatory_action",
            "rbi speeches": "central_bank_communication",
            "rbi publications": "economic_research_or_data",
            "rbi press releases": "central_bank_announcement",
        }
        event_type = feed_fallbacks.get(source, event_type)

    enriched = dict(item)
    enriched.update({
        "company_names": companies,
        "symbols": symbols,
        "sectors": sorted(set(sectors)),
        "event_type": event_type,
        "verification_status": verification,
        "market_impact": "not_assessed",
    })
    return enriched
