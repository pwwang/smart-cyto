# LLM cell-type annotation helpers for the session's Seurat object.
#
# The MCP tools have no LLM ability, so annotation is a tool <-> agent round
# trip: `smartcyto_get_cluster_markers` extracts each cluster's positive
# markers and the Python tool turns them into a prompt, the calling agent's
# own LLM answers it, and `smartcyto_set_cell_types` writes the answer back
# into the object as a metadata column. The second function returns the
# object, which makes the daemon's Seurat-capture branch autosave it to the
# session's qs2 file (see seurat_persist.R).
#
# The capture branch replaces the return value with its own status dict, so
# the summary of the write cannot ride on the object — it is stashed in
# .GlobalEnv and read back by `smartcyto_celltype_result` (the same
# follow-up-call pattern as `smartcyto_missing_features`).
#
# Requires seurat_persist.R to be sourced in the same setup (it is, by both
# celltype tools).

# Cluster markers -> prompt-ready per-cluster gene sets.
#
# Mirrors LLMCelltype's convention: positive markers only, ordered by cluster
# then descending avg_log2FC, top N genes per cluster. The returned `genes`
# per cluster are what the prompt is built from; `markers` is the compact
# table behind them, for the agent to consult if a call is ambiguous.
#
# Returns a list with `clusters` (possibly empty — see `message`), the total
# marker count and the path of the full table written to disk.
smartcyto_get_cluster_markers <- function(
  object,
  group_by = "seurat_clusters",
  top_n = 10,
  min_pct = 0.25,
  logfc_threshold = 0.25,
  out_csv = NULL
) {
  if (!group_by %in% colnames(object@meta.data)) {
    stop(
      "Column '", group_by, "' not found in the object metadata. ",
      "Available columns: ",
      paste(colnames(object@meta.data), collapse = ", ")
    )
  }

  markers <- Seurat::FindAllMarkers(
    object,
    group.by = group_by,
    only.pos = TRUE,
    min.pct = min_pct,
    logfc.threshold = logfc_threshold,
    verbose = FALSE
  )

  # Persist the full table before filtering — the top-N cut below is what the
  # prompt sees, but the complete table is the audit trail behind the names.
  if (!is.null(out_csv) && nzchar(out_csv)) {
    utils::write.csv(markers, out_csv, row.names = FALSE)
  }

  groups <- as.character(object@meta.data[[group_by]])
  # Cluster order is the metadata's sorted order (0,1,2… for seurat_clusters),
  # not FindAllMarkers' ordering — the prompt rows and the agent's answer
  # lines must line up with it.
  levels <- sort(unique(groups))

  clusters <- list()
  if (nrow(markers) > 0L) {
    markers <- markers[markers$avg_log2FC > 0, , drop = FALSE]
    markers <- markers[order(markers$cluster, -markers$avg_log2FC), , drop = FALSE]

    for (cl in levels) {
      sub <- markers[as.character(markers$cluster) == cl, , drop = FALSE]
      if (nrow(sub) == 0L) next
      sub <- sub[seq_len(min(top_n, nrow(sub))), , drop = FALSE]
      clusters[[length(clusters) + 1L]] <- list(
        cluster = cl,
        n_cells = as.integer(sum(groups == cl)),
        # as.list, not the bare vector: jsonlite's auto_unbox turns a
        # length-1 character vector into a JSON string, and the tool would
        # then see a single gene as its own character vector's characters.
        genes = as.list(as.character(sub$gene)),
        markers = lapply(seq_len(nrow(sub)), function(i) {
          list(
            gene = as.character(sub$gene[[i]]),
            avg_log2FC = unname(sub$avg_log2FC[[i]]),
            pct.1 = unname(sub$pct.1[[i]]),
            pct.2 = unname(sub$pct.2[[i]]),
            p_val_adj = unname(sub$p_val_adj[[i]])
          )
        })
      )
    }
  }

  result <- list(
    clusters = clusters,
    n_markers_total = nrow(markers),
    out_csv = if (is.null(out_csv)) "" else out_csv
  )
  if (length(clusters) == 0L) {
    result$message <- paste0(
      "No positive markers found for group-by '", group_by, "' — is the ",
      "object clustered? Try lower min_pct/logfc_threshold."
    )
  }

  result
}

# Write a cluster -> cell-type mapping into the object as a factor column.
#
# The mapping arrives as two parallel vectors rather than a named one: the
# tool builds them from the agent's JSON, and building the named vector here
# keeps arbitrary cell-type text (quotes, backticks) out of R code parsing.
# Returns the object itself so the daemon's Seurat-capture branch fires and
# autosaves it; the summary goes to .GlobalEnv (see smartcyto_celltype_result).
smartcyto_set_cell_types <- function(
  object,
  clusters,
  celltypes,
  group_by = "seurat_clusters",
  column = "celltype"
) {
  if (!group_by %in% colnames(object@meta.data)) {
    stop(
      "Column '", group_by, "' not found in the object metadata. ",
      "Available columns: ",
      paste(colnames(object@meta.data), collapse = ", ")
    )
  }

  clusters <- as.character(unlist(clusters))
  celltypes <- trimws(as.character(unlist(celltypes)))
  if (length(clusters) != length(celltypes)) {
    stop(
      "The mapping is malformed: ", length(clusters), " cluster(s) but ",
      length(celltypes), " cell type(s)."
    )
  }
  if (length(clusters) == 0L) {
    stop("No cell-type assignments given (the mapping is empty).")
  }

  current <- as.character(object@meta.data[[group_by]])
  levels <- sort(unique(current))

  bad <- setdiff(clusters, levels)
  if (length(bad) > 0L) {
    stop(
      "Unknown cluster(s) in the mapping: ", paste(bad, collapse = ", "),
      ". Valid clusters of '", group_by, "': ", paste(levels, collapse = ", ")
    )
  }

  empty <- clusters[!nzchar(celltypes)]
  if (length(empty) > 0L) {
    stop(
      "Empty cell type for cluster(s): ", paste(empty, collapse = ", "),
      ". Use 'Unknown' when you are not sure."
    )
  }

  # A cluster named twice is a malformed mapping — keep the first assignment
  # (the agent's own order) and report the drop.
  dupes <- unique(clusters[duplicated(clusters)])
  keep <- !duplicated(clusters)
  names(celltypes) <- clusters[keep]
  celltypes <- celltypes[keep]

  # Unmapped clusters (no assignment at all) become "Unknown".
  mapped <- unname(celltypes[current])
  mapped[is.na(mapped)] <- "Unknown"
  # Levels are the cell types actually present — never the cluster ids, which
  # would otherwise show up as empty categories in a group.by="celltype" plot.
  object[[column]] <- factor(mapped, levels = sort(unique(mapped)))

  # Record the stage under biopipen's own command name — the one its native
  # RunSeuratCellTypeAnnotation writes — so later biopipen passes recognise
  # the annotation. How it was made goes in `params`.
  object <- biopipen.utils::AddSeuratCommand(
    object,
    "RunSeuratCellTypeAnnotation",
    params = list(impl = "smartcyto_set_cell_types")
  )

  assign(
    ".smartcyto_celltype_summary",
    list(
      column = column,
      group_by = group_by,
      n_cells = ncol(object),
      by_celltype = as.list(table(mapped)),
      # Every cluster list is as.list() for the auto_unbox reason above.
      unmapped = as.list(sort(unique(current[is.na(unname(celltypes[current]))]))),
      levels_not_in_mapping = as.list(setdiff(levels, names(celltypes))),
      duplicated_clusters = as.list(dupes)
    ),
    envir = .GlobalEnv
  )

  object
}

# Read back the summary written by the last smartcyto_set_cell_types call.
# A separate call because the daemon replaces a Seurat return value with its
# own status dict, so the summary can reach the tool no other way.
smartcyto_celltype_result <- function() {
  get0(
    ".smartcyto_celltype_summary",
    envir = .GlobalEnv,
    ifnotfound = list()
  )
}
