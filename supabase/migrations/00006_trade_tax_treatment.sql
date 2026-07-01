-- Add hold duration and tax treatment tracking to backtest trades.
-- hold_days: number of calendar days the position was held before closing.
-- tax_treatment: 'short_term' (< 365 days) or 'long_term' (>= 365 days).

ALTER TABLE rht_backtest_trades
    ADD COLUMN IF NOT EXISTS hold_days integer,
    ADD COLUMN IF NOT EXISTS tax_treatment text CHECK (tax_treatment IN ('short_term', 'long_term'));
