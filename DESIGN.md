# Smart-Cyto Design


## Overview

## Full Workflow

1. Finding/Discovering/Editing sample information (sample table). (Retain the ability to find dataset from public repos, e.g. GEO)
	If find from local/cloud directory, compose the sample table; otherwise from the internet, download to the workdir and compose the sample table
	The sample table should have columns: Sample and RNAData
	Agent Type: Sync (we can barely do anything before we have the sample information)
	Using: LLM itself to return a json, then a tool to create the dataframe and guard the results
	After Done: sample table stayed in R daemon memory to avoid re-loading. A file with the sample table should also be saved in case of R daemon being dead.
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
	Suggesting Next: Contamination Correction; Doublet Detection; Data Normalization, Transformation and Integration; Visualize/Analyze QC'ed Seurat object

4. Contamination Correction (if requested)
	Agent Type: Async (user can still play with the QC'ed Seurat object)
    Using: biopipen.utils::RunContamCorrection
	After Done: in R daemon memory: Contamination-corrected Seurat object with command (in "commands" slot) 'RunContamCorrection' (can be used to check current status)
	Suggesting Next: Doublet Detection; Data Normalization, Transformation and Integration; Visualize/Analyze contamination-corrected Seurat object

5. Doublet Detection
	Agent Type: Async (user can still play with the contamination-corrected/QC'ed Seurat object)
    Using: biopipen.utils::RunSeuratDoubletDetection
	After Done: in R daemon memory: Doublet-detected Seurat object with command (in "commands" slot) 'RunSeuratDoubletDetection' (can be used to check current status)
	Suggesting Next: Data Normalization, Transformation and Integration; Visualize/Analyze doublet-detected Seurat object

6. Data Normalization, Transformation and Integration
	Agent Type: Async (user can still play with the doublet-detected Seurat object)
	Using: biopipen.utils::RunSeuratTransformation and biopipen.utils::RunSeuratIntegration
	After Done: in R daemon memory: Normalized, transformed and integrated Seurat object with command (in "commands" slot) 'RunSeuratIntegration' (can be used to check current status)
	Suggesting Next: Clustering; Visualize/Analyze normalized, transformed and integrated Seurat object

7. Clustering
	Agent Type: Async (user can still play with the normalized, transformed and integrated Seurat object)
	Using: biopipen.utils::RunSeuratClustering
	After Done: in R daemon memory: Clustered Seurat object with command (in "commands" slot) 'RunSeuratClustering' (can be used to check current status)
	Suggesting Next: CellTypeAnnotation; Visualize/Analyze clustered Seurat object

8. CellTypeAnnotation
	Agent Type: Async (user can still play with the clustered Seurat object)
	Using: biopipen.utils::RunSeuratCellTypeAnnotation or current route (tool detect markers and send to agent for annotation, which will be send back to another tool to integrate into the Seurat object)
	After Done: in R daemon memory: CellType-annotated Seurat object with command (in "commands" slot) 'RunSeuratCellTypeAnnotation' (can be used to check current status)
	Suggesting Next: Find Cell Type Markers; Visualize/Analyze cell type-annotated Seurat object

9. Find Cell Type Markers
    Agent Type: Async (user can still play with the cell type-annotated Seurat object)
    Using: biopipen.utils::RunSeuratDEAnalysis
    After Done: in R daemon memory: Seurat object with cell type markers identified with command (in "commands" slot) 'RunSeuratDEAnalysis' (can be used to check current status)
    Suggesting Next: Pathway enrichment analysis; Differential expression analysis; Visualize/Analyze cell type markers

10. Pathway Enrichment Analysis
    Agent Type: Async (user can still play with the Seurat object with cell type markers identified)
    Using: biopipen.utils::RunEnrichment
    After Done: in R daemon memory: Seurat object with pathway enrichment analysis results with command (in "commands" slot) 'RunEnrichment' (can be used to check current status)
    Suggesting Next: Differential expression analysis; Visualize/Analyze pathway enrichment results

11. Differential Expression Analysis
    Agent Type: Async (user can still play with the Seurat object with cell type markers identified)
    Using: biopipen.utils::RunSeuratDEAnalysis
    After Done: in R daemon memory: Seurat object with differential expression analysis results with command (in "commands" slot) 'RunSeuratDEAnalysis' (can be used to check current status)
    Suggesting Next: Visualize/Analyze differential expression results; Pathway enrichment analysis

12. Run 10 for 11.

13. Potential Biological Insights
    Agent Type: Async (user can still play with the Seurat object)
    Using: Customized tools
    After Done: Save the potential biological insights for integration with Seurat object analysis
    Suggesting Next: Report Generation

14. Report Generation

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
