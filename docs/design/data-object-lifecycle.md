# Session data-object lifecycle

Status: design description + conformance audit against HEAD `d340dfe` (branch `copilotkit`),
2026-09-09. **Updated 2026-09-09**: fixes were applied for G1, G3–G9 (G2 messaging only); each
affected gap carries its own dated `Fixes applied` block below, and this document's original
audit text is preserved verbatim. G2's tag architecture remains an owner decision.

Scope: this document describes the **design** of the session data object as stated by the
project owner, then audits the code against it. It does not propose code changes; remedies
appear only as options under [Open gaps](#open-gaps).

The owner's statement, verbatim, is the normative design:

> First we have a dataset (i.e. 10X cellranger processed matrices), the agent scans the data
> directory and infer the sample table, meanwhile it can ask user about more information of the
> samples (e.g. grouping). Once done, the subagent is going to load the data and perform QC. The
> main agent is available for user to do further analysis with the sample table (e.g. some
> statistics, visualization). Once the data is load, there is preparation to make the seurat object
> ready for exploring (e.g. visualizing dimension reduction). Then the request further on can be
> either: exploration and modification. Exploration is kind of read-only to the seurat object,
> (e.g. pull data, or visualize some features), Modification, for example, adding some module
> scores, this requires modifying the seurat object. We have an R daemon behind the scenes to call
> R functions and perform the analysis, or even generate plots. The idea is that, there will be a
> data object stays in the memory, awaiting analysis on it. At the beginning, it is the sample
> table, then it is the qc'ed object (when subagent is preparing the object, user can explore the
> qc'ed object) and then the prepared object, which gets replaced when modification is made to the
> object. This reduces the response time for users request since it doesn't have to always load the
> data.

---

## Part 1 — The design

### 1.1 Stages

A session's data object passes through four stages. "Canonical copy" means the copy that
survives a process restart.

| # | Stage | Trigger for entering | Canonical copy (durable) | Working copy (resident) |
|---|-------|---------------------|--------------------------|-------------------------|
| 0 | **Sample table** | `discover_dataset` scans a directory and writes `samples.tsv` | `{MCP_WORKDIR}/.smart-cyto/{session_id}/samples.tsv` | none — it is a plain TSV, read on demand |
| 1 | **QC'd Seurat object** | `load_seurat` runs `biopipen.utils::LoadSeuratAndPerformQC`, then `smartcyto_save_seurat` | `{session}/seurat_object.qs2` | `.GlobalEnv$seurat_obj` in the `seurat_analysis` daemon |
| 2 | **Prepared object** | `run_seurat_prep` runs the clustering pipeline and **overwrites** `seurat_object.qs2` | same `seurat_object.qs2` (overwritten in place) | same `.GlobalEnv$seurat_obj` (reassigned) |
| 3 | **Modified object** | any `call_seurat_function` whose R function returns a `Seurat` object | **none — no write occurs** (see [Gap G1](#g1-a-modification-never-reaches-disk)) | same `.GlobalEnv$seurat_obj` |

Stage 0 → 1 → 2 are transitions with an explicit persistence step. Stage 3 is a transition
with **no** persistence step: the design statement says the prepared object "gets replaced when
modification is made to the object", and in the implementation the replacement is in-memory
only.

Stages are not marked anywhere on disk or in agent state. The only on-disk signal is the
existence of `seurat_object.qs2` (`agent/src/mcp_server/main.py:205`); nothing distinguishes a
QC'd object from a prepared one, and nothing in `agent.state` records the current stage beyond
`async_tasks` (`agent/src/auto_check_async_tasks.py:34`).

**Design silent on:** whether a modification is expected to survive the daemon's lifetime. The
statement describes the replacement as happening "in the memory", which is consistent with the
implementation; it does not say the modified object must be re-persisted. This document
therefore reports the durability of stage 3 as a *design gap*, not a contradiction — but the
consequence (modifications silently revert) is a real defect regardless of intent, because the
reversion is silent.

### 1.2 Actors

| Actor | Stage 0 | Stage 1 | Stage 2 | Stage 3 |
|-------|---------|---------|---------|---------|
| **Main agent** | delegates discovery; calls `edit_sampletable` to attach metadata; may `ask_user_question` | gates on `get_seurat_object_status`; launches the QC subagent; does **not** load | launches the prep subagent; does not cluster | runs exploration/modification via `call_seurat_function` / `call_scplotter_function` |
| **`discover_dataset_agent`** (`CompiledSubAgent`, inline) | owns `discover_dataset` — walks the path, detects formats, writes `samples.tsv` | — | — | — |
| **`visualize_sampletable_agent`** (`AsyncSubAgent`) | reads `samples.tsv` (`read_sampletable`) and plots it with plotthis | may run concurrently with stage 1 (it never touches the Seurat object) | — | — |
| **`seurat_qc_agent`** (`AsyncSubAgent`) | — | owns `load_seurat` → `run_qc_report`; also performs the qs2 save | — | — |
| **`seurat_prep_agent`** (`AsyncSubAgent`) | — | may `run_qc_report` on an already-persisted object instead of reloading | owns `run_seurat_prep`; overwrites qs2 | — |
| **R daemon (`seurat_analysis`)** | — | holds `seurat_obj`; `smartcyto_qc_report` reads it | runs the prep pipeline, reassigns `seurat_obj`, saves | executes the call, captures a `Seurat` return into `seurat_obj` — **does not save** |
| **R daemon (`viz_sampletable`)** | holds the sample-table data frame as `data` | — | — | — |

Delegation is enforced by tool placement, not by prompt text: the load/QC/report tools exist
only on the `seurat_qc` server (`agent/src/mcp_server/seurat_qc.py`), the clustering tools only
on the `seurat_prep` server (`agent/src/mcp_server/seurat_prep.py:24-27`), and the main agent's
server registers neither (`agent/main.py:26`, `agent/src/mcp_server/__init__.py:83-88`).

**Design silent on:** whether the main agent reads the sample table itself. In the
implementation it cannot — `read_sampletable` is registered only on the sample-table server
(`agent/src/mcp_server/visualize_sampletable.py:35`). The main agent can only *write* the table
(`edit_sampletable`), and sees a preview solely as the write's return value
(`agent/src/mcp_server/main.py:126-131`).

### 1.3 The R-daemon contract

The resident-object design rests on five properties of the daemon.

**(a) Per-tag queue.** A `tag` maps to a SQLite database `{session_workdir}/{tag}.db`
(`agent/src/mcp_server/utils.py:175-176`). All callers sharing a tag share one daemon process
and therefore one `.GlobalEnv`. Exactly two tags exist in production code:

| Tag | DB file | Used by | Resident objects |
|-----|---------|---------|------------------|
| `seurat_analysis` | `{session}/seurat_analysis.db` | `main.py:282` (`call_seurat_function`), `main.py:455` (`call_scplotter_function`), `seurat_qc.py:117` (`load_seurat`), `seurat_qc.py:299` (`run_qc_report`), `seurat_prep.py:126` (`run_seurat_prep`) | `seurat_obj`, plus helpers sourced by setup |
| `viz_sampletable` | `{session}/viz_sampletable.db` | `visualize_sampletable.py:233` (`call_plot_function`) | `data` (the sample-table data frame) |

The tag is per-session-workdir, so two different sessions run two independent daemon pairs.

**(b) `.setup` reuse.** Before a call runs, Python enqueues a `.setup` row containing R code
when the daemon is freshly launched **or** when `force_setup=True`
(`agent/src/mcp_server/utils.py:184-189`). The daemon evaluates it in `.GlobalEnv`
(`agent/src/mcp_server/daemon.R:158-161`). Objects created by setup survive across calls
because the process survives. This is what lets `library(Seurat)` + `source(seurat_persist.R)` +
the mtime-guarded reload run before *every* `seurat_analysis` call while the heavy object stays
in memory (`agent/src/mcp_server/main.py:290-294`, `:462-466`, `seurat_qc.py:293-297`,
`seurat_prep.py:120-124`).

**(c) `r:` protocol.** Any string argument starting with `r:` is evaluated as R code in
`.GlobalEnv` before the target function is called (`agent/src/mcp_server/daemon.R:216-238`).
This is how the multi-hundred-MB `seurat_obj` is passed as the `object` argument without
serialization: the Python side sends the literal `"r:seurat_obj"`
(`agent/src/mcp_server/main.py:279-280`, `seurat_qc.py:115`, `seurat_prep.py:115`). An
evaluation failure is written as a clean call error rather than crashing the loop
(`agent/src/mcp_server/daemon.R:219-235`).

**(d) Seurat-class capture.** If a called function returns an object inheriting `Seurat`, the
daemon assigns it to `.GlobalEnv$seurat_obj` and returns a JSON-serializable status string
instead (`agent/src/mcp_server/daemon.R:282-290`). This is the *entire* mechanism by which a
modifying call replaces the resident object. It performs no persistence.

**(e) Plot fallback.** If `jsonlite::toJSON` fails on a result, the daemon assumes a plot
object, renders it to `{session}/{tag}-output/{call_id}.png`, and returns `plot://<abs-path>`
(`agent/src/mcp_server/daemon.R:294-328`). The MCP tool rewrites `plot://` to a `/resource/`
URL (`agent/src/mcp_server/main.py:498-502`, `visualize_sampletable.py:267-271`), which Next.js
proxies and `session_server.py` serves from disk, restricted to the working directories
(`agent/src/session_server.py:113-121`).

**(f) Liveness and idle rules.** Liveness is **PID-only** (`os.kill(pid, 0)`,
`agent/src/mcp_server/utils.py:93-112`) — the heartbeat freezes during any long call and must
not be read as death, or a second daemon would launch on the same DB and split `.GlobalEnv`
(this is covered by `agent/src/mcp_server/tests/test_utils.py:201`). A daemon exits after
`--stop-after` seconds with an empty queue; the default is 3600 and no production call site
overrides it (`agent/src/mcp_server/daemon.R:24`, `utils.py:146`; `_stop_after` appears only in
`tests/test_utils.py`). Note the idle timer starts when the queue empties
(`daemon.R:202` resets it on claim, `:351-356` starts it), so the window is 3600 s of *idle*
time, not 3600 s after the last modification.

That window is the accumulation risk: a daemon holds its resident object (~1 GB) for the full
3600 s, and nothing in the production path reaps one, so daemons pile up across sessions and tags.
`scripts/reap-daemons.sh` is the cleanup — it kills daemons idle longer than `--idle-min`
(default 10 min; `--all` / `--dry-run` for the other modes) and never one whose `calls` table has a
`pending`/`running` row. The pytest suite needs no reaper: it kills each test's daemons in a
function-scoped autouse fixture (`agent/src/mcp_server/tests/conftest.py:42-60`).

### 1.4 Concurrency model

One daemon = one single-threaded claim loop (`agent/src/mcp_server/daemon.R:182-194`,
`BEGIN IMMEDIATE` + `ORDER BY id LIMIT 1`) = **one call at a time, strict FIFO by row id**.

- **Serialized:** everything on `seurat_analysis` — loading, QC reporting, clustering prep,
  `call_seurat_function`, `call_scplotter_function`. This includes the two async subagents
  relative to each other and to the main agent.
- **Parallel with all of the above:** `viz_sampletable` work (sample-table plots), discovery,
  `edit_sampletable`, `get_seurat_object_status`, the catalog-lookup tools
  (`list_*` / `validate_*` / `get_*_args`), and `get_current_time` — none of these touch the
  `seurat_analysis` daemon. `discover_dataset` and `edit_sampletable` are pure Python/pandas and
  use no daemon at all.
- **Parallel across sessions:** separate session directories ⇒ separate DB files ⇒ separate
  daemons.
- Calls *within* one tool are sequential: `run_qc_report` awaits its summary call and then its
  three violin-plot calls one by one (`agent/src/mcp_server/seurat_qc.py:304-368`), all on
  `seurat_analysis`.

Note that "async subagent" means the *agent run* is asynchronous with respect to the main
graph; it says nothing about the R work, which is serialized by the daemon tag.

### 1.5 Flow diagram

```mermaid
flowchart TD
    D[data dir: 10X / loom / h5 / RDS] -->|discover_dataset_agent<br/>CompiledSubAgent, inline| S0["samples.tsv<br/>(canonical: disk)"]
    S0 -->|edit_sampletable:<br/>merge file or assign groups| S0
    S0 -.->|visualize_sampletable_agent<br/>tag=viz_sampletable, parallel| P0[plots]
    S0 -->|ask_user_question<br/>frontend HITL, blocking| S0

    S0 -->|start_async_task seurat_qc_agent<br/>load_seurat + run_qc_report| S1["seurat_object.qs2<br/>QC'd (canonical) + seurat_obj (resident)"]
    S1 -->|start_async_task seurat_prep_agent<br/>run_seurat_prep: overwrite qs2| S2["seurat_object.qs2<br/>prepared (canonical) + seurat_obj (resident)"]

    S2 -->|call_seurat_function / call_scplotter_function| S3["seurat_obj only<br/>NO SAVE -> no canonical copy"]
    S3 -->|another call| S3
    S2 -->|exploration: read-only call| P1[plot / data frame]

    S3 -.->|daemon idle 3600 s or crash| LOST[modification lost]
    S3 -.->|qs2 becomes newer than loaded_at<br/>reload guard overwrites| LOST

    subgraph daemon["R daemon (tag=seurat_analysis) - one call at a time, FIFO"]
        S1
        S2
        S3
    end
    subgraph daemon2["R daemon (tag=viz_sampletable) - independent"]
        P0
    end
```

### 1.6 Design silence

Stated explicitly rather than guessed: the design statement says nothing about (a) whether a
modification should be persisted, (b) how a client learns which stage an object is in, (c) what
happens to a queued request while a long prep holds the daemon, (d) whether re-running discovery
should preserve attached metadata, or (e) whether it is an error to run exploration during prep.
The audit below treats each of these as a gap only where the implemented behaviour has a
user-visible failure; elsewhere it notes the silence.

---

## Part 2 — Conformance check (2026-09-09)

### 2.1 Claim-by-claim table

| # | Design claim | Status | Evidence (`file:line`) | Note |
|---|--------------|--------|------------------------|------|
| C1 | Agent scans the data directory and infers a sample table | aligned | `agent/src/mcp_server/discover_dataset.py:18-55`, `:85-100`; `agent/src/mcp_server/formats/__init__.py` | Writes `Sample`/`RNAData`/`Format` via `write_samples_table`. Recursion is unbounded, though the docstring at `:19` says "immediate subdirectories" (`:36-44` recurses into every child dir, not just one level). |
| C2 | Discovery runs as a subagent | aligned | `agent/src/subagents/discover_dataset.py:7-23` | `CompiledSubAgent` → inline, no background task, no UI. The main agent waits. |
| C3 | "meanwhile it can ask user about more information" — asking interleaved with discovery | **gap** | `agent/src/prompts/main_sys.md:110-115` (workflow steps 2→3→4); `agent/src/hooks/use-ask-user-question.tsx:95-135`; `discover_dataset.py:17-23` | Sequential, not interleaved: discovery completes (inline, awaited) → *then* "if not any available, ask the user" → *then* `edit_sampletable`. The HITL card blocks on the user's click with no timeout of its own. No code path starts a question before or during the scan. |
| C4 | Metadata can be attached to the sample table (grouping) | aligned | `agent/src/mcp_server/main.py:48-131` | Two modes: `clinical_file` merge on `Sample` (`:90-104`) and `group_assignments` → new `Group` column (`:106-118`). |
| C5 | The main agent can do further analysis on the sample table | partial | `read_sampletable` is only at `agent/src/mcp_server/visualize_sampletable.py:35`; main server tool list at `agent/src/mcp_server/main.py` | The main agent cannot read the table — it must delegate to `visualize_sampletable_agent` (`main_sys.md:115-122`). It sees the table only as the return value of a *write* (`main.py:126-131`). |
| C6 | A subagent loads the data and performs QC | aligned | `agent/src/mcp_server/seurat_qc.py:114-179`; `agent/src/subagents/seurat_qc.py:31-40` | `load_seurat` calls `biopipen.utils::LoadSeuratAndPerformQC` via the daemon; tools live only on the `seurat_qc` server. |
| C7 | QC'd object becomes the resident object | aligned | `agent/src/mcp_server/daemon.R:282-290`; `agent/src/mcp_server/seurat_qc.py:153-173` | Daemon captures the `Seurat` return into `.GlobalEnv$seurat_obj`; `load_seurat` then explicitly persists it (call 2, `smartcyto_save_seurat`). |
| C8 | The QC'd object is persisted as the canonical copy | aligned | `seurat_qc.py:158-166`; `seurat_persist.R:15-36` | `{session}/seurat_object.qs2`. Failure is non-fatal and reported in `note` (`seurat_qc.py:172-173`). |
| C9 | There is a preparation step making the object ready for exploring | aligned | `agent/src/mcp_server/seurat_prep.py:47-160`; `agent/src/mcp_server/seurat/prep.R:13-43` | NormalizeData → FindVariableFeatures → ScaleData → RunPCA → FindNeighbors → FindClusters, one pass per resolution, then overwrite qs2. |
| C10 | Preparation produces what is needed to "visualize dimension reduction" (e.g. UMAP) | **partial** | `agent/src/mcp_server/seurat/prep.R:20-35` | Prep produces **PCA only** — no `RunUMAP`/`RunTSNE`. Both exist in the catalog (`agent/src/mcp_server/seurat/functions.json`) and the main prompt tells the main agent to run them itself (`main_sys.md:134`), i.e. as a *modification*, which is not persisted (see G1). |
| C11 | Exploration is read-only on the object | partial | `agent/src/mcp_server/main.py:226-328`, `:393-507`; `agent/src/mcp_server/seurat/functions.json` | Exploration is a *convention*, not an enforced property: the catalog is a flat map of 39 name→description strings with no read-only/mutating flag (grep for `read.?only|mutat|modif` over `seurat/functions.json` and `scplotter/functions.json` → 0 hits). Exploration and modification take the identical code path. |
| C12 | Modification replaces the resident object | aligned | `agent/src/mcp_server/daemon.R:282-290` | Any function returning a `Seurat` object reassigns `.GlobalEnv$seurat_obj`. |
| C13 | The replacement is durable (survives daemon exit) | **gap** | see [G1](#g1-a-modification-never-reaches-disk) | No save call exists on the modification path. |
| C14 | Reducing response time by keeping the object in memory | aligned | `daemon.R:158-161` (`.setup` reuse); `main.py:302`/`:474` (`force_setup=True`) | Packages and the object are loaded once per daemon lifetime; subsequent calls skip the load. |
| C15 | "when subagent is preparing the object, user can explore the qc'ed object" | **gap** | see [G2](#g2-exploration-is-blocked-behind-prep-not-concurrent-with-it) | Prep, exploration and plotting all share tag `seurat_analysis`: one daemon, one call at a time. |
| C16 | The sample table is the first resident object | partial | `agent/src/mcp_server/visualize_sampletable.py:224-227` | It is resident (`data` in the `viz_sampletable` daemon), but it is not *replaced* by later stages — the Seurat object is a second, separate resident object built from it. Re-running discovery overwrites `samples.tsv` wholesale (see G4). |

### 2.2 Crux claims

**Crux claim 1 — a modification never reaches disk: CONFIRMED.**

Read `call_seurat_function` end to end (`agent/src/mcp_server/main.py:226-328`). It parses
params, injects `object = "r:seurat_obj"` (`:279-280`), sets `tag = "seurat_analysis"`
(`:282`), builds a setup string whose only side effects are `library(Seurat)`, `source()`, and
`smartcyto_reload_seurat` (`:290-294`), and issues exactly one `call_rfunction` (`:297-305`)
with `force_setup=True` (`:302`). There is no second call. Contrast `load_seurat`, which issues
a second `call_rfunction` for `smartcyto_save_seurat` (`seurat_qc.py:158-166`).

Exhaustive check of the two persistence entry points:

```
$ grep -rn "smartcyto_save_seurat" --include=*.py --include=*.R .
agent/src/mcp_server/seurat/prep.R:40:  smartcyto_save_seurat(qs2_file)        <- run_seurat_prep only
agent/src/mcp_server/seurat_persist.R:15:smartcyto_save_seurat <- function(...) <- definition
agent/src/mcp_server/seurat_qc.py:159:            rfunction="smartcyto_save_seurat", <- load_seurat only
```

Both call sites are stage 1 and stage 2. Nothing on the stage-3 path saves.

The alternative save site — the daemon's Seurat-class capture — is `daemon.R:282-290`, which
assigns to `.GlobalEnv$seurat_obj` and returns a status string. It contains no `save`/`save_obj`
call (verified by reading the block).

Consequences, each independently reachable:

1. **Idle exit.** The daemon breaks out of its loop after 3600 idle seconds
   (`daemon.R:360-363`, default at `:24`; no production caller passes `_stop_after`, so the
   default always applies). A modification made shortly before that window closes is gone.
2. **Crash.** A daemon death discards `.GlobalEnv` entirely; Python marks in-flight calls
   `error` with "R daemon died unexpectedly" (`utils.py:255-263`).
3. **Silent discard by the reload guard.** `smartcyto_reload_seurat` reassigns `seurat_obj`
   from qs2 whenever the file's mtime is newer than `.smartcyto_seurat_loaded_at`
   (`seurat_persist.R:47-49`), and that marker is updated **only** inside
   `smartcyto_save_seurat` (`:30-34`) and inside the reload itself (`:69-73`) — a modification
   never refreshes it. So any later save by another actor (`load_seurat`, `run_seurat_prep`)
   makes the file newer, and the next `seurat_analysis` call — every one of which runs the
   guard with `force_setup=True` (`main.py:290-294`, `:462-466`, `seurat_qc.py:293-297`) —
   overwrites the modified object with no error and no log line visible to the agent (the
   reload writes only to `{tag}.log`, `seurat_persist.R:52-63`).
   A `run_qc_report` alone is enough to trigger this, since its setup also calls the guard
   (`seurat_qc.py:296`).

Corollary: the pipeline the main prompt itself prescribes — `RunPCA` then `RunUMAP`/`RunTSNE`
via `call_seurat_function` (`main_sys.md:132-136`) — produces a resident object that cannot
render a UMAP unless the same daemon stays alive and unchallenged.

**Crux claim 2 — exploration cannot overlap preparation: CONFIRMED.**

`run_seurat_prep` uses `tag = "seurat_analysis"` (`agent/src/mcp_server/seurat_prep.py:126`)
with `_timeout=1800` (`:136`). `call_seurat_function` (`main.py:282`) and
`call_scplotter_function` (`main.py:455`) use the same tag with `_timeout=600`
(`main.py:304`, `:476`). Same tag ⇒ same `{session}/seurat_analysis.db` (`utils.py:175-176`)
⇒ same daemon process. The daemon's claim loop takes one row at a time
(`daemon.R:182-194`), so a `call_seurat_function` enqueued while prep is running waits until
prep finishes and then times out at its own 600 s deadline (`utils.py:216-222`), returning
"timed out (10 minute limit)" (`main.py:306-313`).

This is a derived consequence of the timeout arithmetic plus the single-claim loop; it is not
covered by any test (the only concurrency test, `tests/test_utils.py:105-132`, asserts that
two concurrent calls *both complete*, which is the desired behaviour for short calls).

What **can** run in parallel with prep:

- `call_plot_function` on tag `viz_sampletable` (`visualize_sampletable.py:233`) — separate DB,
  separate daemon, separate `.GlobalEnv` holding the sample-table `data` frame.
- `discover_dataset`, `edit_sampletable` — pure pandas, no daemon.
- `get_seurat_object_status`, the catalog tools (`list_*`, `validate_*`, `get_*_args`),
  `get_current_time` — no daemon.
- Anything in a different session (different workdir ⇒ different DB).
- The *agent runs* themselves are concurrent; only their R work is serialized.

What cannot: `run_qc_report` (including its three violin plots), `load_seurat`,
`call_seurat_function`, `call_scplotter_function`, and `run_seurat_prep` — and therefore
`seurat_qc_agent` and `seurat_prep_agent` relative to each other as well as to the main agent.

### 2.3 Additional misalignments and gaps

Beyond the two crux claims, the audit found the following (details in Open gaps):

| ID | Finding | Evidence | Status |
|----|---------|----------|--------|
| G3 | A **timed-out call is never cancelled** — the row stays `pending` and the daemon executes it later, after the tool has already reported the timeout to the LLM | `utils.py:216-222` raises without updating the row; `daemon.R:182-194` claims any `pending` row | gap |
| G4 | Re-running discovery **overwrites `samples.tsv` wholesale**, discarding `Group`/clinical columns attached via `edit_sampletable`; the prompt tells the agent to always use `discover_dataset_agent` | `utils.py:38-42` (`df.to_csv`, no read/merge); `main.py:106-120`; `main_sys.md:112,180-182` | gap |
| G5 | `run_qc_report`'s summary table is **hardcoded** to `group_by = "Sample"` while the `group_by` argument only affects the violin plots and the HTML header — so the report can claim "Grouped by: Condition" over a per-Sample table | `seurat_qc.py:307` vs. `:351` and `:216-217`; `main_sys.md:76` promises user-selectable grouping | gap |
| G6 | A **failed qs2 save is downgraded to a note** on an otherwise-successful `load_seurat`, so a session can reach "loaded" with no canonical copy | `seurat_qc.py:172-173` | gap |
| G7 | The catalog has **no read-only/mutating flag**, so exploration vs. modification cannot be enforced or persisted selectively | `agent/src/mcp_server/seurat/functions.json`, `scplotter/functions.json` (grep: 0 hits) | gap |
| G8 | **No stage marker** anywhere: `get_seurat_object_status` reports only file existence, so a QC'd and a prepared object are indistinguishable to a caller | `main.py:205-222` | gap |
| — | `_discover_in_dir`'s docstring says "immediate subdirectories" but implementation recurses unbounded; `seen_paths` is only populated on a match, so a symlink loop would not terminate | `discover_dataset.py:19`, `:36-44` | implementation note |
| — | Heartbeat is written only between calls; PID-based liveness is deliberate and tested | `utils.py:93-112`; `tests/test_utils.py:201-224` | aligned by design |

---

## Open gaps

### G1 — A modification never reaches disk

- **Mechanism.** `call_seurat_function` / `call_scplotter_function` issue exactly one daemon
  call (`main.py:297-305`, `:469-477`). The daemon captures a `Seurat` return into
  `.GlobalEnv$seurat_obj` and returns a status string (`daemon.R:282-290`); it never writes
  `seurat_object.qs2`. The only writers are `load_seurat` (`seurat_qc.py:159`) and
  `run_seurat_prep` (`prep.R:40`).
- **User-visible symptom.** A user adds module scores, runs `RunUMAP`, or subsets cells; the
  plot renders. Later — after an hour of inactivity, after a daemon crash, or after any
  subsequent `load_seurat`/`run_seurat_prep` — the same request fails or plots silently revert
  to the pre-modification object, with no message explaining why.
- **Remedy options (not implemented).**
  1. Have the MCP tool detect that a call changed the object and issue a follow-up
     `smartcyto_save_seurat` call on the same tag (mirrors `load_seurat`'s existing two-call
     pattern; costs one extra round trip per modification, and needs a way to know the object
     changed — e.g. a flag the daemon sets when it captured a `Seurat` return).
  2. Add a `persist=True` parameter to `call_seurat_function` that appends the save call when
     set, leaving the choice to the agent (requires the catalog or the prompt to distinguish
     mutating functions).
  3. Persist on daemon shutdown: have the daemon save `seurat_obj` in `.cleanup()`
     (`daemon.R:92-95`) when it was modified — bounded cost, but only covers the idle-exit
     path, not a crash, and adds a potentially slow write to shutdown.

> **Fixes applied (2026-09-09).** Options 1 and 3 combined, without the extra round trip: the
> daemon itself saves. `seurat_persist.R` gained `smartcyto_register_qs2(qs2_file)` (assigns
> `.smartcyto_qs2_file`; autosave on) and `smartcyto_autosave()`, which saves `seurat_obj` to
> that file inside `tryCatch` and returns an invisible `list(ok, message)` — never raising. The
> daemon's Seurat-capture branch (`daemon.R`) calls it after assigning, and returns
> `list(ok, message, modified = TRUE, persisted = TRUE/FALSE[, persist_error])`; non-Seurat
> results keep their previous shape. Every `seurat_analysis` setup (both main-agent tools,
> plus `load_seurat`, `run_qc_report`, `run_seurat_prep`) now runs
> `smartcyto_register_qs2('<qs2_file>')`, so the file is known to whichever daemon handles the
> call. `call_seurat_function` / `call_scplotter_function` surface this as
> `object_modified: true` + `persisted` + `note` (read-only results get
> `object_modified: false`), and `main_sys.md` states that modifying calls are persisted
> automatically. This is G7's option 3 — the classification is the daemon's Seurat-capture
> signal, so the catalogs were not touched.

### G2 — Exploration is blocked behind prep, not concurrent with it

- **Mechanism.** `run_seurat_prep` (tag `seurat_analysis`, `_timeout=1800`,
  `seurat_prep.py:126,136`), `call_seurat_function` / `call_scplotter_function` (same tag,
  `_timeout=600`, `main.py:304,476`) and `run_qc_report` (`seurat_qc.py:299`) share one daemon
  whose loop claims one call at a time (`daemon.R:182-194`).
- **User-visible symptom.** During prep, "plot the UMAP" or "pull marker expression" hangs for
  the caller's full 600 s budget, then returns a timeout error; the LLM reports a failure that
  looks like a bug in the analysis rather than queueing. Prep itself may legitimately hold the
  daemon for many minutes.
- **Remedy options (not implemented).**
  1. Give exploration its own tag (a second daemon with its own `.GlobalEnv`) — restores true
     parallelism, but the two resident objects diverge, so a fresh reload per call is needed
     and modifications in one are invisible to the other.
  2. Make the timeout proportional to, or aware of, the queue: have `call_rfunction` inspect
     the oldest `pending`/`running` row and either extend the deadline or fail fast with a
     "busy" message the agent can relay.
  3. Have the queue surface position/ETA in the tool result and let the agent tell the user the
     request is queued rather than failed.

> **Fixes applied (2026-09-09) — partially addressed (messaging only); the tag architecture is
> left to the owner.** Option 2's "busy message", not its deadline extension: on timeout,
> `call_rfunction` now looks up the oldest `pending`/`running` call on the tag and appends it,
> e.g. `timed out after 600s — the R session is busy with call #12 (run_seurat_prep, running
> since 20:31:02)`. `main_sys.md` gained two lines telling the agent that analysis calls share
> one R session and are serialized, that a request may be queued behind a background prep/QC
> and can time out, and to report that honestly instead of as an analysis failure. Option 1
> (splitting the tags) was explicitly **not** taken — it is an owner decision.

### G3 — Timed-out calls still execute later

- **Mechanism.** On timeout, `call_rfunction` raises without updating the `calls` row
  (`utils.py:216-222`); the row remains `pending` and the daemon will claim it on the next loop
  iteration (`daemon.R:182-194`). Results are written back to a row nobody reads.
- **User-visible symptom.** A call reported as failed runs anyway — possibly minutes later,
  against a different object state — and can mutate `seurat_obj` after the agent has moved on.
  For a mutating function this silently changes the object the user is reasoning about.
- **Remedy options (not implemented).**
  1. Mark the row `cancelled` before raising, and have the daemon skip rows whose status is no
     longer `pending` when it claims them (small change to the claim `UPDATE ... WHERE id = ?
     AND status = 'pending'` plus a status check).
  2. Leave the row but have the Python side delete it on timeout when it is still `pending`
     (only safe if the daemon has not yet claimed it; the claim is atomic, so a `running` row
     must be left alone).
  3. Accept the execute-anyway behaviour but record it, and surface a `note` in the tool result
     that the call may still complete in the background.

> **Fixes applied (2026-09-09).** Option 1, plus option 3's honesty for the case it cannot
> cover. On timeout, `call_rfunction` runs
> `UPDATE calls SET status='cancelled', finished_at=datetime('now'), error=? WHERE id=? AND
> status='pending'` before raising; the daemon's claim is now status-guarded
> (`UPDATE … WHERE id=? AND status='pending'`, executing only when exactly one row changed), so
> a cancelled row is never executed. The raised message distinguishes the two outcomes: with
> `rowcount == 1` the call "was cancelled while still queued and will not run"; otherwise it
> "had already started, so it is still running and will complete in the background (its result
> is discarded)". Covered by
> `tests/test_utils.py::test_timed_out_call_is_cancelled_and_never_executed` (deterministic —
> a blocker call holds the daemon so the second call is still `pending` at its deadline).

### G4 — Re-discovery discards attached metadata

- **Mechanism.** `discover_dataset` builds a fresh frame and calls `write_samples_table`
  (`discover_dataset.py:99-100`), which writes `df.to_csv(path, sep="\t", index=False)`
  (`utils.py:38-42`) — no read, no merge, no backup. `edit_sampletable` writes `Group` and
  merged clinical columns into the same file (`main.py:102,107,120`). The main prompt instructs
  the agent to always route dataset discovery through the subagent (`main_sys.md:112`,
  `:180-182`), and a user supplying a new path is a normal flow.
- **User-visible symptom.** After a re-scan, group assignments and clinical columns are gone;
  QC and plots that referenced `Group` fall back to "All" (`qc_report.R:21-25`) or fail on a
  missing column, with no indication that the metadata was deleted.
- **Remedy options (not implemented).**
  1. Merge on `Sample` instead of overwriting: read the existing `samples.tsv` when present and
     preserve columns not produced by the scan.
  2. Write to a new file per scan and require an explicit "replace sample table" step.
  3. Keep the overwrite but copy the previous file aside and tell the agent which columns were
     dropped, so it can re-apply them.

> **Fixes applied (2026-09-09).** Option 1. `discover_dataset` now reads the session's
> `samples.tsv` when it exists and merges the scan onto it by `Sample`
> (`df.set_index("Sample").combine_first(existing.set_index("Sample"))`): the scan's own
> columns (`RNAData`, `Format`) come from the new scan, every other column is preserved, new
> samples are appended, and samples present before but absent now are reported rather than
> silently removed. The response keeps its existing keys and adds `preserved_columns`,
> `added_samples` and `dropped_samples` (plus a summary in `message`). Covered by
> `tests/test_discover_dataset.py` (pure pandas, no R).

### G5 — QC report grouping is inconsistent between table and plots

- **Mechanism.** `run_qc_report` accepts `group_by` (`seurat_qc.py:251-254`) and passes it to
  the violin plots (`:351`) and to the HTML header (`:216-217`), but the summary call hardcodes
  `"group_by": "Sample"` (`:307`). `smartcyto_qc_report` groups on whatever it is given
  (`qc_report.R:21-25`).
- **User-visible symptom.** A user asking for QC grouped by condition gets violin plots split
  by condition and a summary table split by sample, under a header that says "Grouped by:
  Condition". Cross-group comparisons drawn from the table are wrong.
- **Remedy options (not implemented).**
  1. Pass the tool's `group_by` through to the summary call (defaulting to `"Sample"` when
     `None`), so table and plots agree.
  2. Keep `Sample` in the table and relabel the header to state the table's actual grouping.
  3. Return both groupings explicitly as separate labelled sections.

> **Fixes applied (2026-09-09).** Option 1. `run_qc_report` resolves
> `group = group_by or "Sample"` once, before any call, and passes that single value to the
> summary call (`seurat_qc.py`'s `args={"object": …, "group_by": group}`), to every violin
> plot and to the HTML header — table, plots and header can no longer disagree. The docstring
> says so explicitly.

### G6 — A failed persist is only a note

- **Mechanism.** `load_seurat` wraps the `smartcyto_save_seurat` call in `try/except` and
  reports failure as a `note` while still returning `status: "success"`
  (`seurat_qc.py:154-173`).
- **User-visible symptom.** The QC summary looks fine and the agent proceeds as if the object
  were persisted; a later `seurat_prep_agent` run or daemon restart then fails with "No
  seurat_object.qs2 found" (`seurat_prep.py:100-108`), which reads as a prep bug rather than a
  save failure reported earlier.
- **Remedy options (not implemented).**
  1. Surface the failure as an error status when the file is absent after the save attempt, so
     the main agent learns immediately.
  2. Leave the status as success but add an explicit "not persisted" field the prompt tells the
     agent to relay.
  3. Retry the save once before downgrading to a note.

> **Fixes applied (2026-09-09).** Options 2 and 3 together, with option 1's message. The qs2
> save is retried once; `load_seurat` always returns `persisted: true/false`; when `false` the
> `note` starts with `WARNING: the Seurat object was NOT persisted …` and names the
> consequence (lost when that R session exits; `seurat_prep_agent` will fail with
> "No seurat_object.qs2 found") plus the remedy (re-run `load_seurat`). `run_seurat_prep`'s
> no-qs2 error now points at a failed load-time persist as the likely cause, and
> `seurat_qc_sys.md` instructs the subagent to relay `persisted: false` as a warning rather
> than as success.

### G7 — No read-only/mutating distinction in the catalogs

- **Mechanism.** `seurat/functions.json` and `scplotter/functions.json` are maps of
  name → description string; grep for `read.?only|mutat|modif` yields 0 hits. Neither the
  daemon (`daemon.R:277-290`) nor the MCP tool inspects *what kind* of function is being
  called, and the main prompt defines the distinction only in prose
  (`main_sys.md:95-99`).
- **User-visible symptom.** None directly today; the consequence is that the exploration /
  modification split from the design cannot be enforced, persisted selectively, or reported,
  which is what would make G1's remedies (option 2) and a "your object was modified" signal
  possible.
- **Remedy options (not implemented).**
  1. Add a `read_only: bool` field per catalog entry and consume it when deciding whether to
     persist after a call.
  2. Derive mutability from a maintained allow-list of mutating Seurat functions.
  3. Leave the catalog alone and classify at call time from the daemon's Seurat-capture signal
     (a function that returns a `Seurat` object is, by construction, the mutating set).

> **Fixes applied (2026-09-09).** Option 3, shared with [G1](#g1-a-modification-never-reaches-disk).
> The catalogs are untouched: a function whose R call returned a `Seurat` object *is* the
> mutating set, and the daemon's existing capture branch reports it as `modified: TRUE` — the
> signal that drives the autosave and the `object_modified` flag on the tool result. No
> catalog field was added, so no read-only enforcement exists beyond this classification.

### G8 — No stage marker

- **Mechanism.** `get_seurat_object_status` checks only `qs2_file.exists()` and reports
  `found`/`not_found` (`main.py:203-222`). Nothing writes a stage into the file, the session
  row, or `agent.state` (`auto_check_async_tasks.py:34` shows the state surface used).
- **User-visible symptom.** After a successful `run_seurat_prep`, a caller cannot tell whether
  clusters exist; conversely an object written by `load_seurat` and one written by prep are
  reported identically. An agent that skipped clustering may still be told "prepared".
- **Remedy options (not implemented).**
  1. Have `get_seurat_object_status` inspect the object (or a small sidecar written at save
     time, e.g. `seurat_object.json`) for `seurat_clusters`/`reductions` and report the stage.
  2. Write a stage string alongside the qs2 save in `smartcyto_save_seurat` and read it in the
     status tool.
  3. Record the stage in agent state at each subagent completion and read it from
     `agent.state` instead of from disk.

> **Fixes applied (2026-09-09).** Options 1 and 2 combined. `smartcyto_save_seurat(qs2_file,
> stage = "modified")` additionally writes a sidecar `sub("\\.qs2$", ".json", qs2_file)` —
> i.e. `seurat_object.json` — containing `stage`, `saved_at` (ISO-8601 UTC), `n_cells`,
> `n_features`, `reductions` (names of `object@reductions`), `has_clusters` (any
> `seurat_clusters` / `RNA_snn_res*` metadata column) and `size_bytes`. The write is wrapped in
> `tryCatch`, so it can never fail the save. Callers pass the stage: `load_seurat` →
> `"loaded"`, `prep.R` → `"prepared"`, autosave → `"modified"`. `get_seurat_object_status`
> reads the sidecar and additionally returns `stage`, `saved_at`, `has_clusters` and
> `reductions`; with no readable sidecar it returns `stage: "unknown"` and keeps today's
> found/not_found behaviour and message verbatim. Verified across all three stages with a real
> `smartcyto_seurat_prep` run (see `Fixes log`, 2026-09-09).

### G9 — `discover_dataset` does not resolve relative paths

- **Mechanism.** `discover_dataset` passes the caller's `path` straight to `_discover_in_dir`,
  which does `Path(path)` — resolving a relative path against the MCP server subprocess's CWD
  (`agent/` under STDIO transport), not against `SC_MCP_WORKING_DIRECTORY`
  (`discover_dataset.py:90`, `:50`, `:91`). Only the no-argument case used `MCP_WORKDIR`.
- **User-visible symptom.** An e2e driver asked the agent to scan `./workdir/prepared-data`; the
  tool answered *"No supported scRNA-seq data found in ./workdir/prepared-data"*, while the same
  scan with the absolute path `/home/pwwang/github/smart-cyto/workdir/prepared-data` found all 12
  CellRanger samples. Relative paths silently scan the wrong directory, and the message echoes
  the caller's own string back, so neither the LLM nor the user gets a hint that the path was
  never resolved.
- **Remedy options (not implemented).**
  1. In `discover_dataset`, `expanduser()` the path and resolve a relative one against
     `MCP_WORKDIR`; leave absolute paths alone. Response's `workdir` and the "no data found"
     message then name the path actually scanned.
  2. Do the same inside `_discover_in_dir`, so every caller (including future ones) gets the
     resolution — but `_discover_in_dir` has no access to the caller's intent and is also used
     with names already produced by a scan.
  3. Reject relative paths outright with an error naming the data directory. Honest, but forces
     the LLM to construct absolute paths it has no reliable way to know.

> **Fixes applied (2026-09-09).** Option 1. `discover_dataset` now runs
> `path = Path(path).expanduser()` and, when the result is not absolute, joins it onto
> `MCP_WORKDIR` before scanning (`discover_dataset.py:90-98`). Absolute paths are untouched, and
> the no-argument default (`path or MCP_WORKDIR`) is unchanged. Because the resolved string is
> what feeds `_discover_in_dir` and both response branches, `workdir` and the
> `No supported scRNA-seq data found in …` / `Found N dataset(s) in …` messages now name the path
> actually scanned. Three tests added to `tests/test_discover_dataset.py` (relative path against
> a patched `MCP_WORKDIR` with a synthetic 10X sample; absolute path untouched; missing relative
> path echoes the resolved path); no other tool's behaviour changed.
>
> **G9b (2026-09-09).** Option 1 alone did not cover the string the e2e agent actually produced.
> The data directory is itself named `workdir` (`SC_MCP_WORKING_DIRECTORY=./workdir`), so a caller
> writing `./workdir/prepared-data` — the natural form, since that is the path it sees on disk —
> resolved to `<MCP_WORKDIR>/workdir/prepared-data` and failed, exactly as before. Resolution now
> tries candidates in order and takes the first that exists: (a) `MCP_WORKDIR / rel`, then
> (b) `REPO_ROOT / rel` (`discover_dataset.py:18`, `Path(__file__).resolve().parents[3]` — the
> directory containing `workdir/`). Both are derived from file locations, never from the process
> CWD, so the resolution stays deterministic. Absolute paths and `~` are unchanged; when no
> candidate exists the failure message names **every** path tried (`… found in <a> or <b>`) instead
> of echoing a single path that was never resolved. Two tests added
> (`test_workdir_prefixed_path_falls_back_to_repo_root`, and
> `test_data_dir_candidate_wins_over_repo_root`, which pins the precedence so the fallback cannot
> shadow the data directory); the existing missing-path test now asserts both candidates are named.

### G10 — No general R escape hatch

- **Mechanism.** Every analysis path funnels through a fixed catalog: `call_seurat_function`
  resolves a name against `seurat/functions.json`, `call_scplotter_function` against
  `scplotter/functions.json` (`main.py:28`, `:35`). The R daemon is a general evaluator —
  `.setup` calls already `eval(parse(text = code), envir = .GlobalEnv)` (`daemon.R:159`) — but no
  tool exposes that to the agent.
- **User-visible symptom.** In the e2e run the agent was asked for a per-group summary of a
  metadata column. No catalog function computes it, and the fallback the agent reaches for is
  `aggregate(<col> ~ <group>, data = seurat_obj@meta.data, FUN = mean)` — one line of R. With no
  tool for it the agent either reports the analysis as impossible or approximates it with a plot
  that does not answer the question.
- **Remedy options (not implemented).**
  1. Add a `run_r_code` tool that evaluates a snippet in the session's R session, guarded by a
     static denylist, a length cap and an env switch, with the audit trail in the daemon log.
  2. Add the missing summaries as catalog functions one at a time. Honest but open-ended: the set
     of "one line of R" questions is unbounded.
  3. Expose the daemon's `.setup` call directly as a tool. Same power with no guard, no cap and no
     audit — strictly worse than option 1.

> **Fixes applied (2026-09-09).** Option 1. `run_r_code(code, session_id)` on the **main** server
> resolves the session like the other Seurat tools, sources `seurat/run_code.R` alongside
> `seurat_persist.R`, registers the qs2 file and calls
> `smartcyto_run_code` via `call_rfunction(..., tag="seurat_analysis", force_setup=True,
> _timeout=600)` — so the snippet runs in the same R session as every other analysis call, with
> `seurat_obj` in `.GlobalEnv` and the daemon's existing Seurat-capture + autosave path intact (a
> snippet returning a `Seurat` object is reported as `object_modified` exactly like a modifying
> catalog call; nothing is special-cased). Results pass through unchanged apart from the usual
> `plot://` → `/resource/` conversion, and every result carries `executed`.
>
> **Guards.** (1) A static denylist checked on **both** sides — in the tool before anything is
> enqueued, and again inside `smartcyto_run_code` via `grepl`, so a caller reaching the daemon
> directly is still refused (`main.py:502`, `seurat/run_code.R:14`),
> covering `system(`, `system2(`, `shell(`, `pipe(`, `download.file(`, `url(`,
> `socketConnection(`, `install.packages(`, `dyn.load(`, `quit(`, `q(`, `setwd(`, `unlink(`,
> `file.remove(`, `file.rename(`, `writeLines(`, `write.csv(`, `write.table(`, `saveRDS(`,
> `Sys.setenv(`, `options(`, `eval(parse(`, `parse(text =`, backticks, `:::`, `Rscript`,
> `source(` with an absolute path, plus three the audit added: `.GlobalEnv` and `.smartcyto_`
> (the persistence internals are not the agent's to rewrite), assignment into subscripts
> (`x[[1]] <- 2` — `<<-` alone did not catch it), and bare relative/absolute path literals (the
> STDIO subprocess runs with CWD `agent/`, so a relative path in a snippet reads the wrong tree).
> This is a **guard, not a sandbox** — `eval(parse())` in `.GlobalEnv` can reach anything the R
> process can, which is why the switch below, not the list, is the real control. (2) A 4000-character
> cap and a non-empty check. (3) `SC_ALLOW_R_CODE` — enabled by default; `false` (any case) makes
> the tool return a `disabled` result without touching the daemon. (4) An audit line per attempt
> (outcome + the snippet truncated to 200 chars) appended to `seurat_analysis.log` by the helper's
> `audit()`. A denied pattern returns `executed: false` with the pattern name in `guard` and never
> reaches R. Nine tests in `tests/test_run_r_code.py`: one per denied category (33 snippets) plus
> the R-side re-check asserted to leave no side effect, the disabled switch, the cap, an accepted
> snippet, the G10 aggregation returning a real table, and a snippet returning the object autosaving.
> Verified live against a synthetic object (see `Fixes log`, 2026-09-09).

### G11 — The `r:` argument form is undocumented where the agent looks

- **Mechanism.** The daemon evaluates a string argument that starts with `r:` as R code in
  `.GlobalEnv` (`daemon.R:214-227`) — `{"dims": "r:1:30"}` reaches `RunUMAP` as the integer vector
  `1:30`. Every other string is passed through verbatim. The mechanism is documented in this
  document and in `CLAUDE.md`, but not in the artifact the agent reads when choosing arguments: the
  footnotes appended to the catalog `.md` files by `get_seurat_function_args` /
  `get_scplotter_function_args` / `get_plot_function_args` (`main.py:163`, `:727`, and
  `visualize_sampletable.py:122`).
- **User-visible symptom.** A caller reading the docs sees `dims` described as a numeric vector and
  writes `{"dims": "1:30"}`. The daemon passes the **string** `"1:30"` to `RunUMAP`, which fails
  inside R with an unhelpful coercion error. The same trap applies to any argument that names an
  in-memory object.
- **Remedy options (not implemented).**
  1. Document the `r:` prefix in the footnotes the three arg-listing tools append.
  2. Convert `"1:30"`-shaped strings to ranges on the Python side. Convenient, but a heuristic that
     guesses wrong on genuine string arguments (a sample named `1:30`, a `group.by` column) — it
     changes the meaning of valid input to paper over a documentation gap.
  3. Add an `r:` field per parameter to the catalogs. Correct long-term, but a catalog-wide change
     for a one-line documentation gap.

> **Fixes applied (2026-09-09).** Option 1 — no conversion was added, deliberately. Each of the
> three arg-listing tools now appends one footnote line to the `.md` it returns: arguments that are
> not plain JSON values — R ranges/expressions such as `1:30`, or references to in-memory objects —
> must be passed as strings with the `r:` prefix, e.g. `{"dims": "r:1:30"}`; a bare `"1:30"` is
> passed verbatim as a string and fails inside R. `get_seurat_function_args` gained a footnote block
> (it previously returned the `.md` verbatim); the scplotter and plotthis footnotes gained the line
> above their existing `devpars` text. No other footnote text changed. No test was added: the change
> is a string literal in three functions, and the assertion would restate it.

---

## Addendum (2026-09-09) — LLM cell-type annotation

> **Appended after the audit above; the audit text is unchanged.** This section describes a
> capability that did not exist when Part 2 was written, so it is an addition to the lifecycle
> rather than a correction to it.

**What it is.** A `seurat_prep_agent` run can now label each cluster with a cell type. Annotation is
a **stage-3-style modification** (a metadata write, like `edit_sampletable` — it changes the object,
not just queries it) performed *inside* the prep subagent's own run, so clustering and annotation
finish as one background task. The MCP tools have no LLM ability, so the labeling is a **tool ↔
agent round trip**: `get_cluster_markers` returns markers plus a prompt, the subagent's own
`create_deep_agent` model answers it, and `set_cell_types` writes the answer back. No tool calls a
model or the network.

**Where it sits in the pipeline.**

| Step | Actor | Effect on the object |
|------|-------|----------------------|
| `get_cluster_markers` | `seurat_prep_agent` → `seurat_prep` MCP tool → `smartcyto_get_cluster_markers` | **Read-only.** Runs `FindAllMarkers`; writes `cluster_markers.csv`, touches no object state. |
| answering the prompt | the subagent's LLM, in its own ReAct loop | none — no tool is involved |
| `set_cell_types` | `seurat_prep_agent` → `seurat_prep` MCP tool → `smartcyto_set_cell_types` | **Modification.** Adds the `celltype` factor column and returns the object, taking the daemon's Seurat-capture branch (G1) → `smartcyto_autosave()`. |

**The new canonical prepared object.** Annotation happens after clustering, so the autosave
overwrites `seurat_object.qs2` with the *annotated* object and the sidecar's stage becomes
`modified`. That file is now the canonical prepared object for the session: every other agent's R
session reloads it through the existing mtime guard, and `group.by = "celltype"` works in
`call_scplotter_function` without any further step. A re-annotation is the same round trip again —
the mapping is rewritten in place, no re-clustering.

**The sidecar records it.** `smartcyto_write_stage_sidecar` gained `has_celltype` (whether a
`celltype` column exists) and `n_celltypes` (its distinct value count). `get_seurat_object_status`
reports both in its `content` and its returned dict, so the main agent can tell an annotated object
from a merely clustered one before it plots by cell type. Both default to `false`/`0` — an older
sidecar, or one written before annotation, is unchanged in meaning.

**Two calls, one write.** The daemon's capture branch *replaces* a Seurat return value with its own
status dict, so the fields `set_cell_types` wants to report could not ride back on the object (an
attribute set in R is discarded with the object). The summary is therefore stashed in `.GlobalEnv`
and read back by `smartcyto_celltype_result` in a second, cheap call — the same follow-up pattern
already used for `smartcyto_missing_features` (G11's neighbour). A failure in that read-back is
recorded as `summary_error` and never turns a successful write into an error.

**Prompt convention.** Borrowed from LLMCelltype (`R/llmcelltype.R`): positive markers only
(`avg_log2FC > 0`), ordered by cluster then descending `avg_log2FC`, top N (default 10) per cluster,
one `"<cluster>:<gene1,gene2,...>"` row per cluster. The prompt string is built in Python
(`build_celltype_prompt()`), not in R, so it is deterministic and unit-testable. Its hallucination
caveat is carried verbatim into the tool docs, the returned `instructions`, and the subagent prompt:
*"It is always recommended to check the results returned by the model in case of AI hallucination,
before going to downstream analysis."*

**Known ceilings.**

- **Clusters without markers get no prompt row.** A cluster whose markers are all filtered out by
  `min.pct`/`logfc.threshold` is absent from the prompt entirely (R skips it rather than emitting an
  empty row). Its cells become `"Unknown"` when the mapping is applied, and the tool reports the
  cluster in `unmapped` — but the agent is never asked about it. Lower the thresholds to include it.
  A single-cluster object has no positive markers at all: the tool then returns an empty prompt and
  an explicit "do not call `set_cell_types`" instruction.
- **The names are a proposal, not an annotation.** They come from a language model reading marker
  genes, with no reference dataset behind them. Both prompts require the main agent to present them
  as such and to offer revision.
- **`celltype` is the column the rest of the system keys on.** `set_cell_types` accepts a `column`
  argument, but the sidecar's `has_celltype`/`n_celltypes` and the prompts all assume `celltype`;
  writing to another column leaves the sidecar describing the default one.
- **The guards are best-effort, as everywhere else here.** The R helper validates cluster ids
  against the object's real levels and rejects empty names; nothing stops a syntactically valid but
  biologically wrong name.

**Prep now produces the embedding (added after the above).** `smartcyto_seurat_prep` ends with
`RunUMAP(dims = 1:npcs)` (`prep.R`), so a prepared — and therefore annotated — object carries the
`umap` reduction alongside `pca`: plotting with `reduction = "umap"` needs no extra embedding step,
which makes the "PCA only" half of C10 and the main agent's manual `RunUMAP` unnecessary.
`run_umap = false` skips it for a caller that wants to compute a non-default embedding itself.

**Silent parameters, guarded (added after the above).** A wrong argument name is the same class of
failure as the `r:` prefix (G11) and the silent gene drop: R's `...` accepts it, the call reports
`success`, and the result quietly ignored the choice — `scplotter::CellDimPlot(group.by = ...)`
grouped by cluster identity under a "cell types" title. `param_guard.py` now checks
`call_seurat_function` / `call_scplotter_function` / `run_seurat_prep` params against the function's
own `.md` argument list before dispatching: a separator-spelling mismatch (`group.by`/`group_by`) or
a `difflib` near-miss is rejected with the documented spelling and R is never called; a name that is
documented in neither is only warned about, since it may be a real `...` passthrough.

---

## Could not verify

- **Runtime behaviour.** No server was started, no R session was executed, and no agent run was
  performed for this audit. All claims about R behaviour are derived from reading `daemon.R`,
  `prep.R`, `qc_report.R`, `seurat_persist.R` and the Python call sites. In particular the
  timeout-during-prep scenario (G2) is derived from the timeout constants and the single-claim
  loop, and is not covered by any test.
- **`biopipen.utils::LoadSeuratAndPerformQC`.** Provided by an external R package that is not
  vendored in this repository; only its in-repo documentation stub
  (`agent/src/mcp_server/seurat/LoadSeuratAndPerformQC.md`) and the call site were read. Its
  actual QC behaviour, defaults, and layer structure are taken from that doc and from the
  comments in `seurat_persist.R:19-24`.
- **scplotter's default `reduction`.** Whether `scplotter::CellDimPlot` defaults to `umap` (and
  therefore fails on a freshly-prepped object, which has PCA only — C10) could not be
  determined without running the package; only `scplotter/functions.json` and the `.md` docs
  are in-repo.
- **Whether daemon crashes occur in practice.** The crash path is read from `utils.py:255-263`;
  no crash logs or error reports were examined.
- **Frontend behaviour of the HITL card under a long-running background subagent** (e.g.
  whether a question can be answered while prep is queued) was not exercised in a browser.
