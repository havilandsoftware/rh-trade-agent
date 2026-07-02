-- Consolidated market signals timeseries table.
-- One row per signal source per date. Replaces the scattered macro JSON blob
-- in rht_historical_data and the separate rht_sentiment_cache with a single
-- queryable log that the watcher can slice by category.
--
-- Categories:
--   macro         — VIX, yields, USD, inflation, fed funds, M2 supply
--   commodity     — oil (WTI/Brent), gold, silver, copper, natural gas
--   sector        — sector ETF daily returns (XLF, XLK, XLE, XLV, ...)
--   sentiment     — VADER/FinBERT news sentiment per ticker
--   congress      — STOCK Act trade disclosures by members of Congress
--   insider       — SEC Form 4 insider buy/sell filings
--   ipo           — upcoming / recent IPO events
--   options_flow  — unusual options activity (volume vs. OI spikes)
--   earnings      — earnings surprise + guidance vs. consensus
--   rates         — Fed decision outcomes, FOMC meeting dates, rate path

CREATE TABLE IF NOT EXISTS rht_market_signals (
    id          uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    date        date        NOT NULL,
    category    text        NOT NULL,   -- one of the categories above
    source      text        NOT NULL,   -- e.g. 'yfinance', 'quiverquant', 'sec_form4'
    ticker      text,                   -- NULL for market-wide signals (macro, rates)
    signal_key  text        NOT NULL,   -- e.g. 'vix', 'oil_wti', 'congress_trade', 'ipo_date'
    value_num   numeric(18,6),          -- numeric value when applicable
    value_text  text,                   -- text/JSON payload for non-numeric signals
    meta        jsonb,                  -- extra context: {member, party, amount_range, ...}
    created_at  timestamptz DEFAULT now(),
    UNIQUE (date, category, ticker, signal_key)
);

CREATE INDEX IF NOT EXISTS rht_market_signals_date       ON rht_market_signals (date DESC);
CREATE INDEX IF NOT EXISTS rht_market_signals_category   ON rht_market_signals (category, date DESC);
CREATE INDEX IF NOT EXISTS rht_market_signals_ticker     ON rht_market_signals (ticker, date DESC)
    WHERE ticker IS NOT NULL;
CREATE INDEX IF NOT EXISTS rht_market_signals_key        ON rht_market_signals (signal_key, date DESC);

-- RLS
ALTER TABLE rht_market_signals ENABLE ROW LEVEL SECURITY;
CREATE POLICY "anon read rht_market_signals"  ON rht_market_signals FOR SELECT USING (true);
CREATE POLICY "auth full rht_market_signals"  ON rht_market_signals FOR ALL    USING (true);
