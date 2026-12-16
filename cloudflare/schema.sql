PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS news_items (
  id TEXT PRIMARY KEY,
  headline TEXT NOT NULL,
  source_name TEXT NOT NULL,
  source_url TEXT NOT NULL,
  canonical_url TEXT NOT NULL UNIQUE,
  published_at TEXT,
  discovered_at TEXT,
  collected_at TEXT NOT NULL,
  company_names_json TEXT NOT NULL DEFAULT '[]',
  symbols_json TEXT NOT NULL DEFAULT '[]',
  sectors_json TEXT NOT NULL DEFAULT '[]',
  event_type TEXT NOT NULL DEFAULT 'unclassified',
  verification_status TEXT NOT NULL DEFAULT 'discovery_only',
  market_impact TEXT NOT NULL DEFAULT 'not_assessed',
  provider TEXT NOT NULL DEFAULT 'unknown',
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_news_collected_at ON news_items(collected_at DESC);
CREATE INDEX IF NOT EXISTS idx_news_published_at ON news_items(published_at DESC);
CREATE INDEX IF NOT EXISTS idx_news_event_type ON news_items(event_type);
CREATE INDEX IF NOT EXISTS idx_news_verification ON news_items(verification_status);

CREATE TABLE IF NOT EXISTS collection_runs (
  id TEXT PRIMARY KEY,
  provider TEXT NOT NULL,
  started_at TEXT NOT NULL,
  finished_at TEXT,
  status TEXT NOT NULL,
  records_seen INTEGER NOT NULL DEFAULT 0,
  records_inserted INTEGER NOT NULL DEFAULT 0,
  error_summary TEXT
);

CREATE INDEX IF NOT EXISTS idx_collection_runs_started ON collection_runs(started_at DESC);


-- Daily price history from Yahoo Finance's unofficial chart endpoint.
-- This is historical daily data, not a live or exchange-licensed feed.
CREATE TABLE IF NOT EXISTS price_bars (
  symbol TEXT NOT NULL,
  trading_date TEXT NOT NULL,
  open REAL,
  high REAL,
  low REAL,
  close REAL NOT NULL,
  adjusted_close REAL NOT NULL,
  volume INTEGER,
  provider TEXT NOT NULL,
  retrieved_at TEXT NOT NULL,
  PRIMARY KEY (symbol, trading_date)
);

CREATE INDEX IF NOT EXISTS idx_price_bars_symbol_date
ON price_bars(symbol, trading_date DESC);
