# Reproducible stratified subset of the session's Seurat object.
#
# Big datasets (the worked example: 76,299 cells x 36,601 genes, ~1.7 GB qs2)
# exceed what a constrained host (WSL, 23 GB) can prepare and plot within the
# tool timeouts. This helper draws a seeded subset so every run of the same
# request picks the same cells.
#
# The full object on disk is never overwritten: the subset is written to
# `seurat_object_subset.qs2` (new object + its own sidecar) and becomes the
# session's in-memory `seurat_obj`, so downstream analysis runs on the subset.
#
# Requires seurat_persist.R to be sourced in the same setup.

smartcyto_subset_seurat <- function(
  qs2_file,
  n_per_sample = 2000,
  stratify_by = "",
  seed = 42
) {
  if (!exists("seurat_obj", envir = .GlobalEnv)) {
    stop("No Seurat object in memory. Load the object first.")
  }
  object <- get("seurat_obj", envir = .GlobalEnv)
  n_total <- ncol(object)
  n_per_sample <- as.integer(n_per_sample)
  seed <- as.integer(seed)
  if (is.na(n_per_sample) || n_per_sample < 1L) {
    stop("`n_per_sample` must be a positive integer.")
  }
  if (is.na(seed) || seed < 0L) {
    stop("`seed` must be a non-negative integer.")
  }

  cells <- colnames(object)
  if (nzchar(stratify_by)) {
    if (!stratify_by %in% colnames(object@meta.data)) {
      stop(paste0(
        "`stratify_by` column '", stratify_by,
        "' is not in the object's metadata."
      ))
    }
    groups <- split(cells, as.character(object@meta.data[[stratify_by]]))
  } else {
    groups <- list(all = cells)
  }

  set.seed(seed)
  take <- unlist(lapply(groups, function(g) {
    sample(g, min(n_per_sample, length(g)))
  }), use.names = FALSE)

  if (length(take) >= n_total) {
    return(list(
      subset = FALSE,
      n_cells_before = n_total,
      n_cells = n_total,
      n_per_sample = n_per_sample,
      seed = seed,
      stratify_by = stratify_by,
      subset_file = "",
      message = paste0(
        "Every group has at most ", n_per_sample, " cells (", n_total,
        " total); nothing was subset."
      )
    ))
  }

  subset_obj <- subset(object, cells = take)
  # Record the stage in the object's `commands` slot — what the sidecar's
  # `commands` list reads back as the stage history.
  subset_obj@commands[["SubsetSeuratObject"]] <- suppressWarnings(
    SeuratObject::LogSeuratCommand(subset_obj)
  )

  subset_file <- sub("(_subset)?\\.qs2$", "_subset.qs2", qs2_file)
  assign("seurat_obj", subset_obj, envir = .GlobalEnv)
  smartcyto_save_seurat(subset_file, stage = "subset")
  smartcyto_register_qs2(subset_file)

  list(
    subset = TRUE,
    n_cells_before = n_total,
    n_cells = ncol(subset_obj),
    n_features = nrow(subset_obj),
    n_per_sample = n_per_sample,
    seed = seed,
    stratify_by = stratify_by,
    subset_file = subset_file,
    # Per-stratum counts let the agent verify the sample mix was preserved.
    by_stratum = if (nzchar(stratify_by)) {
      as.list(table(subset_obj@meta.data[[stratify_by]]))
    } else {
      list()
    },
    commands = smartcyto_commands()
  )
}
