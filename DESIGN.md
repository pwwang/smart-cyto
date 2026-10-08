# Smart-Cyto Design


## Overview

Smart-Cyto is an agent for single-cell RNA-seq analysis built around one living Seurat object. A conversation drives
it: you ask for a step, the agent checks what the object already carries, prepares whatever is missing, runs the step
in R, and tells you what it would do next. Every stage is its own function, its own tool and its own subagent, so any
stage can be re-run on its own; every stage records itself on the object (the `commands` slot) and persists a full
snapshot (qs2), so a dead daemon costs a reload rather than the work. Heavy stages run asynchronously — you keep
exploring the object you have while a subagent works on a new one — and the conversation, the artifacts and the
object's own status are the three sources of truth about where the analysis stands.

## Full Workflow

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

Every stage of the workflow is three small, independent things: **one or more R functions** (from `biopipen.utils`, or a
wrapper we provide) that performs the stage and writes its own name into the object's `commands` slot; **one atomic
MCP tool** that calls exactly that function, so redoing the stage is just another call; and **one async subagent**
that owns that tool, so the main agent delegates the stage instead of performing it.

| Stage | R function | Server | Subagent |
|---|---|---|---|
| 1 sample table | LLM + `edit_sampletable` guard | `smart-cyto-main` | `discover_dataset_agent` (**sync**) |
| 2 load | `biopipen.utils::LoadSeuratSamples` | `smart-cyto-seurat_loading` | `seurat_loading_agent` (to build) |
| 3 QC | `biopipen.utils::PerformSeuratQC` | `smart-cyto-seurat_qc` | `seurat_qc_agent` (to modify) |
| 4 contamination | `biopipen.utils::RunContamCorrection` | `smart-cyto-seurat_contam` | `seurat_contam_agent` (to build) |
| 5 doublets | `biopipen.utils::RunSeuratDoubletDetection` | `smart-cyto-seurat_doublet` | `seurat_doublet_agent` (to build) |
| 6 preparation | `biopipen.utils::RunSeuratPreparation` | `smart-cyto-seurat_prep` | `seurat_prep_agent` (to build) |
| 7 clustering | `biopipen.utils::RunSeuratClustering` | `smart-cyto-seurat_clustering` | `seurat_clustering_agent` (to build) |
| 8.1 annotation | markers → agent's model → write-back (sanctioned route) | `smart-cyto-seurat_annotation1` | `seurat_annotation1_agent` (to build) |
| 8.2 annotation | `biopipen.utils::RunSeuratCellTypeAnnotation` | `smart-cyto-seurat_annotation2` | `seurat_annotation2_agent` (to build) |
| 9 cell-type markers | `biopipen.utils::RunSeuratDEAnalysis` | `smart-cyto-seurat_prep` | `seurat_marker_agent` (to build) |
| 10 enrichment | `biopipen.utils::RunEnrichment` | `smart-cyto-seurat_prep` | `seurat_enrichment_agent` (to build) |
| 11 differential expression | `biopipen.utils::RunSeuratDEAnalysis` (contrast mode) | `smart-cyto-seurat_prep` | `seurat_de_agent` (to build) |
| 13 insights | customized tools | `smart-cyto-main` | `seurat_insights_agent` (to build) |
| 14 report | assembly only | `smart-cyto-main` | `seurat_report_agent` (to build) |
| whenever | metadata edits | `biopipen.utils::MutateSeuratMeta` | `smart-cyto-main` | `seurat_metadata_agent` (to build) |

All twelve `biopipen.utils` functions named in this document are present in the installed build (verified), so the
workflow needs no upstream changes — only tools, subagents and the markers.

**Atomicity is the point.** One stage per tool and per subagent, even inside a server, so a step can be redone without
redoing its neighbours: a QC redo must not reload, a doublet redo must not redo QC, a re-cluster must not redo the prep
(that separation already exists for clustering and annotation, where each subagent's tool list is filtered to its own
two tools). The servers themselves are then free to grow; the split that matters is at the tool and subagent level.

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

## Work list

1. **`commands` as authoritative** — every existing stage writes its name; the status tool reports it; the tables above
   become mechanical. (Touches the R functions, the status tool, the prompts.)
2. **Split `smart-cyto-seurat_qc`** into one tool per stage: load, QC, contamination, doublets.
3. **Build the missing subagents** — contamination, doublets, transformation/integration (after the wrappers arrive),
   markers, DE, enrichment, metadata, insights, report — each modelled on the existing ones.
4. **Status-first planning** plus the stage dependency table in the main prompt, so the Scenarios run mechanically.
5. **Suggestions** from `commands`.
6. **Report** as an HTML artifact assembled from the session's artifacts and `commands` history.
7. **The async bookkeeping defect** above — small, and it is what makes a finished pipeline look unfinished.
