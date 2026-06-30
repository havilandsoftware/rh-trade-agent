-- rh-trade-agent schema — tables live in public schema with rht_ prefix
-- to coexist safely with other projects in the shared Supabase instance

-- sessions
create table if not exists rht_sessions (
  id               uuid primary key default gen_random_uuid(),
  started_at       timestamptz not null default now(),
  reset_at         timestamptz,
  starting_balance numeric(12,2) not null default 5000.00,
  current_balance  numeric(12,2) not null default 5000.00,
  status           text not null default 'active' check (status in ('active', 'reset')),
  notes            text
);

-- portfolio
create table if not exists rht_portfolio (
  id          uuid primary key default gen_random_uuid(),
  session_id  uuid not null references rht_sessions(id),
  ticker      text not null,
  shares      numeric(12,4) not null default 0,
  avg_cost    numeric(12,4),
  updated_at  timestamptz not null default now()
);

-- mock_trades
create table if not exists rht_mock_trades (
  id                  uuid primary key default gen_random_uuid(),
  session_id          uuid not null references rht_sessions(id),
  ticker              text not null,
  action              text not null check (action in ('BUY', 'SELL')),
  shares              numeric(12,4) not null,
  price               numeric(12,4) not null,
  total_value         numeric(12,2) generated always as (shares * price) stored,
  rationale           text,
  signal_scores       jsonb,
  risk_score          numeric(5,4),
  risk_label          text check (risk_label in ('LOW', 'MEDIUM', 'HIGH', 'BLOCKED')),
  arbitrator_verdict  text,
  status              text not null default 'pending_review'
                        check (status in ('pending_review', 'approved', 'blocked')),
  logically_deleted   boolean not null default false,
  ts                  timestamptz not null default now()
);

-- watchlist
create table if not exists rht_watchlist (
  id            uuid primary key default gen_random_uuid(),
  session_id    uuid references rht_sessions(id),
  ticker        text not null,
  added_at      timestamptz not null default now(),
  removed_at    timestamptz,
  remove_reason text,
  signal_score  numeric(5,4)
);

-- market_snapshots
create table if not exists rht_market_snapshots (
  id            uuid primary key default gen_random_uuid(),
  ticker        text not null,
  ts            timestamptz not null default now(),
  price         numeric(12,4),
  volume        bigint,
  price_history jsonb,
  sentiment     jsonb,
  macro         jsonb
);

create index if not exists rht_market_snapshots_ticker_ts on rht_market_snapshots(ticker, ts desc);

-- agent_memory
create table if not exists rht_agent_memory (
  id             uuid primary key default gen_random_uuid(),
  agent_name     text not null,
  memory_type    text not null check (memory_type in ('learning', 'signal_history', 'block_postmortem')),
  content        text not null,
  session_id     uuid references rht_sessions(id),
  ticker         text,
  created_at     timestamptz not null default now(),
  superseded_at  timestamptz,
  tags           text[]
);

-- progress_snapshots
create table if not exists rht_progress_snapshots (
  id              uuid primary key default gen_random_uuid(),
  session_id      uuid not null references rht_sessions(id),
  ts              timestamptz not null default now(),
  balance         numeric(12,2),
  total_pnl       numeric(12,2),
  win_count       int,
  loss_count      int,
  blocked_count   int,
  best_trade_id   uuid references rht_mock_trades(id),
  worst_trade_id  uuid references rht_mock_trades(id),
  market_context  jsonb
);
