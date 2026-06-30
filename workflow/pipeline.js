export const meta = {
  name: 'rh-trade-agent-pipeline',
  description: 'Run the 15-minute trading agent pipeline across all phases',
  phases: [
    { title: 'Info Gathering', detail: 'Fetch prices, sentiment, macro in parallel' },
    { title: 'Watchlist', detail: 'Score tickers, ADD/REMOVE decisions' },
    { title: 'Monitor', detail: 'Generate trade signals per ticker in parallel' },
    { title: 'Arbitrator', detail: 'Apply dual risk gate to all pending trades' },
    { title: 'Progress', detail: 'Update P&L, write progress snapshot' },
    { title: 'Memory', detail: 'Flush learnings to file' },
  ],
}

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

// Phase 3: Monitor (parallel per ticker — handled by the agent itself)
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
  'Run the progress agent for the active session. Execute: uv run python -m agents.progress. Report current balance and P&L.',
  { label: 'progress', phase: 'Progress' }
)
log(`Progress: ${progressResult}`)

log('Pipeline cycle complete.')
return { info: infoResult, watchlist: watchlistResult, monitor: monitorResult, arbitrator: arbitratorResult, progress: progressResult }
