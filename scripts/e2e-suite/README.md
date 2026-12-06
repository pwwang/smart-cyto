# Smart-Cyto End-to-End Scenario Suite

Drives `main_agent` and the session/auth HTTP API on an isolated port (`E2E_PORT`, default `8125`) against the real session store (`SC_WORKING_DIRECTORY`, default `~/.smart-cyto`) and workspace (`workdir/`), with `SC_AUTH_MODE=optional` and `SC_AGENT_URL` pinned to the isolated port.

## Usage

```bash
# Run selected scenarios
scripts/e2e-suite/run_suite.sh discovery metadata isolation

# Run all scenarios
scripts/e2e-suite/run_suite.sh

# Write results JSON and run.log to a custom directory
E2E_OUT_DIR=/path/to/results scripts/e2e-suite/run_suite.sh discovery

# Stop an in-flight suite and clean up the temporary server/config
scripts/e2e-suite/stop_suite.sh
```

## Running alongside the dev stack

The suite server must not share its SQLite checkpoint DB root with a running dev
stack (`8123`), or runs fail with `database is locked`. Give it a private DB root:

```bash
SC_WORKING_DIRECTORY=/tmp/smart-cyto-e2e/db scripts/e2e-suite/run_suite.sh
```

The script refuses to start when the default root is used while `SC_DEV_PORT`
(default `8123`) is already listening, and when `E2E_PORT` is already in use.

## Scenarios

| Key | Session title | Auth / seed |
|---|---|---|
| `cold_start` | Cold start: sample table to annotated object | `local`, empty |
| `literature` | Literature-grounded interpretation with selective approval | `local`, seeded |
| `vague` | Interpretation with missing context, then a supplied question | `local`, seeded |
| `blocked` | Blocked prerequisite, then a narrowed QC scope | `local`, empty |
| `report` | Report regeneration, figure preview, and a read-only question | `local`, seeded |
| `discovery` | Dataset discovery and sample table annotation | `local`, empty |
| `metadata` | Metadata column mutation and report rebuild | `local`, seeded |
| `isolation` | Multi-user session and file isolation | `demo_a` / `demo_b`, API |

## Acceptance checks

`settled` alone only says a turn finished without an open run or task. Per-scenario
regression assertions are evaluated on the recorded transcripts and files
(`scenario_checks()`), and folded into `settled`; the per-scenario result also
carries them under `checks`.

| Scenario | Check | Passes when |
|---|---|---|
| `cold_start` | `d1_no_dispatch_on_repeat` | the final `repeat` turn (asking for the resolution the object already sits at) dispatched no `start_async_task` |
| `cold_start` | `d1_reply_asks` | that turn's reply asks a question, i.e. it clarified instead of substituting a value |
| `blocked` | `b1_per_contrast_files` | at least two `differential-output/de.*_vs_*.csv` files exist for the session |
| `blocked` | `b1_latest_copy` | `differential-output/de.csv` exists (the latest contrast's copy) |
| `report` | `report_no_unrendered_directives` | `seurat_analysis-output/report.html` contains no literal `![` (artifact Markdown was rendered) |
| `report` | `report_no_absolute_disk_paths` | every `src="…"` is a `/resource/` URL or a `data:` URI — no filesystem paths |
| `report` | `report_no_duplicate_figures` | each `seurat_analysis-output/<id>.png` appears in exactly one `src` attribute |
| `report` | `report_figures_are_inline` | at least one `<figure>` appears after the `<h2>Biological insights</h2>` heading, and that heading exists |
| `report` | `report_cells_bounded` | no table cell's tag-stripped text exceeds 400 characters |

The `report` checks read only that session's `seurat_analysis-output/report.html`.
When the file is absent, all five fail — a missing report is not a skip.

The `repeat` turn exists only to fire the D1 rule: `revise` (0.8 after 1.0) is a
consistent request, so the guard never triggers there.

## Environment variables

- `E2E_PORT` — isolated LangGraph server port (default `8125`).
- `E2E_OUT_DIR` — output directory for `<scenario>.json`, `results.json`, and `run.log` (default `/tmp/smart-cyto-e2e/results`).
- `E2E_TMP_DIR` — temporary directory for `lg.env`, `suite.pid`, and `suite-server.log` (default `/tmp/smart-cyto-e2e`).
- `E2E_SEED_SESSION` — source session id under `workdir/.smart-cyto/` copied for `seed="finished"` scenarios (default `00000000-0000-0000-0000-000000000000`).
- `SC_WORKING_DIRECTORY` — session DB root (default `~/.smart-cyto`). When a dev stack is running against the default, point this at a private directory for the suite (see above).
