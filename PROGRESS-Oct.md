# Smart-Cyto — Process Log (since Sept 10, 2026)

Per user instruction: all progress from Aug 14, 2026 onward is recorded here
(instead of PROGRESS.md). Renamed to PROGRESS-Sept.md on 2026-09-09; the log is
continuous (same content and history as PROCESS-Sept.md).

## AskUserQuestion feature

**Request:** Add a tool like Claude Code's AskUserQuestion — when the agent is
unsure, it pops up options in the UI for the user to choose.

- Explored CopilotKit v2 HITL options: `useHumanInTheLoop` (tool-based) vs
  `useInterrupt` (graph-paused).
- Verified the mechanism in the installed stack: `CopilotKitMiddleware.wrap_model_call`
  (`agent/.venv/.../copilotkit/copilotkit_lg_middleware.py:452-468`) injects
  frontend tool definitions into the model's tool list — so a frontend-only
  `useHumanInTheLoop` tool reaches the deepagents main agent with **zero Python
  changes**.
- User chose **inline card in chat** over Claude-Code-style modal.
- Design: `ask_user_question(question, options[2..4])` + Skip button; main agent
  only (async subagents have no UI); no multiSelect in v1.
- Spec revision (user feedback): added an **Other** button — toggles a free-text
  input so the user can describe an option not listed; typed text is returned
  to the agent verbatim.
- Design spec written and committed: `docs/superpowers/specs/2026-08-14-ask-user-question-design.md`
- Implementation plan written: `docs/superpowers/plans/2026-08-14-ask-user-question.md`
  (4 tasks: card TDD → hook wiring → prompt guidance → e2e + docs).
- Task 1 done: `AskUserQuestionCard` component with 5 passing vitest tests.
- Task 2 done: `useAskUserQuestion` hook wired into `HomePage`; type-check clean.
- Task 3 done: main_sys.md teaches the agent when/how to use `ask_user_question`.
- Task 4 done — **e2e verified in the browser** (fresh session, real DeepSeek LLM):
  1. Agent called `ask_user_question` ("Which visualization would you like to
     see?") → inline card with 3 options + Other… + Skip rendered in chat.
  2. Clicking "Sample table bar chart" returned the choice to the agent; it
     continued ("You chose the sample table bar chart…") and ran the workflow.
  3. Q&A record stays in the transcript after answering (complete-state render).
  4. Other flow: free-typed "grayscale for publication" reached the agent
     ("The user selected grayscale for publication. I'll update the bar chart
     task to use a grayscale palette."). Submit enabled with text, disabled
     when empty (also unit-tested).
  5. Skip button: covered by unit test (not e2e'd — no extra LLM round trip).
- **E2E finding (pre-existing, unrelated to this feature):** chat rendering
  stalls when an assistant message carries multiple parallel tool calls
  (e.g. DeepSeek emitting `check_mcp` + `get_seurat_object_status` +
  `get_current_time` in one message) — live stream and restore both stop after
  the first tool result; old single-tool-call threads render fully. Root cause
  not yet investigated; needs its own ticket.

## UI consistency fixes

User reported timing inconsistencies: title not renamed timely, selected
session's conversation not loading after reload. Systematic investigation
(browser repro + source tracing) found three root causes:

1. **Conversation truncated after reload** — root cause chain: the CopilotKit
   runner's `connect` replays compacted historic run events to the client
   (`InMemoryAgentRunner.connect`), and the client replaces its whole message
   list on `MESSAGES_SNAPSHOT`. The @ag-ui/langgraph adapter's snapshot
   conversion (`h()`) includes system messages and mangles/truncates
   multi-tool-call + subagent messages — so the replay clobbered the correct
   list that `loadHistory`'s `setMessages` had just set (race). Fixed at the
   source: route.ts patches `getStateAndMessagesSnapshots` to re-convert
   checkpoint messages with the app's own `langChainToAGUIMessage` (system
   messages filtered, fallback to adapter on failure) — commit `418ac08`.
   Defense in depth: loadHistory re-asserts its correct list 1.5s later when
   the client list shrank (covers stale pre-fix run histories in the current
   server process) — commit `6d5b312`.
2. **Title not renamed timely** — the auto-title middleware runs a background
   LLM call after the first exchange (can land 30-60s+ after the run starts),
   but the sidebar only refreshed at one-shot +3s/+6s timers, so the title
   usually never appeared until a manual reload. Fixed: poll sessions every
   5s until the title appears (max 60s) — verified e2e: title landed ~21s
   after the message, no manual refresh.
3. **Selected session lost on reload** — the selection lived only in React
   state; a reload always jumped to the most-recently-updated session. Fixed:
   persist the selection to localStorage (`smart-cyto:current-session`) and
   restore it on mount (fallback to most recent when gone). 3 new hook tests.

Verified in browser: session persists across reload; stale and fresh threads
render their full history; live runs render completely; auto-title lands
without manual refresh. Suite 27/27 green (4 files: chat-layout, subagent
monitor, use-sessions, ask-user-question), `tsc --noEmit` clean.

## UI QA pass

Systematic browser QA of the whole UI after the consistency fixes
(report: `.gstack/qa-reports/qa-report-localhost-2026-08-14.md`). Three new
bugs found and fixed:

- **ISSUE-001 (high)** — agent hallucinated absolute hosts on report links
  (`http://localhost:8080/resource/...`) which bypassed the popup and opened a
  dead tab. Fixed in ChatLayout (normalize any `/resource/*.html` href to the
  frontend origin, popup always) + prompts now forbid adding host/port.
  Commits `190f647`, `c66cbba`.
- **ISSUE-002 (medium)** — attachments invisible: CopilotKit only renders its
  attachment queue in the default layout; the custom ChatLayout got no
  attachment props, so files silently attached with no queue/remove UI.
  Disabled attachments until CopilotKit exposes the queue to custom layouts.
  Commit `1986cae`.
- **ISSUE-003 (medium)** — the fixed w-96 sidebar (384px) squeezed the chat to
  zero width on mobile viewports. Sidebar hidden below `lg` breakpoint
  (proper drawer deferred). Commit `cedaaf6`.
- **Deferred (low):** no user-facing theme toggle (`toggleTheme` is agent-only).

Verified working across the board: session CRUD + empty reuse + popup
(search/select/Escape), suggestions, streaming, tool cards, report popup,
SubAgentMonitor scroll-to-chat, mobile chat usable, zero console errors.
Suite 29/29 green (after the two ISSUE-001 regression tests in
chat-layout/index.test.tsx), `tsc --noEmit` clean.

## Documentation sync vs code

Documentation audit of `README.md`, the AskUserQuestion plan/spec,
and this log against the code at `b6c1acd`. Every claim below was checked by
reading the source (or running the command named); no doc was trusted as
evidence. Docs were edited; no source file was touched.

Findings fixed:

- **README** — "13 MCP tools" → the main agent registers **11** MCP tools plus
  `check_mcp` (`agent/main.py:26`, count of `@mcp.tool()` in
  `agent/src/mcp_server/main.py`).
- **README** — "two subagents / three FastMCP servers" → **four** subagents and
  **five** MCP servers (`agent/main.py:32`, `agent/src/mcp_server/__init__.py:88`).
- **README** — scripts table omitted `test` / `test:watch`; added
  (`package.json:14-15`).
- **README** — testing section claimed 7 pytest tests and no frontend suite →
  **8** pytest tests, plus the vitest suite (4 files, 29 tests) documented.
- **README** — project-structure tree listed only two subagents; now lists all
  four.
<!-- - **CLAUDE.md** — "7 pytest tests" → **8**.
- **CLAUDE.md** — "Registers MCP tools and three subagents" → **four**
  subagents (`agent/main.py:32`).
- **CLAUDE.md** — frontend call stack said "attachments enabled" → **disabled**
  in `src/app/page.tsx:181` (commit `1986cae`); the sidebar hiding below `lg`
  (`cedaaf6`) and the ChatLayout report popup (`190f647`) are now reflected too.
- **CLAUDE.md** — Docker section said the compose stack runs three services →
  **four** (`aimock`, `agent`, `app`, `tests`; `docker-compose.test.yml`), and
  the `tests` service mounts a path outside this repo.
- **CLAUDE.md** — API-route table described the copilotkit route as only
  patching `dispatchEvent`; it creates the `LangGraphAgent` (graphId
  `main_agent`) with `AutoStopAgentRunner` and applies all four patches. -->

Checked and found already correct (no edit): the four `route.ts` patches and
their descriptions; the five-server MCP table, mount paths and tool lists
(11 / 1 / 5 / 3 / 2 tools); the four subagent descriptions and their daemon
tags; the env-var tables (all `SC_*`/`AGENT_URL`/`LANGGRAPH_DEPLOYMENT_URL`
reads match `agent/src/config.py` and `src/lib/agent-url.ts`;
`COPILOTKIT_TELEMETRY_DISABLED` and the `LANGSMITH_*` vars are consumed by
third-party packages); the `/api/sessions/{id}/state`, `/api/subagent-status`,
`/api/subagent-result` routes; the SQLite IPC / qs2 persistence sections.

Plan file: all 19 steps ticked, status note added — implemented across
`822e62c`, `553af9f`, `9dc20c4`, `15ec17d`, docs `562a8c5` (the shipped
`render` keeps a Q&A record in the `complete` state, which the plan's Task 2
snippet predates). The design spec already matched the shipped code
(`complete`-state record documented in `9dc20c4`/`2c5e71f`), so no addendum
was needed.

Verification commands run (real results):

```
npm test                                          → 4 files, 29 tests passed
npx tsc --noEmit                                  → exit 0, no output
SC_TESTING=true .venv/bin/python -m pytest src/mcp_server/tests/ -q
                                                  → 8 passed in 61.12s
```

Unresolved: `docker-compose.test.yml`'s `agent` service still passes
`OPENAI_API_KEY`/`OPENAI_BASE_URL` while `agent/src/config.py` requires
`SC_LLM_MODEL` — the stack is unchanged since the initial commit and was not
exercised here, so the docs were left describing the file as-is.

## Design audit: session data-object lifecycle (Sep 9, 2026)

The owner dictated the intended design of a session's data object: 10X matrices
→ an inferred sample table (with user-supplied grouping) → a subagent loads +
QCs → a preparation step → then requests are either exploration (read-only) or
modification; one object stays resident in an R daemon so requests never reload
raw data. This is now documented at `docs/design/data-object-lifecycle.md`
(design statement verbatim + stages/actors/daemon contract/concurrency model),
audited claim-by-claim against the code at `d340dfe`.

Result: 9 of 16 claims aligned; 4 partial (the main agent cannot *read* the
sample table — `read_sampletable` is on the visualize server only; prep
produces PCA only, no UMAP/tSNE; the read-only/modification split exists only
as prose; the sample table is resident but never "replaced"); 3 gaps (asking is
sequential rather than concurrent with discovery; **a modification is never
written back to `seurat_object.qs2`** — only `load_seurat` and `run_seurat_prep`
save, and the reload guard can silently revert the object; **"explore while
prep runs" is impossible** — one tag ⇒ one daemon ⇒ one call at a time, so a
queued exploration call times out behind prep).

The audit also found 6 further defects: a timed-out call is never cancelled and
still executes later; re-running discovery overwrites `samples.tsv` wholesale
and drops metadata attached by `edit_sampletable`; the QC report's summary table
is hardcoded to group by `Sample` while its violin plots use the requested
column; a failed qs2 persist is downgraded to a note on a "success" result; no
read-only/mutating flag in either catalog; no stage marker on the persisted
object. Each gap is written up with mechanism, user-visible symptom and remedy
options in §2.3 + "Open gaps" of the design document.

Owner note: the design owner continues this project with Hermes Agent from
2026-09 onward; the gap fixes are recorded in the section that follows.

## Gap fixes from the design audit (Sep 9, 2026)

All eight gaps recorded above were addressed in one pass (13 files, +571/−55,
5 new tests; suite **13 passed in 124.6 s**, R parse checks green):

- **G1 (a modification never reached disk)** — every modifying call now
  autosaves. The daemon's Seurat-capture branch calls `smartcyto_autosave()`,
  which saves to the session's `seurat_object.qs2` inside `tryCatch` and
  reports `object_modified` / `persisted` (+ `persist_error`) on the tool
  result. The capture signal doubles as the read-only/mutating classifier
  (G7), so no catalog change was needed.
- **G8 (no stage marker)** — each save writes a `seurat_object.json` sidecar
  (`stage` = loaded|prepared|modified, `saved_at`, `n_cells`, `n_features`,
  `reductions`, `has_clusters`, `size_bytes`); `get_seurat_object_status`
  reports the stage and keeps its previous message when the sidecar is absent.
- **G3 (timed-out calls still executed)** — a call still `pending` at its
  deadline is marked `cancelled` and the daemon's claim is status-guarded, so
  it never executes; a call already `running` is reported as still completing
  in the background.
- **G4 (re-discovery discarded metadata)** — a re-scan is merged onto the
  existing `samples.tsv` by `Sample` (scan columns win, `Group`/clinical
  columns preserved, new samples appended) and the response reports
  `preserved_columns` / `added_samples` / `dropped_samples`.
- **G5 (QC grouping mismatch)** — one resolved `group_by` now drives the
  summary table, the violin plots and the HTML header.
- **G6 (silent persist failure)** — the qs2 save is retried once and always
  reports `persisted`; a failure is a `WARNING:` note the QC subagent is
  instructed to relay, and prep's "no qs2" error names the likely cause.
- **G2 (exploration blocked behind prep)** — messaging only: a timeout now
  names the call holding the R session, and the prompt tells the agent that a
  queued request is not an analysis failure. Splitting the daemon tags remains
  an owner decision.

Caveats to watch: autosave serializes the whole object synchronously inside
each modifying call (cost unmeasured on large datasets), and samples a re-scan
no longer finds are retained in the table while being reported as
`dropped_samples`.

## End-to-end run + G9

Drove the real agent through a full session on the real dataset
(`workdir/prepared-data`, 12 CellRanger samples) via the LangGraph API — 8 user
messages, all runs succeeded (~10.5 min wall clock; 43,194 cells × 18,931
features): discover + `Group` (Control/CT/NC) → `load_seurat` + `run_qc_report`
(`seurat_qc_agent`) → `run_seurat_prep` clustering (`seurat_prep_agent`) →
`RunUMAP` + `AddModuleScore` (modifications) → per-cluster summary → R daemon
killed mid-session → the same query again.

What the run proved and exposed:

- **G1 verified on real data.** Both modifying calls returned
  `object_modified: true` with `"…; saved to …/seurat_object.qs2"`; the sidecar
  ended at `stage: "modified"` (reductions pca+umap, has_clusters true,
  401 MB qs2). After the daemon was killed, the next daemon (pid 528520) logged
  `[persist] reloading seurat_obj from …/seurat_object.qs2 (mtime 21:12:45)` and
  answered the post-modification query — the modification survived. Read-only
  calls correctly reported `object_modified: false` (16 of 18).
- **G9 (new, fixed).** `discover_dataset` did not resolve relative paths: the
  e2e's first scan (`./workdir/prepared-data`) found nothing while the absolute
  path found all 12 samples. Relative paths now resolve against
  `SC_MCP_WORKING_DIRECTORY` (`~` expanded), the response names the path
  actually scanned, and 3 new tests cover it (16 tests green in 118.9 s).
- **G10 (new, open).** Metadata columns (module scores, QC metrics) cannot be
  aggregated through the catalog — `AverageExpression`, `PseudobulkExpression`
  and `FoldChange` only see assay features, so the agent refused to hand over
  numbers and returned a bar chart instead. Decision: add a general, guarded
  R-code execution tool as the fallback for "no catalog function fits".
- **G11 (new, open).** R-only argument forms need the `r:` prefix
  (`dims = "r:1:30"`): plain `"1:30"` and JSON lists fail with confusing Seurat
  errors (the agent needed four attempts). Fix: document the `r:` form in the
  tool-argument footnotes.
- **Gene drop.** `AddModuleScore` silently ignored `CD79B`/`CD37` (absent from
  the dataset — the score is 3-gene, not 5); the tool result should report the
  requested features that were not found.

## Gap fixes: guarded R fallback, `r:` docs, gene warnings, memory hygiene

The G10/G11 items from the e2e run, the G9b refinement, and the R-daemon memory
hygiene landed together (10 files modified, 4 new; suite **34 passed**):

- **G10 — `run_r_code`, the general fallback for "no catalog function fits".**
  A guarded snippet evaluator on the main server (`smartcyto_run_code()` in
  `seurat/run_code.R` evaluates in the daemon's `.GlobalEnv`, so `seurat_obj` is
  in scope). Guards: a static denylist checked on **both** the Python and the R
  side (`system(`, `shell(`, `download.file(`, `install.packages(`, `unlink(`,
  `writeLines(`, `eval(parse(`, `:::`, backticks, …), a 4 k-character cap, an
  empty check, and `SC_ALLOW_R_CODE` as a kill switch (documented in
  `.env.example`). A guard rejection is explicit
  (`executed: false`, `guard: <pattern>`, "this is a guard, not a sandbox") and
  never reaches the daemon; an accepted snippet that returns a `Seurat` object
  goes through the existing capture + autosave path.
- **G11 — the `r:` argument form is documented** in the tool-argument footnotes
  (`{"dims": "r:1:30"}`); a bare `"1:30"` is passed verbatim and fails inside R.
- **Gene-drop warning** — a successful feature-based `call_seurat_function` now
  reports `missing_features` plus a note when requested genes are absent from
  the object (the e2e's `AddModuleScore` had silently ignored 2 of 5 genes).
- **G9b** — `./workdir/<sample>`-style relative paths now resolve as well: the
  first existing of `MCP_WORKDIR/rel` and repo-root/`rel`, with every attempted
  path named when nothing is found.
- **Memory hygiene** — the pytest suite now reaps its R daemons **per test**
  (measured peak: 1 daemon instead of ~20 concurrent, which is what caused two
  OOM kills and one wedged WSL VM today), plus `scripts/reap-daemons.sh` for
  operators (idempotent; `--dry-run`, `--all`, `--idle-min=N`; never kills a
  daemon with a pending/running call). Documented in the design
  doc's liveness section.

Live verification on a real daemon: the metadata aggregation
(`aggregate(<col> ~ <group>, data = seurat_obj@meta.data, FUN = mean)`) returns a
table; `system("ls")` is rejected without reaching the daemon; the suite is green
(34 passed in 232 s) and leaves zero daemons behind.

## LLM cell-type annotation as a tool ↔ agent round trip

Borrows LLMCelltype's approach and adapts it to this architecture, where the MCP
tools have no LLM ability: a tool extracts the cluster markers and hands the
agent a ready-to-answer prompt; the agent's own LLM answers it; a second tool
writes the mapping back into the object and the existing autosave path persists
it. Both tools live on the `seurat_prep` server, so `seurat_prep_agent` clusters
and annotates in one background run (8 files modified + 2 new, +561/−18; suite
**54 passed in 303 s**).

- `get_cluster_markers(group_by, top_n=10, tissue, min_pct, logfc_threshold)` —
  `FindAllMarkers(only.pos = TRUE)`, top-N per cluster ordered by `avg_log2FC`;
  the full table goes to `{session}/cluster_markers.csv`, and the prompt is built
  in Python with LLMCelltype's exact wording ("one row per cell type" +
  "Reply with exactly N lines … Plain names only …"). No tissue given ⇒ a
  placeholder, never an invention.
- `set_cell_types(assignments)` — validates the cluster ids against the real
  levels (errors list them), unmapped ⇒ "Unknown", writes a clean factor
  `celltype` column, stores `{session}/cell_types.json` for audit, and returns the
  object so the daemon's capture branch autosaves it (`object_modified` /
  `persisted` reported).
- The stage sidecar carries `has_celltype`/`n_celltypes`, and
  `get_seurat_object_status` reports the annotation as an LLM-derived proposal.
- Prompts: the prep subagent runs the round trip and reports the cluster →
  cell-type table with the hallucination caveat; the main agent must pass the
  tissue context in the delegation, may plot `group.by = "celltype"`, and offers
  name revisions (re-annotation is another delegated prep task).

Three real defects were caught by *running* the round trip (not by reading it):
cluster ids leaking into the factor's levels, a length-1 list unboxing to a JSON
string, and the write summary being unreachable through the daemon's capture
path. Ceilings recorded in the design doc: the one-line-per-cluster contract has
not yet been exercised by a live LLM; all R verification used toy objects; the
sidecar assumes the `celltype` column name; clusters filtered out by
`min.pct`/`logfc.threshold` are reported as unmapped rather than asked about.

## Real end-to-end annotation run (12 samples, 43,194 cells)

A fresh thread ran the whole flow against the real dataset in `./workdir/prepared-data`
(12 CellRanger samples, Groups Control/CT/NC) with the live model: discovery → load+QC →
prepare/cluster → **annotation** → UMAP by cell type. All five driver messages returned
`success` (~11 min):

- the prep subagent ran the round trip itself: `get_cluster_markers` (26 clusters at
  resolution 0.8; 22,766 positive markers in `cluster_markers.csv`) → answered the returned
  prompt with its own knowledge → `set_cell_types`;
- the answer covered **all 26 clusters — no missing, no extra** — and the labels match the
  markers: FOXP3/IL2RA ⇒ Tregs, TRAV1-2/SLC4A10/ZBTB16/RORC ⇒ MAIT, IGHV/IGKV/JCHAIN/
  TNFRSF17 ⇒ plasma cells, HJURP/UBE2C/CENPA ⇒ proliferating, CCR7/SELL/LEF1/TCF7 ⇒ naive T;
- it used `Unknown (likely contamination/doublets)` for the two clusters carrying non-immune
  markers (CEACAM6/ZG16/TFF1 — intestinal; MFAP4/DCN/LUM/COL4A1 — stromal) instead of forcing
  a label — the honest outcome the prompt asks for;
- the write autosaved: sidecar `{"stage": "modified", "has_celltype": true, "n_celltypes": 20,
  "n_cells": 43194}`, and `cell_types.json` records the tissue, the mapping and the timestamp;
- the main agent then ran `RunUMAP(dims = 1:30)` itself and plotted
  `CellDimPlot(group_by = "celltype")`; the cluster → cell-type table is in the transcript.

**Finding (new):** the prep subagent's toolset has no embedding step, so `run_seurat_prep`
produces no UMAP — the main agent had to run `RunUMAP` afterwards. The design says preparation
should make the object ready for exploration (e.g. dimension reduction), so `run_seurat_prep`
should end with `RunUMAP` (or the prep toolset should expose it).

## Prep now produces the UMAP embedding

Fixes the gap the 12-sample run exposed: `run_seurat_prep` stopped at `FindClusters`,
so the object carried no embedding and the main agent had to run `RunUMAP` itself
before it could plot.

- `prep.R` — `RunUMAP(dims = 1:npcs)` after the clustering loop (once per prep, on the
  final assignments), behind a new `run_umap = TRUE` argument. Seurat's defaults for
  `n_neighbors`/`min_dist`; anything else is re-run through `call_seurat_function`. The
  per-resolution return shape is unchanged.
- `SeuratPrep.md` (what `get_seurat_prep_args` returns) documents the new step, the
  `run_umap` row and the reduction in its Returns section.
- New `test_seurat_prep.py` (6 tests): the sidecar `reductions` and the **persisted**
  object both carry `umap` (`Embeddings` 60×2), `run_umap = false` skips it, and the
  summary keys stay `{n_clusters, cells_per_cluster}`.
- Prompts — prep advertises the `umap` reduction and says no separate embedding step is
  needed; the main agent plots with `reduction = "umap"` instead of running `RunUMAP`
  first. The module docstrings in `mcp_server/seurat_prep.py` and
  `subagents/seurat_prep.py` no longer describe the pipeline as ending at `FindClusters`.
- Suite **60 passed** (54 + 6) in 333 s, 0 daemons left behind; live toy-object demo:
  `Reductions(obj)` → `['pca','umap']` with defaults, `['pca']` with `run_umap = FALSE`.

Known semantics: `run_umap = FALSE` skips *computing* an embedding — it does not remove
one the object already carries (the daemon reloads the persisted object).

## E2E run 2 (post-UMAP-fix) + a new silent-parameter finding

Re-ran the same five-message flow on a fresh thread (`01a08b7b-ffd1-7ed3-b3e1-14702d4d9726`,
~9 min, all messages `success`) to verify the prep/UMAP fix. Both expected changes showed up:

- the prep subagent's own report lists the new step — `NormalizeData → FindVariableFeatures
  → ScaleData → RunPCA → FindNeighbors(dims = 1:30) → FindClusters → RunUMAP(dims = 1:30)`,
  `run_umap = true` — so the documented args and the pipeline agree;
- the main agent made **zero** `RunUMAP` calls (run 1: one) and never reported that it could
  not build a UMAP; it plotted straight from the `umap` reduction.

Annotation re-verified on real data: 21 clusters (default resolution 0.5), 18,552 positive
markers, **21/21 answered — none missing, none extra**, `celltype` read back from qs2 (20
names), sidecar `has_celltype: true`. `reap-daemons.sh --all` freed 9.56 GB afterwards.

**New finding (silent parameter acceptance).** The agent's plot call used Seurat's spelling
`group.by`, but `scplotter::CellDimPlot`'s argument is `group_by`. R's `...` swallowed the
unknown key, so the plot silently grouped by **cluster identity** while its title said
"cell types" (21 legend entries = 21 clusters; run 1's call used `group_by` and showed the
20 names). The tool returned `success` either way. Same failure class as G11 (`r:` prefix)
and the silent gene drop: a wrong parameter name/value yields a wrong result instead of an
error. Proposed guard — validate `params` keys against the catalog's documented argument
list for `call_seurat_function` / `call_scplotter_function`, and fail with the documented
list (plus the closest match) instead of forwarding unknown keys to R.

## Documented-argument guard for the R-forwarding tools

E2E run 2 exposed the class: `scplotter::CellDimPlot(group.by = "celltype")` — R's `...`
swallows the unknown key, so the plot silently grouped by cluster identity while the tool
returned `success`. Same shape as the G11 (`r:`) and gene-drop findings: a wrong parameter
name yields a wrong result instead of an error.

- New `agent/src/mcp_server/param_guard.py` reads each function's `.md` doc (three shapes
  detected per doc, not assumed: R man page, markdown table, bullet list), normalizes
  separators (`.`/`-`/`_` equivalent) and classifies every supplied key:
  - a documented argument spelled differently — or a fuzzy near-miss (≥ 0.75) — is an
    **error**, naming the documented spelling, the documented argument list and
    `run_r_code` as the escape hatch for genuinely undocumented arguments;
  - an undocumented key with no near match is a **warning** (forwarded to R as-is, may be
    silently ignored) and the call still runs, so legitimate `...` passthroughs (plotthis'
    `label`, `width`, …) keep working;
  - rejections happen before R is touched and report `guard: "unknown_argument"` — the
    shape `run_r_code` already uses.
- Wired into `call_seurat_function`, `call_scplotter_function` and `run_seurat_prep`.
- Coverage measured, not assumed: all 46 docs parse (seurat: 39 man-page + 1 table +
  1 bullet; scplotter: 6 man-page + 1) — `RunUMAP` 39 args, `FindMarkers` 32,
  `CellDimPlot` 9, `SeuratPrep` 4. No doc needed an exception beyond `SeuratPrep`, which
  genuinely documents four knobs.
- Tests: 12 new (coverage, must-have arguments, typo/near-miss/unknown cases, tool-level
  rejections that assert the daemon is never called, and a live toy-object run that still
  plots). Suite **72 passed** (60 + 12) in 348 s, 0 daemons left behind.

Known ceiling: a doc's `...` extras are not enumerable, so legitimate passthrough arguments
warn on every call (e.g. `label`, `width` on `CellDimPlot`) — noisy but honest; the
alternative is silence.

## Session artifact panel in a right sidebar (Sep 10, 2026)

**Request:** "Add a sidebar on the right to show the artifacts generated in the session
(sample table file, object file, plots etc)".

**Shape.** The agent server owns the filesystem, so the listing lives there:
`GET /artifacts/{session_id}` in `agent/src/session_server.py` walks
`{SC_MCP_WORKING_DIRECTORY}/.smart-cyto/<session_id>/` (depth ≤ 3), classifies each file
(`plot`/`table`/`object`/`report`/`data`/`log`/`internal`) and returns
`{name, rel_path, url, kind, ext, size, mtime}` with `url` in the existing
`/resource/<abs path>` form. It reuses the module's existing session-dir root and the
`/resource/` containment guard, tightened with `is_relative_to(session_root)` — so a
symlink escaping the session is dropped, `..` never becomes the root, and a missing dir
returns `[]` rather than an error. A session id that is not a single path segment 404s.
The browser reaches it through `src/app/api/artifacts/[[...slug]]/route.ts`, a
request-time proxy mirroring `/resource`.

**Discovery is a walk, not a fixed list** — the real directories differ: the plot folder is
named after the daemon tag (`seurat_analysis-output/`), `cell_types.json` and
`cluster_markers.csv` only exist on annotated runs, and QC writes its HTML report beside
the plots. A hardcoded list would silently under-report.

**UI.** `ArtifactPanel` (right `aside`, `w-80`, collapsible with the choice in
`localStorage`, hidden below `lg` like the left one, wired through a new
`artifactContent` prop on `SmartCytoLayout`) groups artifacts as Plots (thumbnails, click
to enlarge in an overlay) / Tables / Objects / Reports & data / collapsed Session files.
`useArtifacts` polls every 5 s and merges as a monotonic union, so a poll that lands
mid-write can never blank the list; a failed poll keeps the list and shows the error.

**Verified** live against the real session `01a08b7b-ffd1-7ed3-b3e1-14702d4d9726` (the
12-sample PBMC run): 11 artifacts — `18.png` (thumbnail rendered in the panel),
`cluster_markers.csv` (1.4 MB), `samples.tsv`, `seurat_object.qs2` (382 MB),
`cell_types.json`, `seurat_object.json`, `qc_report.html` — plus 4 session internals under
the collapsed group. Tests: vitest **47 passed** (7 files), pytest **82 passed**
(nine files) in 351 s, `npm run build` clean with `/api/artifacts/[[...slug]]` in the
route table. Committed as `feat(ui): session artifact panel in a right sidebar`.

Docs: new `docs/design/artifact-panel.md`, a README feature bullet, and CLAUDE.md (test
counts, the three-column call-stack tree, the new API route row, an artifact-proxy
section).
