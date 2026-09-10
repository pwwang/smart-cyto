# Unsupervised clustering preparation for the session's Seurat object.
#
# Runs the standard workflow (NormalizeData -> FindVariableFeatures ->
# ScaleData -> RunPCA -> FindNeighbors -> FindClusters, one pass per
# resolution -> RunUMAP) on the session's Seurat object, keeps the
# clustered object as the session's in-memory `seurat_obj`, and overwrites
# the common `seurat_object.qs2` file so every agent's R session reloads the
# clustered object on its next call (see seurat_persist.R).
#
# The UMAP embedding is part of preparation: plotting tools default to
# `reduction = "umap"`, so an object without one is not ready to explore.
#
# Requires seurat_persist.R to be sourced in the same setup (it is, by
# run_seurat_prep).

smartcyto_seurat_prep <- function(
  object,
  qs2_file,
  resolutions = c(0.5),
  npcs = 30,
  seed = 42,
  run_umap = TRUE
) {
  set.seed(seed)
  object <- Seurat::NormalizeData(object)
  object <- Seurat::FindVariableFeatures(object)
  object <- Seurat::ScaleData(object)
  object <- Seurat::RunPCA(object, npcs = npcs)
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

  # Keep the clustered object as the session's in-memory object and
  # overwrite the common qs2 file (updates .smartcyto_seurat_loaded_at).
  assign("seurat_obj", object, envir = .GlobalEnv)
  smartcyto_save_seurat(qs2_file, stage = "prepared")

  cluster_summary
}
