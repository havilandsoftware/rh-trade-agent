-- Add tax tracking columns to rht_progress_snapshots
-- Short-term vs long-term capital gains tracking for the Progress agent.

alter table rht_progress_snapshots add column if not exists tax_estimate numeric(12,2);
alter table rht_progress_snapshots add column if not exists short_term_pnl numeric(12,2);
alter table rht_progress_snapshots add column if not exists long_term_pnl numeric(12,2);
