-- Historical backtesting schema
-- Enables deterministic replay of market conditions with multiple strategy configs

-- Stores fetched OHLCV + news for a ticker+date combination (seed once, replay forever)
create table if not exists rht_historical_data (
  id          uuid primary key default gen_random_uuid(),
  ticker      text not null,
  date        date not null,
  open        numeric(12,4),
  high        numeric(12,4),
  low         numeric(12,4),
  close       numeric(12,4) not null,
  volume      bigint,
  news        jsonb,    -- array of {headline, source, sentiment_score, published_at}
  macro       jsonb,    -- VIX, fed_rate, sector_etf at that date
  fetched_at  timestamptz not null default now(),
  unique (ticker, date)
);

create index if not exists rht_historical_data_ticker_date on rht_historical_data(ticker, date);

-- A named backtest run: config + aggregate results
create table if not exists rht_backtest_runs (
  id               uuid primary key default gen_random_uuid(),
  name             text not null,
  description      text,
  tickers          text[] not null,
  start_date       date not null,
  end_date         date not null,
  starting_balance numeric(12,2) not null default 5000.00,
  strategy_config  jsonb not null,   -- copy of .env risk params + signal thresholds
  status           text not null default 'pending'
                     check (status in ('pending', 'running', 'complete', 'failed')),
  final_balance    numeric(12,2),
  total_return_pct numeric(8,4),
  win_rate_pct     numeric(8,4),
  max_drawdown_pct numeric(8,4),
  sharpe_ratio     numeric(8,4),
  total_trades     int,
  approved_trades  int,
  blocked_trades   int,
  error_message    text,
  created_at       timestamptz not null default now(),
  completed_at     timestamptz
);

-- Individual simulated trades within a backtest run
create table if not exists rht_backtest_trades (
  id                  uuid primary key default gen_random_uuid(),
  run_id              uuid not null references rht_backtest_runs(id) on delete cascade,
  ticker              text not null,
  date                date not null,
  action              text not null check (action in ('BUY', 'SELL')),
  shares              numeric(12,4) not null,
  price               numeric(12,4) not null,
  total_value         numeric(12,2) generated always as (shares * price) stored,
  signal_scores       jsonb,
  indicator_scores    jsonb,   -- RSI, MACD, BB at time of trade
  risk_label          text check (risk_label in ('LOW', 'MEDIUM', 'HIGH', 'BLOCKED')),
  status              text not null check (status in ('approved', 'blocked')),
  pnl                 numeric(12,2),  -- realised P&L when position closed
  rationale           text
);

create index if not exists rht_backtest_trades_run_id on rht_backtest_trades(run_id, date);

-- Cross-run comparison: which strategy config won, and why
create table if not exists rht_backtest_comparisons (
  id              uuid primary key default gen_random_uuid(),
  name            text not null,
  run_ids         uuid[] not null,
  winner_run_id   uuid references rht_backtest_runs(id),
  summary         jsonb,    -- per-run stats side-by-side
  learnings       text[],   -- extracted insights (e.g. "RSI threshold 65 outperformed 70")
  created_at      timestamptz not null default now()
);

-- RLS: anon read, service_role full access
alter table rht_historical_data enable row level security;
alter table rht_backtest_runs enable row level security;
alter table rht_backtest_trades enable row level security;
alter table rht_backtest_comparisons enable row level security;

create policy "anon read rht_historical_data" on rht_historical_data for select using (true);
create policy "anon read rht_backtest_runs" on rht_backtest_runs for select using (true);
create policy "anon read rht_backtest_trades" on rht_backtest_trades for select using (true);
create policy "anon read rht_backtest_comparisons" on rht_backtest_comparisons for select using (true);

create policy "auth full rht_historical_data" on rht_historical_data for all using (true);
create policy "auth full rht_backtest_runs" on rht_backtest_runs for all using (true);
create policy "auth full rht_backtest_trades" on rht_backtest_trades for all using (true);
create policy "auth full rht_backtest_comparisons" on rht_backtest_comparisons for all using (true);
