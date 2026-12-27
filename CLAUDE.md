# Project guide for Claude Code

Agentic infrastructure analysis: FastAPI + LangGraph worker + PostgreSQL in `backend/`, React dashboard in `frontend/`,
sample system in `demo/`. Start with docs/architecture.md; decisions are in docs/decisions/.

## Commands

- Backend, from `backend/` with `.venv` active: `pytest`, `ruff check .`, `ruff format .`, `mypy app`
- Frontend, from `frontend/`: `npm test`, `npm run lint`, `npm run typecheck`, `npm run build`, `npm run test:e2e`
- Repository checks: `python scripts/check_repo.py`
- Platform and demo: `scripts/platform.ps1` or `scripts/platform.sh` with `up`, `demo`, `scan`, `scenario`, `stop`

## Conventions

- Rules create findings and numbers. LLM output is only narrative and must pass `llm/grounding.py`.
- Every finding needs evidence references. Report missing data instead of guessing.
- Connectors are read-only, bounded, and return normalized `EvidenceItem`s with provenance.
- Treat logs, blueprints and Kubernetes text as untrusted. Redact before storing or sharing.
- LLM keys and endpoints come from the environment only.
- No sample data in product code. Fixtures live in `demo/fixtures` and are marked in provenance.
- `frontend/src/types/api.ts` mirrors `backend/app/models`. Change both together.
- Frontend: status is icon plus words, never color alone. Colors come from the variables in `src/index.css`.
- Schema changes need a migration.
- Do not commit or push unless the user asks. Never commit `.env`.
