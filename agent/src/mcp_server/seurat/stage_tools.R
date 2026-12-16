# The stage tools of the seurat_qc server besides load: QC, contamination
# correction and doublet detection.
#
# Each wraps one biopipen.utils stage function, which appends its own name to
# the object's `commands` slot (AddSeuratCommand inside the stage), and returns
# the object so the daemon's Seurat-capture branch autosaves it as a new
# snapshot (see seurat_persist.R). Each is re-runnable on its own: a QC redo
# does not reload, a doublet redo does not redo QC.
#
# Requires seurat_persist.R to be sourced in the same setup (it is, by every
# tool that sources this file).

# Cell and gene QC on the merged object from load. `cell_qc` is an expression
# string over the metadata (dplyr::filter semantics); `gene_qc` is
# `{min_cells, excludes}`. No criteria means every cell and gene passes.
smartcyto_run_qc <- function(object, qs2_file, cell_qc = NULL, gene_qc = NULL) {
  object <- biopipen.utils::PerformSeuratQC(
    object, cell_qc = cell_qc, gene_qc = gene_qc
  )
  assign("seurat_obj", object, envir = .GlobalEnv)
  smartcyto_save_seurat(qs2_file, stage = "modified")

  gene_qc_tab <- object@misc$gene_qc
  list(
    n_cells = ncol(object),
    # PerformSeuratQC marks the cells in `.QC`; dropping them is the next
    # stage's job (the object keeps every cell until then).
    n_cells_failing = as.integer(sum(!object$.QC)),
    n_features = nrow(object),
    n_features_failing = if (is.null(gene_qc_tab)) {
      0L
    } else {
      as.integer(sum(!gene_qc_tab$QC))
    },
    by_sample = as.list(table(object$Sample)),
    commands = smartcyto_commands()
  )
}

# Contaminant RNA correction: "decontx" (celda) or "sccdc" (scCDC).
smartcyto_run_contam <- function(
  object,
  qs2_file,
  method = "decontx",
  decontXArgs = list(),
  scCDCArgs = list(),
  keep_contam_assay = FALSE
) {
  # decontX's default (no batch) fails on a merged multi-sample matrix; use
  # the Sample column as the default batch when it holds several samples.
  if (tolower(method) == "decontx" && is.null(decontXArgs$batch) &&
      "Sample" %in% colnames(object@meta.data) &&
      length(unique(object@meta.data[["Sample"]])) > 1L) {
    decontXArgs$batch <- object@meta.data[["Sample"]]
  }
  object <- biopipen.utils::RunContamCorrection(
    object,
    method = method,
    decontXArgs = decontXArgs,
    scCDCArgs = scCDCArgs,
    keep_contam_assay = keep_contam_assay
  )
  assign("seurat_obj", object, envir = .GlobalEnv)
  smartcyto_save_seurat(qs2_file, stage = "modified")

  list(
    method = object@misc$contamination$tool,
    n_cells = ncol(object),
    n_features = nrow(object),
    # decontX writes each cell's contamination fraction into the metadata;
    # scCDC records its GCGs and ratios in @misc$contamination instead.
    contamination_column = if ("decontX_contamination" %in%
                                 colnames(object@meta.data)) {
      "decontX_contamination"
    } else {
      ""
    },
    commands = smartcyto_commands()
  )
}

# Doublet detection; doublets are dropped when `filter` (the default).
smartcyto_run_doublets <- function(
  object,
  qs2_file,
  tool = "DoubletFinder",
  DoubletFinderArgs = list(),
  scDblFinderArgs = list(),
  filter = TRUE
) {
  if (identical(tool, "DoubletFinder") &&
      !("pca" %in% names(object@reductions))) {
    stop(
      "DoubletFinder requires a PCA reduction, which this object does not ",
      "have yet. Run the PCA step first, or call with tool = 'scDblFinder'."
    )
  }
  # scDblFinder accepts a metadata column name only on a SingleCellExperiment;
  # RunSeuratScDblFinder passes it a counts matrix, so resolve column names to
  # their label vectors here.
  for (key in c("samples", "clusters")) {
    value <- scDblFinderArgs[[key]]
    if (is.character(value) && length(value) == 1L &&
        value %in% colnames(object@meta.data)) {
      scDblFinderArgs[[key]] <- object@meta.data[[value]]
    }
  }
  n_before <- ncol(object)
  object <- biopipen.utils::RunSeuratDoubletDetection(
    object,
    tool = tool,
    DoubletFinderArgs = DoubletFinderArgs,
    scDblFinderArgs = scDblFinderArgs,
    filter = filter
  )
  assign("seurat_obj", object, envir = .GlobalEnv)
  smartcyto_save_seurat(qs2_file, stage = "modified")

  doublet_col <- if ("DoubletFinder_DropletType" %in% colnames(object@meta.data)) {
    "DoubletFinder_DropletType"
  } else {
    "scDblFinder_DropletType"
  }
  n_removed <- n_before - ncol(object)
  list(
    tool = object@misc$doublets$tool,
    n_cells_before = n_before,
    n_cells = ncol(object),
    # After filtering the doublet rows are already gone, so the metadata
    # count is 0; the cells removed are the doublets that were detected.
    n_doublets = if (isTRUE(filter)) {
      as.integer(n_removed)
    } else {
      as.integer(sum(object@meta.data[[doublet_col]] == "doublet"))
    },
    n_removed = n_removed,
    filtered = isTRUE(object@misc$doublets$filtered),
    commands = smartcyto_commands()
  )
}
