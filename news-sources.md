EagleEye AI — News Intelligence Source Registry

Version: 0.1
Purpose: Build a reliable, traceable news intelligence system for Indian intraday markets.

1. Official sources — highest priority

Source	Information	URL
NSE	Corporate announcements, filings, results	https://www.nseindia.com/companies-listing/corporate-filings-announcements
BSE	Company announcements and disclosures	https://www.bseindia.com/corporates/ann.html
SEBI	Regulations, circulars, enforcement actions	https://www.sebi.gov.in/
RBI	Monetary policy, banking notifications	https://www.rbi.org.in/
Company Investor Relations	Results, presentations, management commentary	Official company websites

2. Financial news — secondary sources

Source	Coverage	URL
Reuters	Global and Indian financial markets	https://www.reuters.com/markets/
Economic Times	Indian markets and companies	https://economictimes.indiatimes.com/markets
Business Standard	Corporate and financial news	https://www.business-standard.com/markets
Moneycontrol	Indian market developments	https://www.moneycontrol.com/news/business/markets/
CNBC-TV18	Market reporting and interviews	https://www.cnbctv18.com/market/

3. Video intelligence

Monitor permitted and accessible sources:

* Company earnings calls
* Management interviews
* Official company webcasts
* Financial news channels
* Market analysis videos

Capture video title, channel, URL, publication time, transcript availability and relevant timestamps.

Do not bypass access restrictions or assume unrestricted transcript access.

4. Required information for every news item

* Original headline
* Source name
* Original source URL
* Publication timestamp
* Collection timestamp
* Affected company
* NSE symbol, when verified
* Sector
* Event category
* Key factual claims
* Verification status
* Potential market impact
* Duplicate reference, if applicable

5. Event categories

1. Quarterly results and earnings
2. Revenue and order wins
3. Management guidance
4. Mergers and acquisitions
5. Fundraising and debt
6. Regulatory developments
7. Promoter and insider activity
8. Dividends and corporate actions
9. Management changes
10. Operational disruptions
11. RBI and macroeconomic developments
12. Sector developments

6. Verification rules

* Primary source: Original exchange, regulator or company disclosure.
* Corroborated: Supported by independent credible sources.
* Secondary only: Reported by a media publisher without primary confirmation.
* Unverified: Not independently checked.
* Disputed: Credible sources conflict.

Never classify an unverified claim as confirmed.

7. Market impact assessment

Classify potential impact as:

* High
* Medium
* Low
* Unclear
* Not assessed

Record the reasoning and evidence. Impact classification must not automatically determine bullish or bearish direction.

8. Engineering requirements

* Preserve original source links.
* Store publication time separately from collection time.
* Detect duplicate headlines and URLs.
* Map companies to verified NSE symbols.
* Prefer primary disclosures over media summaries.
* Maintain historical records.
* Record source failures and collection latency.
* Respect source access policies, licensing and rate limits.
* Never fabricate missing timestamps or market data.

9. Development sequence

1. Validate official source access.
2. Build the first permitted news collector.
3. Normalize and store collected items.
4. Implement duplicate detection.
5. Implement company and symbol mapping.
6. Add source verification.
7. Add impact classification.
8. Connect the intelligence engine to the EagleEye dashboard.

10. Safety restrictions

EagleEye is advisory only.

No automatic trading. No fabricated news. No unsupported predictions. No buy/sell signal based on a headline alone.

If evidence or market data is insufficient, return NO TRADE.
