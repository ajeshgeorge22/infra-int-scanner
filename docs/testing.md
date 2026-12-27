# Testing

No test needs a paid service or a real cluster.

| Suite | Command | Checks |
|---|---|---|
| Backend | `cd backend && pytest` | Agents, connectors, supervisor, API, security, database |
| Backend on PostgreSQL | Set `TEST_DATABASE_URL`, then `pytest tests/api tests/orchestration` | Queue, locking and migrations on the real database |
| Backend style and types | `ruff check . && ruff format --check . && mypy app` | |
| Frontend | `cd frontend && npm test` | Formatting, forms, chart axes, map layout, page behavior |
| Frontend style and types | `npm run lint && npm run typecheck` | |
| Browser | `npm run build && npm run test:e2e` | Complete user flow in Chromium, with marked findings and nodes |
| Diagrams, links and secrets | `python scripts/check_repo.py` | Broken links, credentials, unfinished code |

On a fast machine, `pytest -n 4` runs the backend tests in parallel.

The browser tests start the API, a worker, the [fixture server](../demo/fixtures/server.py) and the built dashboard
themselves. Install the browser once with `npx playwright install chromium`. Set `E2E_SCREENSHOTS=1` to save pictures
of each page in `frontend/e2e-screenshots/`.

For PostgreSQL tests, use a disposable database, because its tables are emptied:

```bash
docker run --rm -d --name infra-test-pg -e POSTGRES_PASSWORD=test -p 127.0.0.1:55480:5432 postgres:17-alpine
TEST_DATABASE_URL=postgresql+psycopg://postgres:test@127.0.0.1:55480/postgres pytest tests/api tests/orchestration
docker stop infra-test-pg
```

What has been tested against live services is listed in [implementation-status.md](implementation-status.md).
