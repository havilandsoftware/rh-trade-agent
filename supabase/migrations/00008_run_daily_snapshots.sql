-- Per-day portfolio snapshot for a backtest run.
-- Enables time-series equity curves, drawdown charts, and cross-run comparisons.

CREATE TABLE IF NOT EXISTS rht_run_daily_snapshots (
    id              uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    run_id          uuid        NOT NULL REFERENCES rht_backtest_runs(id) ON DELETE CASCADE,
    date            date        NOT NULL,
    portfolio_value numeric(14,2) NOT NULL,   -- cash + mark-to-market positions
    cash            numeric(14,2) NOT NULL,
    unrealised_pnl  numeric(14,2) NOT NULL DEFAULT 0,
    open_positions  int          NOT NULL DEFAULT 0,
    sentiment_avg   numeric(5,4),              -- mean VADER score across held tickers
    vix             numeric(8,4),              -- VIX at this date (from macro)
    yield_curve     numeric(8,4),              -- 10Y-3M spread (inversion = recession)
    created_at      timestamptz  DEFAULT now(),
    UNIQUE (run_id, date)
);

CREATE INDEX IF NOT EXISTS rht_run_daily_snapshots_run_date
    ON rht_run_daily_snapshots (run_id, date);
