-- RLS policies for rht_ prefixed tables in public schema

alter table rht_sessions enable row level security;
alter table rht_portfolio enable row level security;
alter table rht_mock_trades enable row level security;
alter table rht_watchlist enable row level security;
alter table rht_market_snapshots enable row level security;
alter table rht_agent_memory enable row level security;
alter table rht_progress_snapshots enable row level security;

-- Anon key: read-only (dashboard)
create policy "anon read rht_sessions" on rht_sessions for select using (true);
create policy "anon read rht_portfolio" on rht_portfolio for select using (true);
create policy "anon read rht_mock_trades" on rht_mock_trades for select using (true);
create policy "anon read rht_watchlist" on rht_watchlist for select using (true);
create policy "anon read rht_market_snapshots" on rht_market_snapshots for select using (true);
create policy "anon read rht_agent_memory" on rht_agent_memory for select using (true);
create policy "anon read rht_progress_snapshots" on rht_progress_snapshots for select using (true);

-- Full access for all authenticated roles (agents use service_role key)
create policy "auth full rht_sessions" on rht_sessions for all using (true);
create policy "auth full rht_portfolio" on rht_portfolio for all using (true);
create policy "auth full rht_mock_trades" on rht_mock_trades for all using (true);
create policy "auth full rht_watchlist" on rht_watchlist for all using (true);
create policy "auth full rht_market_snapshots" on rht_market_snapshots for all using (true);
create policy "auth full rht_agent_memory" on rht_agent_memory for all using (true);
create policy "auth full rht_progress_snapshots" on rht_progress_snapshots for all using (true);
