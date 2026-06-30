-- Macro economic data collected by the DataCollector agent.
-- Separate from rht_market_snapshots (which holds per-ticker OHLCV).
-- One row per metric per collection cycle — never mutated, always appended.

create table if not exists rht_macro_data (
  id            uuid primary key default gen_random_uuid(),
  collected_at  timestamptz not null default now(),

  -- U.S. Treasury yields (sourced from FRED or yfinance proxy tickers)
  treasury_2y   numeric(8,4),   -- 2-year yield %
  treasury_10y  numeric(8,4),   -- 10-year yield %
  treasury_30y  numeric(8,4),   -- 30-year yield %
  yield_spread  numeric(8,4),   -- 10y − 2y spread (inversion indicator)

  -- National debt (sourced from fiscaldata.treasury.gov)
  national_debt_usd  numeric(20,2),  -- total public debt outstanding in USD
  debt_to_gdp_pct    numeric(8,2),   -- estimated debt/GDP ratio

  -- VIX fear index (already in market_snapshots.macro but kept here for time series)
  vix           numeric(8,4),

  -- Federal funds rate (sourced from FRED)
  fed_funds_rate  numeric(8,4),

  -- Congress stock disclosures (HOUSE/SENATE filings via Quiver Quantitative or House Clerk)
  congress_trades  jsonb,  -- array of {
                           --   member, party, chamber, ticker, transaction_type,
                           --   amount_range, disclosed_date, traded_date
                           -- }

  -- Source metadata
  sources  jsonb  -- { treasury_yields: "FRED", national_debt: "fiscaldata.treasury.gov", ... }
);

create index if not exists rht_macro_data_collected_at on rht_macro_data(collected_at desc);

-- RLS: anon read-only, service_role full access
alter table rht_macro_data enable row level security;
create policy "anon read rht_macro_data" on rht_macro_data for select using (true);
create policy "auth full rht_macro_data" on rht_macro_data for all using (true);
