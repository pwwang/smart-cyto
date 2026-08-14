# Smart-Cyto — Progress Report (Jul 15 → Aug 12, 2026)

**39 commits** (+15,076 / −11,091 lines across 212 files) across three work
bursts. The project went from "agent that can discover datasets and render
sample-table plots" to "full scRNA-seq analysis agent" — Seurat analysis +
scplotter visualization toolsets, automated QC reporting, async subagent
delegation of the load/QC/report flow, a hardened resource-serving pipeline,
and a codebase cleaned of all starter-template remnants.

## What shipped this month

### feature burst 1 (6 commits)

- **Resource handling & session management** (`314a442`) — plot PNGs served
  through the session server, `/resource/` path infrastructure
- **Async subagent results popup** (`d49e09a`) — `/api/subagent-result` fetches
  completed async-subagent runs and renders them in a popup
- **Scroll-to-chat** (`9bc23dd`) + **MessageBubble** (`8e6b184`) — message
  rendering and navigation polish in the subagent monitor
- **6 more Seurat functions** (`9e950ac`) — SCTransform, ScaleData,
  SelectIntegrationFeatures, SketchData, TopFeatures, TransferData
- **Architecture docs** (`1c1efeb`) — first detailed CLAUDE.md

### feature burst 2 (5 commits)

- **Seurat analysis + scplotter visualization toolsets** (`3c37093`) — 39
  Seurat analysis functions and 7 scplotter plot functions registered on the
  main agent as first-class MCP tools (function discovery → arg validation →
  execution via the R session)
- **`read_sampletable`** (`3a76ef3`) — prevents the visualization subagent's
  infinite column-guessing loop
- **Recursion limit** (`49b91d1`) — agent no longer hits `GraphRecursionError`
  on long tool chains
- **Orphaned-run cancellation** (`6991993`) — deleting a session cancels its
  running subagents
- **Session history stability** (`80a7fc6`) — reliable history loading and
  auto-title refresh

### audit, fixes, cleanup, QC feature (27 commits)

A full code review pass per the standing instructions: verify the code, fix
what's broken, and never trust the `.md` files.

#### Fixes

- **Agent URL resolution centralized** (`e7fe776`) — plot images are now
  served through a request-time proxy that works in every deployment (the
  previous build-time approach 404'd in Docker); also fixed a broken import
  that failed the Docker build.
- **DeepSeek reasoning fix wired** (`ac55bb5`) — multi-turn tool calling with
  the DeepSeek thinking model was silently dropping reasoning state; the fix
  was written but never imported, and it's now active.
- **Resource serving hardened** (`909ecc3`) — plot files are only served from
  within the working directory (anything outside is rejected); an abandoned
  resource server and dead config removed.
- **Run-status display** (`b02f38a`) — completed background subagents now show
  "Done" instead of a raw internal status string.
- **Middleware & R-session hygiene** (`da8dcae`, `4411ced`) — dead config
  removed; fixed a startup race where the first R call could fail while R was
  still cold-starting; tests now skip cleanly when R is absent.
- **TypeScript checking re-enabled** (`2e814b4`) — `next build` is green with
  full type checking (one real error fixed).

#### Cleanup

- **Dependencies aligned** (`b456c2d`) — `pandas`/`h5py` moved into the base
  agent install (they were extras-only, breaking base installs); Python pinned.
- **Frontend template dead code removed** (`7c0aa63`) — showcase files, unused
  UI components, and 5 unneeded dependencies deleted.
- **Agent template dead code removed** (`d55c447`) — demo subagent, A2UI
  schemas, stray files deleted.
- **Catalogs & docs synced** (`5547e56`, `1dc3a18`) — 17 orphaned plotthis doc
  files deleted (the catalog has 31 functions, not ~59); the refresh scripts
  that created the orphans now prune stale docs themselves.

#### New feature: automated QC reporting

- **`run_qc_report`** (`9fc5dc8`) — one tool call for a per-sample QC summary
  table (cell counts, pass rate, nCount_RNA / nFeature_RNA / percent.mt
  medians/means vs. thresholds) **and** QC violin plots for the loaded Seurat
  object. `percent.mt` is computed on demand, grouping works by any metadata
  column (default `Sample`), and plot failures degrade to a note instead of an
  error. Calling QC before any data is loaded returns a clean
  "call `load_seurat` first" message instead of crashing the R session.
- **Popup-able HTML QC report** — the tool also writes a self-contained HTML
  report (summary table + violin plots) served through the same pipeline and
  returns its URL. The chat message keeps just the summary table plus a
  `[View detailed QC report]` link — clicking it opens a modal popup (new
  `ReportViewer` in the chat layout) instead of navigating away, so the chat
  stays compact and deterministic.
- **Async Seurat subagent delegation** — loading, QC, and report generation
  now run in a dedicated `seurat_qc_agent` background subagent. The
  loading/QC/report tools moved off the main agent, so delegation is the only
  path (enforced by tool availability, not prompt instructions). The main
  agent returns control immediately after launching (it never blocks on the
  heavy R work) and presents the QC summary + report link when the user asks.
  The subagent shares the session's R process, so the loaded object is
  immediately available for downstream analysis — while the sample-table
  visualizer keeps its own R session, so sample-table plots run concurrently
  with the load.

#### New feature: Seurat object persistence (qs2) + unsupervised clustering

- **Seurat object persistence** — after `load_seurat` succeeds, the object is
  saved to the session's `seurat_object.qs2` (biopipen.utils qs2 format; like
  `samples.tsv`, it lives in the session working directory and is shared by
  every agent in the session). The main agent now distinguishes "load from
  `samples.tsv`" (no persisted object yet) from "reuse the persisted object"
  and skips re-importing raw data.
- **Automatic reload** — every analysis call checks whether the persisted file
  is newer than the in-memory copy (or nothing is in memory, e.g. after an R
  session restart) and reloads it before the call (logged in the R-session
  log). Results persisted by one agent therefore reach every R session in the
  session automatically — no manual reload, no raw re-import.
- **`seurat_prep_agent`** (async subagent) — unsupervised clustering:
  NormalizeData → FindVariableFeatures → ScaleData → RunPCA → FindNeighbors →
  FindClusters (multi-resolution, default 0.5). Its tools live only on its own
  server, so the main agent must delegate. When it finishes, it overwrites the
  common `seurat_object.qs2` with the clustered object — and every other
  agent's R session picks up the clustered object automatically via the
  reload check. Cell type annotation and reference mapping are the planned
  extensions.
- **Seurat v5 multi-layer fix** — Seurat v5 stores the data as per-sample
  split layers, which broke `GetAssayData`-based plotting ("GetAssayData
  doesn't work for multiple layers in v5 assay"). The save step now joins the
  layers before persisting, so the qs2 file — and therefore every reloaded
  object — has plain `counts/data/scale.data`. The QC violin plots render
  again on real data.

#### Frontend tests

- **First frontend test suite** (`npm test`; vitest + React Testing Library)
  — 19 tests covering the two highest-risk untested surfaces: session
  management (empty-thread filtering, create-reuse, delete/rename, error
  handling) and render logic (subagent status labels + results popup, the
  QC report popup). `npx tsc --noEmit` and `npm run build` stay green.

#### Docs

- **CLAUDE.md + .env.example synced to code** (`ed6fbe1`) — 13 main-server
  tools (was 2), `read_sampletable`, resource-proxy flow, `force_setup` +
  `seurat_obj` persistence, env table minus dead `SC_PORT`, LangSmith vars,
  7 pytest tests, `/api/subagent-result`.
- **README rewritten** (`e39f1ab`) — the stock CopilotKit template (A2UI
  showcase, todo example) replaced with the real project.

## Verification

| Check | Result |
|-------|--------|
| pytest suite (R session IPC, 8 tests) | ✅ 8/8 |
| frontend test suite (`npm test`, vitest + React Testing Library) | ✅ 19/19 |
| `npx tsc --noEmit` | ✅ clean |
| `next build` with full type checking | ✅ green |
| **End-to-end via API on real data** (live LLM, `workdir/prepared-data`, 12 samples / 343MB) | ✅ discover → load_seurat → run_qc_report in one conversation |
| — load_seurat on real data | ✅ 43,194 cells × 18,931 features, first try |
| — run_qc_report on real data | ✅ per-sample summary (12 groups, pass rates, medians/means) + 3 violin plots |
| — plot PNGs | ✅ on disk, served via `/resource/` (200, image/png, 1080×720) |
| — plots in chat | ✅ embedded as markdown images (`![QC violin plots](/resource/…)`), served via the frontend proxy (200, image/png) |
| — QC report in chat | ✅ summary table + `[View detailed QC report]` link, no inline images; verified in a third end-to-end run |
| — report popup | ✅ HTML report serves 200 text/html via the frontend proxy; its 3 violin PNGs serve 200 image/png; chat layout opens `/resource/*.html` links in a modal |
| **Async subagent delegation e2e** (live LLM, real data) | ✅ main agent launched the `seurat_qc_agent` background subagent and returned control immediately — the load/QC/report tools are no longer on the main agent (10 tools, was 13) |
| — concurrent sample-table work | ✅ the main agent launched the sample-table visualizer in the same batch — plotting ran concurrently with Seurat loading (both tasks "success") |
| — subagent flow | ✅ `get_load_seurat_args` → `load_seurat` (43,194 × 18,931, first try) → `run_qc_report` (12-group summary + 3 violin PNGs + HTML report) on the shared R session |
| — report presentation | ✅ follow-up message triggered the result; final message = summary table + `[View detailed QC report]` link, 0 inline images; report serves 200 text/html via the frontend proxy |
| `run_qc_report` before `load_seurat` | ✅ friendly error, R session survives |
| `qc_report.R` standalone (real R 4.4.3 + Seurat) | ✅ group split, percent.mt auto-compute |
| Agent import smoke (`SC_TESTING=true`) | ✅ |
| **qs2 persistence + clustering e2e** (live LLM, real data, one conversation) | ✅ |
| — load → qs2 save | ✅ `load_seurat` → `seurat_object.qs2` (155.3 MB) saved automatically |
| — QC report | ✅ 3 violin plots on the joined-layer object |
| — main agent distinguishes samples.tsv vs qs2 | ✅ `get_seurat_object_status` → "found" → "analysis can start directly" (skips re-load) |
| — object reuse after R-session restart | ✅ a restarted R session reloaded the object from qs2 (~10 s) instead of re-importing raw data — exactly 1 raw load in the whole session log (the initial one); repeated twice |
| — `seurat_prep_agent` clustering | ✅ delegated as a background task; summary presented: **22 clusters across 43,857 cells** (res 0.5, seed 42) |
| — qs2 overwritten by prep | ✅ file grew 155.3 → 412.3 MB (PCA loadings, neighbor graphs, cluster labels) |
| — clustered object reuse after another restart | ✅ a restarted R session reloaded the clustered qs2, QC report regenerated, no raw reload |
| — post-prep analysis | ✅ UMAP colored by cluster rendered and embedded in chat (`![UMAP colored by cluster](/resource/…)`) — the main agent's R session picked up the clustered object automatically |

The end-to-end runs found five real bugs (all fixed; the R-session bugs
regression-tested):

1. **Split R session** — during long operations the R session's heartbeat
   paused, Python falsely declared it dead, launched a second session, and the
   two split the work (session state landed in one, later calls ran in the
   other). Liveness is now based on the process itself, not the heartbeat.
2. **Masked errors** — a failed argument evaluation was reported as "Unknown
   function" instead of the real cause; the real error now surfaces.
3. **Broken scplotter calls** — plot functions called without their package
   namespace failed; the tool now qualifies them (`scplotter::`).
4. **Plots invisible in chat** — the tool returned working plot URLs, but the
   agent pasted them as bare text; the system prompt and tool docs now
   instruct embedding each URL as a markdown image. Verified end-to-end.
5. **API-created sessions invisible in the sidebar** — sessions created
   outside the UI (e.g. by API-driven runs) were hidden as "empty, never-used
   threads"; their creation time is now backfilled from the conversation
   history, so they appear in the sidebar correctly.

**Not re-verified:** the Docker image build (static verification only — the
previously failing import is fixed; no Docker daemon in this environment).
Needs a networked/CI environment.

## Next steps

1. **Docker build on CI** — confirm the standalone image builds with the fixed
   import and request-time resource proxy.
2. **`seurat_prep_agent` extensions** — the clustering skeleton is in place;
   next: **cell type annotation** (marker-based and/or reference-based) and
   **mapping to a reference** dataset, following the same pattern
   (get-args → run → overwrite qs2 → automatic reload).
3. **QC report extensions** — per-group threshold overrides, doublet scores,
   and a combined multi-panel figure (single PNG instead of three) would round
   it out.
