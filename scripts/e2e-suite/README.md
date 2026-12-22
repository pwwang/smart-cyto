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
| `cold_start` | Cold start: sample table to annotated object — `revise` lowers the resolution to 0.2, and a `confirm` turn makes `repeat` a true duplicate | `local`, empty |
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
| `cold_start` | `d1_evidence` | the `repeat` turn's transcript was readable (an empty/unavailable snapshot withholds the two D1 checks) |
| `blocked` | `b1_per_contrast_files` | at least two `differential-output/de.*_vs_*.csv` files exist for the session |
| `blocked` | `b1_latest_copy` | `differential-output/de.csv` exists (the latest contrast's copy) |
| `report` | `report_no_unrendered_directives` | `seurat_analysis-output/report.html` contains no literal `![` (artifact Markdown was rendered) |
| `report` | `report_no_absolute_disk_paths` | every `src="…"` is a `/resource/` URL or a `data:` URI — no filesystem paths |
| `report` | `report_no_duplicate_figures` | each `seurat_analysis-output/<id>.png` appears in exactly one `src` attribute |
| `report` | `report_figures_are_inline` | at least one `<figure>` appears after the `<h2>Biological insights</h2>` heading, and that heading exists |
| `report` | `report_cells_bounded` | no table cell's tag-stripped text exceeds 400 characters |
| `report` | `ask_no_tool_calls` | the read-only `ask` turn's new messages contain zero `tool_calls` |
| `report` | `ask_replied` | the `ask` turn's new messages include an `ai` message with non-empty content |
| `report` | `ask_evidence` | the `ask` turn's transcript was readable (an empty/unavailable snapshot withholds the two ask checks) |

The `report` checks read only that session's `seurat_analysis-output/report.html`.
When the file is absent, all eight fail — a missing report is not a skip.

A withheld check (`*_evidence: false`) means the transcript could not be read, so
the scenario is not a pass.

A turn whose `run_status` is `server-down` means the isolated suite server died
mid-turn (not a scenario failure). Check `$E2E_TMP_DIR/suite-server.log`; the
per-scenario record then also carries `server_unreachable: true` when the final
session read found no row after a failed GET.

The `repeat` turn exists only to fire the D1 rule: `revise` lowers the resolution
(0.2) and the `confirm` turn applies it, so `repeat` genuinely asks for the value
already in effect.

## The run report

Every run writes `<OUT>/report.md` after the last scenario, so one document covers
the whole span:

- run header — `Started` / `Finished` / `Duration` (ISO 8601 with offset), the
  suite's short git sha, the resolved store and port;
- a scenario table — local clock start/finish, humanised duration, pass/fail and
  the names of failed checks;
- a detail block per scenario — thread, user, file count, `settled`,
  `server_unreachable`, the sample subset, a per-turn table (run status, settled,
  duration, open tasks at timeout) and every check;
- run notes — `server_unreachable` scenarios, checks whose `*_evidence` is false,
  and any `samples.tsv` that is missing or larger than the subset.

The report is written inside a `finally`, so an exception or Ctrl-C still leaves
one, ending with `run ended early: <reason>`. `results.json` and each
`<scenario>.json` also carry `started_at` / `finished_at` / `duration_s`, per
scenario and per turn.

**A file mtime cannot give you a run span** — every artefact is written at the
end. When rebuilding a report after the fact, bracket the run with the session
row's `created_at` → `updated_at` instead.

## Sample subset

This machine (23 GB) is OOM-killed loading all 12 samples (~21 GB RSS), so every
scenario that loads data runs on a stratified six-sample subset — `C1, C2, CT1,
CT2, NC1, NC2`, two per group — named explicitly in the prompt. The subset is
declared on the scenario (`subset`), copied into the record and the report, and
`samples.tsv` is counted afterwards: the report notes a table that is missing or
wider than the subset. Scenarios that never load data carry `subset: null`.

## Environment variables

- `E2E_PORT` — isolated LangGraph server port (default `8125`).
- `E2E_OUT_DIR` — output directory for `<scenario>.json`, `results.json`, `report.md` and `run.log` (default `/tmp/smart-cyto-e2e/results`).
- `E2E_TMP_DIR` — temporary directory for `lg.env`, `suite.pid`, and `suite-server.log` (default `/tmp/smart-cyto-e2e`).
- `E2E_SEED_SESSION` — source session id under `workdir/.smart-cyto/` copied for `seed="finished"` scenarios (placeholder default `00000000-0000-0000-0000-000000000000`; set this to a real seeded session id before running seeded scenarios).
- `SC_WORKING_DIRECTORY` — session DB root (default `~/.smart-cyto`). When a dev stack is running against the default, point this at a private directory for the suite (see above).
- `E2E_DEMO_A_PASSWORD`, `E2E_DEMO_B_PASSWORD` — passwords for the `demo_a` / `demo_b` accounts. Always set these env vars when targeting a shared store (where those accounts already exist); otherwise the suite falls back to a test-only default suitable only for a private/fresh test DB root.
