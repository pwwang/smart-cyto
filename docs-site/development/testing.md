# Testing

Smart-Cyto has a Python `pytest` suite for the agent and MCP servers, a frontend `vitest` suite with TypeScript type-checking, and a Docker Compose stack for end-to-end smoke testing against `aimock`.

## Backend tests (`pytest`)

As documented in `README.md`, the agent test suite contains **818 tests collected across 76 files** (last full run: **811 passed, 7 skipped**), covering R-daemon IPC, discovery merge, autosave/stage persistence, `run_r_code` and delegation guards, cell-type annotation, prep pipeline steps, documented-argument checks, artifact listing/preview and proxy routes, literature search/synthesis, and report evidence lanes.

Run from `agent/` with mock mode enabled:

```bash
cd agent
SC_TESTING=true .venv/bin/python -m pytest src/mcp_server/tests/ -v
```

## Frontend tests (`vitest` & TypeScript)

As documented in `README.md`, the frontend suite contains **37 files / 346 tests**, covering session state, the subagent monitor, chat layout and report popup, the `AskUserQuestion` card, artifact panel and hooks, message rendering, auth controls, and proxy routes.

Run from the repository root:

```bash
# Run once
npm test

# Watch mode
npm run test:watch

# Type-check (also enforced during `next build`)
npx tsc --noEmit
```

## End-to-end Docker smoke stack (`docker-compose.test.yml`)

`docker-compose.test.yml` builds `Dockerfile.agent` and `Dockerfile` against [`ghcr.io/copilotkit/aimock`](https://github.com/CopilotKit/aimock) (using fixtures from `./fixtures`) and runs Playwright checks against `http://app:3000`:

| Service | Role |
|---------|------|
| `aimock` | Mock OpenAI-compatible LLM server on port `4010` serving `./fixtures` |
| `agent` | Built from `Dockerfile.agent`, pointed at `http://aimock:4010/v1`, healthcheck on `http://localhost:8123/ok` |
| `app` | Built from `Dockerfile`, pointed at `http://agent:8123`, healthcheck on `http://localhost:3000/` |
| `tests` | `mcr.microsoft.com/playwright:v1.52.0-noble` running `starter-smoke` against `http://app:3000` |

Launch the stack:

```bash
docker compose -f docker-compose.test.yml up -d
```

Note that the `tests` service mounts `../../../showcase/tests:/tests`, matching the upstream starter layout. To bring up only `aimock`, `agent`, and `app` for local inspection:

```bash
docker compose -f docker-compose.test.yml up -d aimock agent app
```

For automated E2E evaluation scripts, see `scripts/e2e-suite/README.md`.
