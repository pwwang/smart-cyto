# Seurat object preparation and clustering for the session's Seurat object.
#
# Two stages, called by two different subagents:
#   smartcyto_seurat_prep()    NormalizeData -> FindVariableFeatures ->
#                              ScaleData -> RunPCA (one-shot)
#   smartcyto_seurat_cluster() FindNeighbors -> FindClusters (one pass per
#                              resolution) -> RunUMAP (re-runnable)
#
# They are split because clustering is iterative: a resolution sweep re-runs
# FindClusters/RunUMAP on the already-PCAd object rather than redoing
# normalize/scale/PCA.
#
# Both keep the object as the session's in-memory `seurat_obj` and overwrite
# the common `seurat_object.qs2` file so every agent's R session reloads it on
# its next call (see seurat_persist.R). The UMAP embedding belongs to the
# clustering stage: plotting tools default to `reduction = "umap"`, so an
# object without one is not ready to explore.
#
# Requires seurat_persist.R to be sourced in the same setup (it is, by
# run_seurat_prep and run_seurat_clustering).

smartcyto_seurat_prep <- function(
  object,
  qs2_file,
  npcs = 30,
  seed = 42
) {
  # QC marks failures in `.QC` (PerformSeuratQC); the combined
  # LoadSeuratAndPerformQC used to filter them here. Prep is the first stage
  # that must not see them: filter, then drop the marker so a re-run is a no-op.
  if (".QC" %in% colnames(object@meta.data)) {
    object <- subset(object, subset = .QC)
    object@meta.data$.QC <- NULL
  }

  set.seed(seed)
  object <- Seurat::NormalizeData(object)
  object <- Seurat::FindVariableFeatures(object)
  object <- Seurat::ScaleData(object)
  object <- Seurat::RunPCA(object, npcs = npcs)

  # Keep the prepped object as the session's in-memory object and overwrite
  # the common qs2 file (updates .smartcyto_seurat_loaded_at).
  assign("seurat_obj", object, envir = .GlobalEnv)
  smartcyto_save_seurat(qs2_file, stage = "prepared")

  # No cluster summary here — that is smartcyto_seurat_cluster()'s return.
  list(
    npcs = as.integer(npcs),
    reductions = as.list(names(object@reductions))
  )
}

smartcyto_seurat_cluster <- function(
  object,
  qs2_file,
  resolutions = c(0.5),
  npcs = 30,
  seed = 42,
  run_umap = TRUE
) {
  if (length(resolutions) == 0L) {
    stop("`resolutions` must name at least one resolution")
  }

  set.seed(seed)
  object <- Seurat::FindNeighbors(object, dims = seq_len(npcs))

  cluster_summary <- list()
  for (res in resolutions) {
    object <- Seurat::FindClusters(object, resolution = res)
    tab <- table(object$seurat_clusters)
    cluster_summary[[as.character(res)]] <- list(
      n_clusters = as.integer(length(tab)),
      cells_per_cluster = as.integer(unname(tab))
    )
  }

  # Same dims as FindNeighbors, Seurat's defaults for n.neighbors/min.dist —
  # a caller wanting other parameters re-runs RunUMAP over the object.
  if (isTRUE(run_umap)) {
    object <- Seurat::RunUMAP(object, dims = seq_len(npcs), verbose = FALSE)
  }

  # Record which resolutions actually ran on the object itself, so it
  # survives the qs2 round trip. run_seurat_clustering reads it back from the
  # sidecar to refuse an identical re-run before spending any compute.
  object@misc$smartcyto$resolutions <- as.numeric(resolutions)
  object@misc$smartcyto$clustered_at <- format(
    Sys.time(), "%Y-%m-%dT%H:%M:%SZ", tz = "UTC"
  )

  # The stage dependency table reads this name, so clustering has to record it.
  object <- biopipen.utils::AddSeuratCommand(object, "RunSeuratClustering")

  # The clustered object is the prepared object — the sidecar's `has_clusters`
  # says whether the clustering has run.
  assign("seurat_obj", object, envir = .GlobalEnv)
  smartcyto_save_seurat(qs2_file, stage = "prepared")

  cluster_summary
}
