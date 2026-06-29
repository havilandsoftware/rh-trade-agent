# rh-trade-agent

Autonomous trading research agent. Runs a 15-minute pipeline via Claude Code workflow.

## Key rules for agentic workers
- Never commit directly to main — always use feature branches
- Math module (`rh_math/`) must have zero LLM calls
- Never hard-delete mock_trades — use logically_deleted=true
- Always read memory/learnings.md and memory/instructions.md before acting as an agent
- Risk thresholds live in .env — never hard-code them
- Run `supabase start` before any agent execution or test

## Running the pipeline manually
uv run python -m agents.info_gathering
uv run python -m agents.watchlist
uv run python -m agents.monitor
uv run python -m agents.arbitrator
uv run python -m agents.progress

## Running tests
uv run pytest

## Resetting a session
uv run python -m scripts.reset [--balance 5000] [--clear-watchlist]
