export const meta = {
  name: 'rh-trade-agent-pipeline',
  description: 'Run the 15-minute trading agent pipeline across all phases',
  phases: [
    { title: 'Data Collection', detail: 'Fetch macro data: yields, debt, VIX, congress trades' },
    { title: 'Info Gathering', detail: 'Fetch OHLCV prices for watchlist tickers' },
    { title: 'Watchlist', detail: 'Multi-strategy score, ADD/REMOVE decisions' },
    { title: 'Monitor', detail: 'Generate trade signals per ticker' },
    { title: 'Arbitrator', detail: 'Apply risk gates and compliance checks' },
    { title: 'Progress', detail: 'Update P&L, taxes, goal progress snapshot' },
  ],
}

// Phase 0: Data Collection (independent — runs before prices so macro context is fresh)
phase('Data Collection')
const dataResult = await agent(
  'Run the data_collector agent. Execute: uv run python -m agents.data_collector. Report what was collected (yields, debt, VIX, congress trades count).',
  { label: 'data-collector', phase: 'Data Collection' }
)
log(`Macro data collected: ${dataResult}`)

// Phase 1: Info Gathering (parallel internally — handled by the agent itself)
phase('Info Gathering')
const infoResult = await agent(
  'Run the info_gathering agent for the active session. Execute: uv run python -m agents.info_gathering. Report how many tickers were updated.',
  { label: 'info-gathering', phase: 'Info Gathering' }
)
log(`Info gathering complete: ${infoResult}`)

// Phase 2: Watchlist (sequential — needs Phase 1 snapshots)
phase('Watchlist')
const watchlistResult = await agent(
  'Run the watchlist agent for the active session. Execute: uv run python -m agents.watchlist. Report tickers added/removed.',
  { label: 'watchlist', phase: 'Watchlist' }
)
log(`Watchlist update: ${watchlistResult}`)

// Phase 3: Monitor (sequential — needs watchlist)
phase('Monitor')
const monitorResult = await agent(
  'Run the monitor agent for the active session. Execute: uv run python -m agents.monitor. Report how many pending_review trades were written.',
  { label: 'monitor', phase: 'Monitor' }
)
log(`Monitor complete: ${monitorResult}`)

// Phase 4: Arbitrator (sequential — needs all pending_review trades)
phase('Arbitrator')
const arbitratorResult = await agent(
  'Run the arbitrator agent for the active session. Execute: uv run python -m agents.arbitrator. Report approved vs blocked counts.',
  { label: 'arbitrator', phase: 'Arbitrator' }
)
log(`Arbitrator: ${arbitratorResult}`)

// Phase 5: Progress (sequential — needs arbitrator verdicts)
phase('Progress')
const progressResult = await agent(
  'Run the progress agent for the active session. Execute: uv run python -m agents.progress. Report current balance, P&L, tax estimate, and % toward $1M goal.',
  { label: 'progress', phase: 'Progress' }
)
log(`Progress: ${progressResult}`)

log('Pipeline cycle complete.')
return {
  data: dataResult,
  info: infoResult,
  watchlist: watchlistResult,
  monitor: monitorResult,
  arbitrator: arbitratorResult,
  progress: progressResult,
}
