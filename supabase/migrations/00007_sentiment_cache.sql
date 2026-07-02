-- Sentiment score cache keyed by ticker + date.
-- score: 0.0 (very bearish) → 0.5 (neutral) → 1.0 (very bullish) via VADER.
-- source: 'vader_live' (real headlines) | 'vader_historical' (random-walk approximation)

CREATE TABLE IF NOT EXISTS rht_sentiment_cache (
    id          uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    ticker      text        NOT NULL,
    date        date        NOT NULL,
    score       numeric(5,4) NOT NULL DEFAULT 0.5,
    source      text        NOT NULL DEFAULT 'vader_historical',
    created_at  timestamptz DEFAULT now(),
    UNIQUE (ticker, date)
);

CREATE INDEX IF NOT EXISTS rht_sentiment_cache_ticker_date
    ON rht_sentiment_cache (ticker, date);
