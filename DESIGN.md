# Smart-Cyto Design


## Overview

Smart-Cyto is an agent for single-cell RNA-seq analysis built around one living Seurat object. A conversation drives
it: you ask for a step, the agent checks what the object already carries, prepares whatever is missing, runs the step
in R, and tells you what it would do next. Every stage is its own function and its own tool, grouped into a handful of agents by the loop they belong to, so
any stage can be re-run on its own; every stage records itself on the object (the `commands` slot) and persists a full
snapshot (qs2), so a dead daemon costs a reload rather than the work. Heavy stages run asynchronously — you keep
exploring the object you have while a subagent works on a new one — and the conversation, the artifacts and the
object's own status are the three sources of truth about where the analysis stands.

## Full Workflow

### The workflow at a glance

Every stage below is one R function, one atomic MCP tool and one agent, so any stage can be re-run on its own
(that is what makes "redo this step" cheap). Stage 1 is the only synchronous one: nothing can be planned before the
sample table exists. Stages 4 and 5 are optional, and stage 12 is a loop — enrichment over the DE results.

```mermaid
flowchart LR
  S1["1 Sample table<br/>(sync)"] --> S2["2 Load"]
  S2 --> S3["3 QC"]
  S3 --> S4["4 Contamination<br/>(optional)"]
  S3 --> S5["5 Doublets<br/>(optional)"]
  S3 -.->|"no correction or doublets"| S6["6 Transform + Integrate"]
  S4 --> S5
  S5 --> S6
  S6 --> S7["7 Clustering"]
  S7 --> S8["8 Cell-type annotation"]
  S8 --> S9["9 Cell-type markers"]
  S9 --> S11["11 Differential expression"]
  S9 --> S10["10 Pathway enrichment"]
  S11 --> S10
  S10 --> S13["13 Biological insights"]
  S11 --> S13
  S13 --> S14["14 Report<br/>(HTML artifact)"]
  S12["12 = run 10 over 11"] -.-> S10
  classDef sync fill:#eef4ff,stroke:#88a,stroke-width:1px
  classDef optional fill:#fff7e6,stroke:#caa,stroke-dasharray:4 4
  classDef output fill:#eaffea,stroke:#8a8,stroke-width:1px
  class S1 sync
  class S4,S5,S10,S11 optional
  class S14 output
```

1. Finding/Discovering/Editing sample information (sample table). (Retain the ability to find dataset from public repos, e.g. GEO)
	If find from local/cloud directory, compose the sample table; otherwise from the internet, download to the workdir and compose the sample table
	The sample table should have columns: Sample and RNAData
	Agent Type: Sync (we can barely do anything before we have the sample information)
	Using: LLM itself to return a json, then a tool to create the dataframe and guard the results
	After Done: A file with the sample table should also be saved in case of R daemon being dead.
	Suggesting Next: Load as a Seurat object; Visualize the sample table (using plotthis functions); Add more metadata (e.g. clinical groups, demographics) to the sample table (editing)

2. Loading Seurat object from sample table
	Agent Type: Async (user can still play with the sample table)
	Using: biopipen.utils::LoadSeuratSamples
	After Done: Loaded raw Seurat object in R daemon memory (user can play with it without reloading it). A file (qs2) should also be saved in case R daemon dies.
	Suggesting Next: QC, Visualize/Analyze raw Seurat object (using scplotter functions)

3. QC (gene, cell)
	Agent Type: Async (user can still play with the raw Seurat object)
	Using biopipen.utils::PerformSeuratQC
	After Done: in R daemon memory: QC'ed Seurat object with command (in "commands" slot) 'PerformSeuratQC' (can be used to check current status)
	Suggesting Next: Contamination Correction; Doublet Detection; Data Preparation; Visualize/Analyze QC'ed Seurat object

4. Contamination Correction (if requested)
	Agent Type: Async (user can still play with the QC'ed Seurat object)
    Using: biopipen.utils::RunContamCorrection
	After Done: in R daemon memory: Contamination-corrected Seurat object with command (in "commands" slot) 'RunContamCorrection' (can be used to check current status)
	Suggesting Next: Doublet Detection; Data Preparation; Visualize/Analyze contamination-corrected Seurat object

5. Doublet Detection
	Agent Type: Async (user can still play with the contamination-corrected/QC'ed Seurat object)
    Using: biopipen.utils::RunSeuratDoubletDetection
	After Done: in R daemon memory: Doublet-detected Seurat object with command (in "commands" slot) 'RunSeuratDoubletDetection' (can be used to check current status)
	Suggesting Next: Data Preparation; Visualize/Analyze doublet-detected Seurat object

6. Data Preparation (Normalization, Transformation and Integration)
	Agent Type: Async (user can still play with the doublet-detected Seurat object)
	Using: biopipen.utils::RunSeuratPreparation
	After Done: in R daemon memory: Normalized, transformed and integrated Seurat object with command (in "commands" slot) 'RunSeuratPreparation' (can be used to check current status)
	Suggesting Next: Clustering; Visualize/Analyze normalized, transformed and integrated Seurat object
	Note: the transformation/integration wrappers will be provided in biopipen.utils later; until then this stage is not tooled.

7. Clustering
	Agent Type: Async (user can still play with the normalized, transformed and integrated Seurat object)
	Using: biopipen.utils::RunSeuratClustering
	After Done: in R daemon memory: Clustered Seurat object with command (in "commands" slot) 'RunSeuratClustering' (can be used to check current status)
	Suggesting Next: CellTypeAnnotation; Visualize/Analyze clustered Seurat object

8. CellTypeAnnotation
    1. current route: markers → agent's model → write-back
        If not specified, the current route will be used.
        Agent Type: Async (user can still play with the clustered Seurat object)
        Using: current route (tool detect markers and send to agent for annotation, which will be send back to another tool to integrate into the Seurat object)
        After Done: in R daemon memory: CellType-annotated Seurat object with command (in "commands" slot) 'CellTypeAnnotated' (integration tool should add it back to the Seurat object)
        Suggesting Next: Find Cell Type Markers; Visualize/Analyze cell type-annotated Seurat object

    2. using other tools
        Only if a specific tool is preferred over the current route.
        Agent Type: Async (user can still play with the clustered Seurat object)
        Using: biopipen.utils::RunSeuratCellTypeAnnotation
        After Done: in R daemon memory: CellType-annotated Seurat object with command (in "commands" slot) 'RunSeuratCellTypeAnnotation' (can be used to check current status)
        Suggesting Next: Find Cell Type Markers; Visualize/Analyze cell type-annotated Seurat object


9. Find Cell Type Markers
    Agent Type: Async (user can still play with the cell type-annotated Seurat object)
    Using: biopipen.utils::RunSeuratDEAnalysis
    After Done: no change for the in-mem Seurat object in R daemon memory
    Suggesting Next: Pathway enrichment analysis; Differential expression analysis; Visualize/Analyze cell type markers

10. Pathway Enrichment Analysis
    Agent Type: Async (user can still play with the Seurat object with cell type markers identified)
    Using: biopipen.utils::RunEnrichment
    After Done: no change for the in-mem Seurat object in R daemon memory
    Suggesting Next: Differential expression analysis; Visualize/Analyze pathway enrichment results

11. Differential Expression Analysis
    Agent Type: Async (user can still play with the Seurat object with cell type markers identified)
    Using: biopipen.utils::RunSeuratDEAnalysis
    After Done: no change for the in-mem Seurat object in R daemon memory
    Suggesting Next: Visualize/Analyze differential expression results; Pathway enrichment analysis

12. Pathway Enrichment Analysis for Differential Expression Results (step 11)

13. Potential Biological Insights
    Agent Type: Async (user can still play with the Seurat object)
    Using: Customized tools
    After Done: Save the potential biological insights for integration with Seurat object analysis
    Suggesting Next: Report Generation

14. Report Generation
	Agent Type: Async (user can still play with the Seurat object)
	Using: the session's own artifacts and the `commands` history — assembly only, no new analysis
	After Done: an HTML report saved into the session's artifacts and viewable in the artifact panel, covering the
	whole analysis: the sample table (step 1), then each stage that ran (QC metrics, contamination/doublet summaries,
	transformation/integration, clustering, cell types, markers, enrichment, DE, insights), with the figures each
	stage produced, the agent's narrative, and every number traceable to the artifact it came from.
	Suggesting Next: Re-run a stage the report exposes as weak; Visualize/Analyze any of its figures

Whenever:

- Seurat object is created, modify the metadata
    Agent Type: Async (user can still play with the unmodified Seurat object)
    Using: biopipen.utils::MutateSeuratMeta
    After Done: in R daemon memory: Seurat object with modified metadata with command (in "commands" slot) 'MutateSeuratMeta' (can be used to check current status)
    Suggesting Next: Visualize/Analyze modified Seurat object

- User can provide more information about the dataset and start a literature search on related studies
    Agent Type: Async (user can still play with the Seurat object)
    Using: Customized tools
    After Done: Save the results and findable insights for integration with Seurat object analysis
    Suggesting Next: Integrate literature search results with Seurat object analysis

## Scenarios

- User prompts a single step (including a step that needs to be redone, parameter adjustment, or additional input)
    1. Check the status of the Seurat object
    2. If the Seurat object is not ready for the step, make a plan (TODOs) to prepare it accordingly based on the full analysis workflow.
    3. Execute the step once the Seurat object is ready.
    4. Suggest the next steps based on the current status of the Seurat object and the analysis workflow.

- User prompts multiple steps
    1. Check the status of the Seurat object.
    2. Make a plan (TODOs) to prepare the Seurat object for the prompted steps based on the full analysis workflow.
    3. Add the prompted steps to the plan.
    4. Execute the steps once the Seurat object is ready.
    5. Suggest the next steps based on the current status of the Seurat object and the analysis workflow.

- User prompts an ad-hoc action
    1. Check the status of the Seurat object.
    2. Determine if the action can be executed immediately or if preparation is needed.
    3. Execute the action once the Seurat object is ready.
    4. Suggest the next steps based on the current status of the Seurat object and the analysis workflow.

## Architecture

### Runtime topology

```mermaid
flowchart TB
  subgraph UI["Browser (Next.js)"]
    C["Composer: Agent / Plan / Ask"]
    T["Transcript: tool rail, plan card, questions"]
    A["Artifact panel: figures, tables, report"]
  end

  subgraph AG["Agent layer (LangGraph + deepagents)"]
    M["Main agent<br/>status first, then plan and delegate"]
    A1["sampletable_agent<br/>(sync for discovery)"]
    A2["preprocessing_agent<br/>(async)"]
    A3["clustering_agent<br/>(async)"]
    A4["celltype_annotation<br/>(async)"]
    A5["differential_agent<br/>(async)"]
    A6["mutate_agent<br/>(async, arbitrary R)"]
    A7["insights_agent<br/>(async)"]
  end

  subgraph SV["MCP servers"]
    MS["smart-cyto-main<br/>status, seurat/scplotter calls, run_r_code"]
    MD["smart-cyto-discover_dataset"]
    MV["smart-cyto-visualize_sampletable"]
    MQ["smart-cyto-seurat_qc<br/>load, QC, and the stages to build"]
    MP["smart-cyto-seurat_prep<br/>prep, clustering, markers, set_cell_types"]
  end

  subgraph RS["R sessions"]
    RM["Main session's R session<br/>resident object — what the user explores"]
    RSub["Each subagent's own R session<br/>loads the newest snapshot, writes a new one"]
  end

  subgraph DS["Session directory"]
    Q["seurat_object.qs2<br/>a full snapshot per stage, carrying the<br/>commands slot — the authoritative stage history"]
    J["seurat_object.json<br/>saved_at, counts, newest command"]
    O["figures, tables, qc_report.html, report.html"]
  end

  C --> M
  M --> T
  M --> A
  M -->|"sync"| A1
  M --> A2
  M --> A3
  M --> A4
  M --> A5
  M --> A6
  M --> A7
  M --> MS
  A1 --> MD
  A1 --> MV
  A2 --> MQ
  A2 --> MP
  A3 --> MP
  A4 --> MP
  A5 --> MP
  A6 --> MS
  A7 --> MS
  MS --> RM
  MV --> RM
  MQ --> RSub
  MP --> RSub
  RSub -->|"writes"| Q
  RM -->|"next request: mtime-guarded reload"| Q
  Q --- J
  Q --- O
  A -.->|"reads"| O
  style UI fill:#eef4ff,stroke:#88a,stroke-width:1px
  style AG fill:#f6f0ff,stroke:#a8a,stroke-width:1px
  style SV fill:#fff7e6,stroke:#caa,stroke-width:1px
  style RS fill:#eaffea,stroke:#8a8,stroke-width:1px
  style DS fill:#f5f5f5,stroke:#999,stroke-width:1px
  ```

Every delegation from the main agent is a `start_async_task` except discovery, which is the synchronous `task`. Two
things the diagram makes explicit, because both are design decisions rather than incidental wiring: the main
agent's R session keeps the object the user is exploring, while **each subagent works in its own R session** and the
main session picks up the result by reloading the newest qs2 on the next request; and the `commands` slot, not the
sidecar, is what "current status" means.

Every stage of the workflow is **one or more R functions** (from `biopipen.utils`, or a wrapper we provide) that
perform the stage and write their names into the object's `commands` slot; **one atomic MCP tool** that calls exactly
those functions, so redoing the stage is just another call; and **one agent that owns a group of those tools**. The
tools stay atomic so any stage can be re-run alone; the agents are grouped by *loop*, not by stage, so the design does
not grow a prompt per step. A subagent is a place where the work *iterates* - R work, model labelling, interpretation -
not a synonym for a stage.

| Agent | Dispatch | Owns (one atomic tool per stage) | Stages |
|---|---|---|---|
| `sampletable_agent` | sync for discovery, async otherwise | `discover_dataset`, `read_sampletable`, `edit_sampletable`, sample-table plots | 1 |
| `preprocessing_agent` | async | `load`, `qc`, `contamination`, `doublets`, `transform`, `integrate` | 2-6 |
| `clustering_agent` | async | `run_clustering` (plus its args doc) | 7 |
| `celltype_annotation` | async | `get_cluster_markers`, `set_cell_types` | 8 |
| `differential_agent` | async | `run_de` (marker mode), `run_de` (contrast mode), `run_enrichment` | 9-12 |
| `mutate_agent` | async | `mutate_meta` (structured), `run_r_code` (guarded fallback) | object metadata, "whenever" |
| `insights_agent` | async | literature search, `build_report` | 13, 14, literature |

**Why these seams.** The test is *what has a different loop*, not what has a different stage:

- **2-6 share `preprocessing_agent`** because they are asked for together ("load and QC", "then correct and doublet",
  "then normalize and integrate") and share one server - while each remains its own tool, so a QC redo does not reload
  and a doublet redo does not redo QC.
- **clustering and annotation stay separate** - the one place where fewer agents would fight the reason they exist:
  they alternate (re-cluster then re-annotate), but they are different kinds of loop, R work versus the model labelling
  clusters, and the labelling is the part that needs the tissue context and can stall.
- **9-12 share `differential_agent`** because markers, DE and enrichment are one analysis family, and stage 12 is
  literally a loop inside it (enrichment over the DE result).
- **13, 14 and the literature search share `insights_agent`** because they are the same phase: interpretation feeding a
  document, where the report is assembly over artifacts that already exist.
- **`mutate_agent` is its own** because metadata work is open-ended (see below).
- **discovery and the sample table share `sampletable_agent`** even though discovery is sync: the dispatch type belongs
  to the *call* (`task` versus `start_async_task`), not to the agent.

All twelve `biopipen.utils` functions named in this document are available — verified against the source checkout
(`~/github/biopipen.utils.R`, **0.4.12**) and the installed build (**0.4.11**). Four details that shape the work:

- **`RunEnrichment` is a re-export** from `enrichit` (`NAMESPACE:35`, `man/re-exports.Rd`), not a function in `R/`, so a
  source scan of `R/` alone reports it missing. Stage 10 therefore depends on the `enrichit` package.
- **`AddSeuratCommand(object, name, call.string, params, assay.used, time.stamp)` is the `commands` mechanism**
  (`R/scrna-macros.R:146`): it writes a `SeuratCommand` under `object@commands[[name]]`, so the authoritative stage
  history is `names(object@commands)` and each stage wrapper appends through it. It clones a template command from
  Seurat's example object, so the name and call string are the fields to trust.
- **`MutateSeuratMeta(object, mutaters, log)`** (`R/scrna-macros.R:23`) takes `mutaters` as a named list of **R
  expressions as strings** (`mutate()` + `parse_expr`), with a `:ident` suffix to set the new identity column — so the
  mutate agent's structured tool maps one-to-one onto it, and `run_r_code` stays the escape hatch for multi-step work.
- **Stage 8's native route exists**: `RunSeuratCellTypeAnnotation(object, tool, args, ...)`
  (`R/scrna-celltype-annotation.R:4498`) is a tool runner (`LLMCelltype` and friends) — the upstream version of the
  marker → labels → write-back loop this repo implements by hand. Prefer it where it covers the tool we need.

The signatures line up with the stages: `RunSeuratTransformation`, `RunSeuratIntegration` and `RunSeuratClustering` are
separate (transformation does normalize/scale/PCA; clustering takes `FindNeighborsArgs`, `FindClustersArgs`,
`RunUMAPArgs`), and `RunSeuratDEAnalysis` serves both marker mode (`group_by`) and contrast mode (`ident_1`, `ident_2`).
Also available and worth using rather than rewriting: `VizSeuratCellQC`, `VizSeuratGeneQC`, `VizSeuratContamination`,
`VizSeuratDoublets` for the stage figures, `RunSeuratPreparation` (transform and integrate in one call),
`RunSeuratSubClustering`, and `RenameSeuratIdents`.

**Prerequisite:** the source is **0.4.12** while the installed build is **0.4.11** — reinstall the package before stage
work, so the wrappers are written against the code that will actually run.

**Atomicity is the point.** One stage per tool and per subagent, even inside a server, so a step can be redone without
redoing its neighbours: a QC redo must not reload, a doublet redo must not redo QC, a re-cluster must not redo the prep
(that separation already exists for clustering and annotation, where each subagent's tool list is filtered to its own
two tools). The servers themselves are then free to grow; the split that matters is at the tool and subagent level.

### The metadata agent and arbitrary R

Metadata work is open-ended - add a clinical group column, derive a percentage from two existing ones, rename or recode
a factor - so it gets an agent of its own rather than being buried in preprocessing.

- **Two layers.** A structured `mutate_meta` tool covers the common, validateable cases (set, recode, rename or drop a
  column; derive one column from others); arbitrary R covers the rest. **The agent is the generator**: its own model
  writes the R, and the existing guarded `run_r_code` executes it (static denylist on the Python and R sides, a 4 kB
  cap, the `SC_ALLOW_R_CODE` kill switch, an audit line in the daemon log). No second code-generator tool is needed.
- **Shape guard.** A metadata mutation must not change the cells: the tool asserts `nrow(meta.data)` is unchanged and
  reports which columns appeared or disappeared, so a stray subset or a silent drop fails loudly instead of corrupting
  the session's object.
- **`commands` marker.** The structured path appends `MutateSeuratMeta`; the arbitrary path appends `run_r_code` with a
  one-line scope, so the stage history stays honest about what touched the object.
- **Verify, then persist.** The agent reads back the affected columns (types, levels, counts) and only then lets the
  normal autosave path persist - a bad transform is caught while it is still a message, not a snapshot.

## The R object and the daemon model

- **One resident object.** The Seurat object is the only thing kept in R memory. The sample table is small and is
  **not** kept resident (owner's ruling) — it is reloaded from its file whenever a stage needs it, which may mean a
  small change in the daemon script's session setup.
- **`commands` is authoritative.** Every stage-writing function appends its own name to the object's `commands` slot,
  exactly as the stage lines above say. "Current status" is that slot — not a guess from file timestamps and not a
  sidecar flag. `get_seurat_object_status` reports it. The `seurat_object.json` sidecar keeps only file-level facts
  (`saved_at`, cell and feature counts, the newest `commands` entry as a courtesy for callers that have just the file),
  because `commands` answers what the sidecar was invented to approximate.
- **A snapshot per stage.** Every stage that changes the object autosaves `seurat_object.qs2` (same path, overwritten
  in place), so a dead daemon costs a reload rather than the work.
- **Reloads are mtime-guarded.** Any daemon loading the session reloads the newest qs2 before working, so a stage's
  result is never invisible to the next caller.

## Concurrency

The rule, as decided: **the user's session keeps the object they can play with; a subagent works in its own R session.**

1. the user explores the object resident in the **main** session's R session — the last snapshot that session loaded;
2. an async subagent runs in **its own R session**, loads the newest snapshot, performs its stage and writes a new
   `seurat_object.qs2`;
3. the main session does not chase it: on the **next request**, its in-memory object is replaced by reading that new
   qs2 — which the mtime-guarded reload already does.

What it buys: exploration and stages stop contending for one daemon (today they share a tag, strict FIFO, and an
exploration call queued behind a long prep can die at its own timeout), and a stage crash cannot take the user's
session with it. What it costs: the user's in-memory object can be one stage behind the files, so the transcript says
which snapshot a figure or number came from, and the suggested next steps always describe the newest snapshot because
they are read from `commands` on disk.

## Status-first planning

All three Scenarios begin with "check the status of the Seurat object", so it becomes a rule rather than a habit:

1. **Check status** — `get_seurat_object_status`, and read `commands` (authoritative) to say which stages are done;
2. **Decide readiness** — each stage declares what it needs (table below), so "make a plan (TODOs) to prepare it
   accordingly" is a lookup rather than an improvisation;
3. **Plan, then execute** — in Plan mode that plan is the editable `propose_plan` card and its steps become the
   `write_todos` list; in Agent mode the same steps run without the approval gate;
4. **Suggest next** — from the stage's own `Suggesting Next` line, which is also what the composer's suggestion pills
   offer (see Suggestions below).

| Stage | Requires `commands` to contain |
|---|---|
| 3 QC | `LoadSeuratSamples` |
| 4 contamination | `PerformSeuratQC` |
| 5 doublets | `PerformSeuratQC` (plus `RunContamCorrection` when contamination was requested) |
| 6 transform/integrate | `PerformSeuratQC`, plus doublet/contamination stages if requested |
| 7 clustering | `RunSeuratIntegration`, or `RunSeuratTransformation` when integration is not used |
| 8 annotation | `RunSeuratClustering` |
| 9 markers / 11 DE | `RunSeuratCellTypeAnnotation` (markers can also be asked of clusters alone) |
| 10 enrichment | `RunSeuratDEAnalysis` |
| 13 insights / 14 report | whatever the requested insight depends on; the report takes whatever exists |

## Suggestions

Suggestions are not custom UI: the installed CopilotKit (1.71) ships the hook this app already uses
(`useConfigureSuggestions`), so they are a config. Today the call passes a static array with
`available: "before-first-message"`. Plan: build the array from `commands` (each stage's own `Suggesting Next` list)
and, if this version's `available` accepts a post-first-message mode, offer them throughout the session. **If the hook
cannot re-render per state, fall back to a static table** — one row per `commands` state to its suggested next steps.
That fallback is honest and small: the state space is the workflow's own stages, so the table has ~14 rows and does not
grow with the conversation.

## On intent detection and RAG

Asked while the design grew: does this need better prompt-intent detection, perhaps retrieval? The design takes the
position **no RAG for intent, yes for knowledge.**

- **Intent is already deterministic here.** A request names a stage or an action; what makes the agent correct is not
  classifying the sentence better but knowing the object's state, which `commands` answers exactly. Every Scenario
  above is a state machine over stages, so the leverage is in the state, not in an embedding of the prompt.
- **Retrieval belongs where knowledge is unbounded:** marker-to-cell-type references (the annotation route already
  hands the model a canonical prompt built from the cluster's real markers), method and parameter guidance, and the
  literature-search stage. Those grow without limit and are worth retrieving; the workflow does not.
- If intent ever does misfire in practice, the first fix is **state-derived disambiguation** ("the object has no
  clusters yet — did you mean to cluster first?"), not retrieval over chat history.

## The one known defect on this path

A parent run dispatches a stage with `start_async_task` and then ends by design ("after launching, ALWAYS return
control"), while the task's status is reconciled only before a model call. If the user sends nothing further, a
**finished** subagent's task stays `pending` and the UI shows a pipeline that never finished — reproduced in isolation
this session: the subagent's thread `idle`, its summary written, every artifact on disk, the task still open. Candidate
fixes: a periodic server-side reconciliation pass (recommended — one place, every client benefits), or the UI
cross-checking the subagent's thread before rendering "pending".

## Open questions

1. **Order:** is the work list below the order you want, or does the report come earlier?
2. **Markers (9) and DE (11):** should their results also be written as artifacts (tables), besides living in the
   object? The report consumes them either way.
3. **Server granularity:** one server per stage group, or keep growing the two existing servers now that stages are
   atomic at the tool and subagent level?
4. **Literature search** (the "Whenever" item): which sources, and do the results live in the session as an artifact?
5. **Arbitrary R in `mutate_agent`:** keep it to `meta.data` - with the shape guard enforcing cell identity - or allow
   any object mutation through that tool?

## Work list

0. **Reinstall `biopipen.utils`** from `~/github/biopipen.utils.R` (0.4.12) — the design's signatures are the source's,
   not the installed 0.4.11's — and confirm `enrichit` comes with it.
1. **`commands` as authoritative** — every existing stage writes its name through `AddSeuratCommand`; the status tool
   reports `names(object@commands)`; the tables above become mechanical. (Touches the R functions, the status tool, the
   prompts.)
2. **Split `smart-cyto-seurat_qc`** into one tool per stage: load, QC, contamination, doublets.
3. **Build the agents** — `preprocessing_agent` (load → QC → contamination → doublets → transform/integrate),
   `clustering_agent`, `celltype_annotation`, `differential_agent` (markers → DE → enrichment), `mutate_agent`
   (structured `mutate_meta` over `MutateSeuratMeta` + guarded `run_r_code`), `insights_agent` (insights → report) and
   `sampletable_agent`, each modelled on the existing ones.
4. **Status-first planning** plus the stage dependency table in the main prompt, so the Scenarios run mechanically.
5. **Suggestions** from `commands`.
6. **Report** as an HTML artifact assembled from the session's artifacts and `commands` history.
7. **The async bookkeeping defect** above — small, and it is what makes a finished pipeline look unfinished.
