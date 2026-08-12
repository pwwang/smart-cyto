# Refresh the Seurat function parameter lists from the installed R package.
#
# Only scRNA-seq analysis functions are included. Plotting/visualization is
# handled by plotthis — all Seurat plotting functions are excluded.
#
# Usage:
#     Rscript scripts/refresh_seurat_catalog.R

library(Seurat)

get_script_path <- function() {
  args <- commandArgs(trailingOnly = FALSE)

  file_arg <- grep("^--file=", args, value = TRUE)
  if (length(file_arg)) {
    return(normalizePath(sub("^--file=", "", file_arg)))
  }

  # RStudio fallback
  if (requireNamespace("rstudioapi", quietly = TRUE) &&
      rstudioapi::isAvailable()) {
    return(rstudioapi::getActiveDocumentContext()$path)
  }

  NULL
}

script_path <- get_script_path()
if (is.null(script_path)) {
    stop("Failed to determine the path of the script. Please run with `Rscript scripts/refresh_seurat_catalog.R`")
}

AGENT_DIR <- file.path(dirname(dirname(script_path)), "agent")
SEURAT_DIR <- file.path(AGENT_DIR, "src", "mcp_server", "seurat")

# Only scRNA-seq analysis functions — no plotting (plotthis handles visualization).
include <- c(
    # ---- Preprocessing ----
    "NormalizeData",
    "SCTransform",
    "FindVariableFeatures",
    "ScaleData",
    "CellCycleScoring",
    "AddModuleScore",
    "PercentageFeatureSet",

    # ---- Dimensionality reduction ----
    "RunPCA",
    "RunTSNE",
    "RunUMAP",
    "RunICA",
    "RunDiffusionMap",
    "RunCCA",
    "RunRPCA",
    "RunHarmony",
    "RunGLMPCA",
    "RunLDA",
    "RunLSI",

    # ---- Clustering / neighbors ----
    "FindNeighbors",
    "FindClusters",
    "FindSubCluster",
    "BuildClusterTree",

    # ---- Differential expression / expression summaries ----
    "FindMarkers",
    "FindAllMarkers",
    "FindConservedMarkers",
    "FoldChange",
    "AverageExpression",
    "PseudobulkExpression",

    # ---- Integration / data transfer ----
    "FindIntegrationAnchors",
    "IntegrateData",
    "IntegrateEmbeddings",
    "IntegrateLayers",
    "SelectIntegrationFeatures",
    "FindTransferAnchors",
    "TransferData",
    "MapQuery",
    "MappingScore",

    # ---- Data manipulation ----
    "subset",
    "merge",
    "RenameCells",
    "RenameIdents",
    "AddMetaData",
    "FetchData",
    "JoinLayers",
    "WhichCells",
    "ReorderIdent",
    "SketchData",
    "SwitchLayers",

    # ---- Spatial (non-plotting) ----
    "FindSpatiallyVariableFeatures",

    # ---- HTO / multiplexing ----
    "HTODemux",
    "MULTIseqDemux",

    # ---- Annotation ----
    "LabelClusters",
    "AnnotateCellTypes",
    "LabelTransfer",
    "MapTransfer",

    # ---- Differential abundance / composition ----
    "FindDifferentialExpansion",
    "FindDifferentialProliferation",

    # ---- Other analysis utilities ----
    "CollapseEmbeddingOutliers",
    "CalcStats",
    "TopFeatures",
    "TopMarkers",
    "TopCorrelatedFeatures",
    "SummarizeVarFeatures",
    "SearchDoublets"
)

# Keep only functions that exist in the installed Seurat package
include <- intersect(include, ls("package:Seurat"))
if (length(include) == 0) {
    stop("No matching Seurat functions found. Is Seurat installed?")
}

extract_section <- function(rd, tag) {
    tags <- vapply(rd, function(x) {
        attr(x, "Rd_tag", exact = TRUE)
    }, character(1))

    idx <- which(tags == tag)
    if (length(idx) == 0) return(NULL)

    paste(unlist(rd[idx]), collapse = "")
}

dir.create(SEURAT_DIR, showWarnings = FALSE, recursive = TRUE)

func_descr <- list()
for (f in sort(include)) {
    cat(paste0("Processing ", f, " ...\n"))
    rd <- tryCatch(
        utils:::.getHelpFile(help(f)),
        error = function(e) NULL
    )
    if (is.null(rd)) {
        cat(paste0("  Skipping ", f, " (no help found)\n"))
        next
    }

    desc <- extract_section(rd, "\\description")
    if (is.null(desc) || nchar(trimws(desc)) == 0) {
        cat(paste0("  Skipping ", f, " (no description)\n"))
        next
    }
    func_descr[[f]] <- trimws(desc)

    func_file <- file.path(SEURAT_DIR, paste0(f, ".md"))
    fcon <- file(func_file, "w")
    rdtxt <- capture.output(tools::Rd2txt(rd))
    rdtxt <- gsub("_\b", "", rdtxt, fixed = TRUE)
    writeLines(rdtxt, fcon)
    close(fcon)
}

# Remove stale docs for functions no longer in the catalog. Keep
# LoadSeuratAndPerformQC.md — an intentional workflow doc, not a catalog entry.
stale <- setdiff(
    list.files(SEURAT_DIR, pattern = "\\.md$"),
    c(paste0(names(func_descr), ".md"), "LoadSeuratAndPerformQC.md")
)
if (length(stale)) {
    unlink(file.path(SEURAT_DIR, stale))
    cat(sprintf("Removed %d stale doc(s): %s\n", length(stale), paste(stale, collapse = ", ")))
}

con <- file(file.path(SEURAT_DIR, "functions.json"), "w")
writeLines(jsonlite::toJSON(func_descr, auto_unbox = TRUE, pretty = TRUE), con)
close(con)
cat(sprintf("\nDiscovered %d Seurat analysis functions\n", length(func_descr)))
