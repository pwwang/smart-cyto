# Read-only composition and marker-panel summary helpers for Seurat objects.
#
#   smartcyto_summarise_composition()  Exact overall, by-group, and by-sample
#                                      cell-type counts/percentages from
#                                      meta.data, with optional exact string
#                                      filter and optional atomic CSV output.
#   smartcyto_check_marker_panel()     Sparse per-group detection percent and
#                                      mean expression for up to 200 markers,
#                                      joining split Assay5 layers on a local
#                                      copy only.
#
# Neither function mutates `.GlobalEnv$seurat_obj` or `seurat_object.qs2`.

.smartcyto_summary_empty_map <- function() {
  stats::setNames(list(), character(0))
}

.smartcyto_summary_norm_label <- function(x) {
  out <- as.character(x)
  out[is.na(out) | !nzchar(out)] <- "NA"
  out
}

.smartcyto_summary_check_nonempty_str <- function(value, name) {
  if (!is.character(value) || length(value) != 1L || is.na(value) || !nzchar(trimws(value))) {
    stop(sprintf("`%s` must be a non-empty string.", name))
  }
  trimws(value)
}

.smartcyto_summary_write_table_atomic <- function(df, out_csv) {
  target_dir <- dirname(out_csv)
  dir.create(target_dir, recursive = TRUE, showWarnings = FALSE)
  tmp_csv <- tempfile(
    pattern = paste0(".", basename(out_csv), "."),
    tmpdir = target_dir,
    fileext = ".tmp"
  )
  on.exit({
    if (file.exists(tmp_csv)) {
      unlink(tmp_csv)
    }
  }, add = TRUE)
  utils::write.table(
    df, tmp_csv, sep = ",", row.names = FALSE, col.names = TRUE, quote = TRUE
  )
  ok <- file.rename(tmp_csv, out_csv)
  if (!isTRUE(ok)) {
    stop(sprintf("Failed to atomically move temporary file '%s' to '%s'.", tmp_csv, out_csv))
  }
  invisible(out_csv)
}

.smartcyto_summary_clean_num <- function(x, digits = 4L) {
  val <- as.numeric(x)
  if (length(val) != 1L || is.na(val) || is.nan(val) || is.infinite(val)) {
    return(NA_real_)
  }
  round(val, digits)
}

.smartcyto_summary_pct <- function(n, total) {
  if (total <= 0L) return(0.0)
  round(100.0 * as.numeric(n) / as.numeric(total), 2)
}

smartcyto_summarise_composition <- function(
  object,
  celltype_col = "celltype",
  group_col = "",
  sample_col = "",
  filter_col = "",
  filter_values_json = "",
  write_csv = FALSE,
  out_dir = "",
  out_rel_dir = "composition-output"
) {
  celltype_col <- .smartcyto_summary_check_nonempty_str(celltype_col, "celltype_col")
  group_col <- if (is.null(group_col)) "" else trimws(as.character(group_col)[[1L]])
  sample_col <- if (is.null(sample_col)) "" else trimws(as.character(sample_col)[[1L]])
  filter_col <- if (is.null(filter_col)) "" else trimws(as.character(filter_col)[[1L]])
  filter_values_json <- if (is.null(filter_values_json)) "" else trimws(as.character(filter_values_json)[[1L]])

  meta <- object@meta.data
  avail_cols <- colnames(meta)
  for (col in c(celltype_col, group_col, sample_col, filter_col)) {
    if (nzchar(col) && !(col %in% avail_cols)) {
      stop(sprintf(
        "Metadata column '%s' not found. Available columns: %s",
        col, paste(avail_cols, collapse = ", ")
      ))
    }
  }

  filter_vals <- character(0)
  if (nzchar(filter_col) && !nzchar(filter_values_json)) {
    stop("`filter_values` is required when `filter_col` is provided.")
  }
  if (!nzchar(filter_col) && nzchar(filter_values_json)) {
    stop("`filter_col` is required when `filter_values` is provided.")
  }
  if (nzchar(filter_col)) {
    parsed <- jsonlite::fromJSON(filter_values_json, simplifyVector = TRUE)
    if (!is.character(parsed) || length(parsed) == 0L || any(is.na(parsed))) {
      stop("`filter_values` must be a non-empty JSON array of strings.")
    }
    filter_vals <- unique(parsed)
  }

  n_cells_unfiltered <- as.integer(nrow(meta))
  if (nzchar(filter_col)) {
    fv <- as.character(meta[[filter_col]])
    keep <- !is.na(fv) & (fv %in% filter_vals)
    meta <- meta[keep, , drop = FALSE]
  }
  n_cells_total <- as.integer(nrow(meta))

  ct_vec <- if (n_cells_total > 0L) .smartcyto_summary_norm_label(meta[[celltype_col]]) else character(0)
  grp_vec <- if (nzchar(group_col) && n_cells_total > 0L) .smartcyto_summary_norm_label(meta[[group_col]]) else character(0)
  smp_vec <- if (nzchar(sample_col) && n_cells_total > 0L) .smartcyto_summary_norm_label(meta[[sample_col]]) else character(0)

  overall <- list()
  ct_levels <- character(0)
  if (n_cells_total > 0L) {
    tab <- table(ct_vec)
    ord <- order(-as.integer(tab), names(tab))
    ct_levels <- names(tab)[ord]
    overall <- lapply(ct_levels, function(lbl) {
      n <- as.integer(tab[[lbl]])
      list(
        label = lbl,
        n_cells = n,
        pct = .smartcyto_summary_pct(n, n_cells_total)
      )
    })
  }

  group_totals <- .smartcyto_summary_empty_map()
  by_group <- list()
  group_csv_rows <- list()
  if (nzchar(group_col) && n_cells_total > 0L) {
    grp_levels <- sort(unique(grp_vec))
    for (g in grp_levels) {
      idx <- which(grp_vec == g)
      n_g <- as.integer(length(idx))
      group_totals[[g]] <- n_g
      tab_g <- table(ct_vec[idx])
      counts_g <- stats::setNames(lapply(ct_levels, function(lbl) {
        if (lbl %in% names(tab_g)) as.integer(tab_g[[lbl]]) else 0L
      }), ct_levels)
      pct_g <- stats::setNames(lapply(ct_levels, function(lbl) {
        .smartcyto_summary_pct(counts_g[[lbl]], n_g)
      }), ct_levels)
      by_group[[length(by_group) + 1L]] <- list(
        group = g,
        n_cells = n_g,
        counts = counts_g,
        pct = pct_g
      )
      for (lbl in ct_levels) {
        group_csv_rows[[length(group_csv_rows) + 1L]] <- list(
          group = g,
          label = lbl,
          n_cells = counts_g[[lbl]],
          group_total = n_g,
          pct = pct_g[[lbl]]
        )
      }
    }
  }

  by_sample <- list()
  sample_csv_rows <- list()
  if (nzchar(sample_col) && n_cells_total > 0L) {
    smp_levels <- sort(unique(smp_vec))
    for (s in smp_levels) {
      idx <- which(smp_vec == s)
      n_s <- as.integer(length(idx))
      s_grp <- NULL
      s_grp_str <- ""
      if (nzchar(group_col)) {
        ug <- sort(unique(grp_vec[idx]))
        if (length(ug) == 1L) {
          s_grp <- ug[[1L]]
          s_grp_str <- ug[[1L]]
        } else if (length(ug) > 1L) {
          s_grp <- as.list(ug)
          s_grp_str <- paste(ug, collapse = ";")
        }
      }
      tab_s <- table(ct_vec[idx])
      counts_s <- stats::setNames(lapply(ct_levels, function(lbl) {
        if (lbl %in% names(tab_s)) as.integer(tab_s[[lbl]]) else 0L
      }), ct_levels)
      pct_s <- stats::setNames(lapply(ct_levels, function(lbl) {
        .smartcyto_summary_pct(counts_s[[lbl]], n_s)
      }), ct_levels)
      by_sample[[length(by_sample) + 1L]] <- list(
        sample = s,
        group = s_grp,
        n_cells = n_s,
        counts = counts_s,
        pct = pct_s
      )
      for (lbl in ct_levels) {
        sample_csv_rows[[length(sample_csv_rows) + 1L]] <- list(
          sample = s,
          group = s_grp_str,
          label = lbl,
          n_cells = counts_s[[lbl]],
          sample_total = n_s,
          pct = pct_s[[lbl]]
        )
      }
    }
  }

  group_fraction_summary <- list()
  group_fraction_note <- NULL
  if (nzchar(group_col) && nzchar(sample_col) && length(by_sample) > 0L) {
    uniq_entries <- Filter(function(e) is.character(e$group) && length(e$group) == 1L, by_sample)
    if (length(uniq_entries) > 0L) {
      entry_groups <- vapply(uniq_entries, function(e) e$group, character(1))
      gtab <- table(entry_groups)
      if (sum(gtab >= 2L) >= 2L) {
        for (g in sort(names(gtab))) {
          g_entries <- uniq_entries[entry_groups == g]
          n_smp <- as.integer(length(g_entries))
          for (lbl in ct_levels) {
            vals <- vapply(g_entries, function(e) as.numeric(e$pct[[lbl]]), numeric(1))
            group_fraction_summary[[length(group_fraction_summary) + 1L]] <- list(
              group = g,
              celltype = lbl,
              n_samples = n_smp,
              mean_pct = .smartcyto_summary_clean_num(mean(vals), 2L),
              sd_pct = if (n_smp >= 2L) .smartcyto_summary_clean_num(stats::sd(vals), 2L) else NA_real_,
              median_pct = .smartcyto_summary_clean_num(stats::median(vals), 2L)
            )
          }
        }
        group_fraction_note <- "Descriptive per-sample cell-type fraction summaries only; no hypothesis test or p-value computed."
      }
    }
  }

  output_paths <- character(0)
  if (isTRUE(write_csv)) {
    out_dir <- .smartcyto_summary_check_nonempty_str(out_dir, "out_dir")
    df_overall <- if (length(overall) > 0L) {
      data.frame(
        label = vapply(overall, function(r) r$label, character(1)),
        n_cells = vapply(overall, function(r) r$n_cells, integer(1)),
        pct = vapply(overall, function(r) r$pct, numeric(1)),
        stringsAsFactors = FALSE
      )
    } else {
      data.frame(label = character(0), n_cells = integer(0), pct = numeric(0), stringsAsFactors = FALSE)
    }
    .smartcyto_summary_write_table_atomic(df_overall, file.path(out_dir, "composition_overall.csv"))
    output_paths <- c(output_paths, paste0(out_rel_dir, "/composition_overall.csv"))

    if (nzchar(group_col)) {
      df_grp <- if (length(group_csv_rows) > 0L) {
        data.frame(
          group = vapply(group_csv_rows, function(r) r$group, character(1)),
          label = vapply(group_csv_rows, function(r) r$label, character(1)),
          n_cells = vapply(group_csv_rows, function(r) r$n_cells, integer(1)),
          group_total = vapply(group_csv_rows, function(r) r$group_total, integer(1)),
          pct = vapply(group_csv_rows, function(r) r$pct, numeric(1)),
          stringsAsFactors = FALSE
        )
      } else {
        data.frame(
          group = character(0), label = character(0), n_cells = integer(0),
          group_total = integer(0), pct = numeric(0), stringsAsFactors = FALSE
        )
      }
      .smartcyto_summary_write_table_atomic(df_grp, file.path(out_dir, "composition_by_group.csv"))
      output_paths <- c(output_paths, paste0(out_rel_dir, "/composition_by_group.csv"))
    }

    if (nzchar(sample_col)) {
      df_smp <- if (length(sample_csv_rows) > 0L) {
        data.frame(
          sample = vapply(sample_csv_rows, function(r) r$sample, character(1)),
          group = vapply(sample_csv_rows, function(r) r$group, character(1)),
          label = vapply(sample_csv_rows, function(r) r$label, character(1)),
          n_cells = vapply(sample_csv_rows, function(r) r$n_cells, integer(1)),
          sample_total = vapply(sample_csv_rows, function(r) r$sample_total, integer(1)),
          pct = vapply(sample_csv_rows, function(r) r$pct, numeric(1)),
          stringsAsFactors = FALSE
        )
      } else {
        data.frame(
          sample = character(0), group = character(0), label = character(0),
          n_cells = integer(0), sample_total = integer(0), pct = numeric(0),
          stringsAsFactors = FALSE
        )
      }
      .smartcyto_summary_write_table_atomic(df_smp, file.path(out_dir, "composition_by_sample.csv"))
      output_paths <- c(output_paths, paste0(out_rel_dir, "/composition_by_sample.csv"))
    }
  }

  list(
    celltype_col = celltype_col,
    group_col = group_col,
    sample_col = sample_col,
    filter_col = filter_col,
    filter_values = as.list(filter_vals),
    n_cells_unfiltered = n_cells_unfiltered,
    n_cells_total = n_cells_total,
    overall = overall,
    group_totals = group_totals,
    by_group = by_group,
    by_sample = by_sample,
    group_fraction_summary = group_fraction_summary,
    group_fraction_note = group_fraction_note,
    output_paths = as.list(output_paths)
  )
}

smartcyto_check_marker_panel <- function(
  object,
  genes = NULL,
  genes_json = "",
  group_by = "seurat_clusters",
  assay = "RNA",
  layer = "data",
  min_expr = 0.0
) {
  group_by <- .smartcyto_summary_check_nonempty_str(group_by, "group_by")
  assay <- .smartcyto_summary_check_nonempty_str(assay, "assay")
  layer <- .smartcyto_summary_check_nonempty_str(layer, "layer")

  if (is.logical(min_expr) || !is.numeric(min_expr) || length(min_expr) != 1L ||
      is.na(min_expr) || is.nan(min_expr) || is.infinite(min_expr) || min_expr < 0) {
    stop("`min_expr` must be a finite number >= 0.")
  }
  min_expr <- as.numeric(min_expr)

  if (is.null(genes) && nzchar(trimws(genes_json))) {
    parsed <- jsonlite::fromJSON(genes_json, simplifyVector = TRUE)
    if (!is.character(parsed)) {
      stop("`genes` must be a non-empty JSON array of strings.")
    }
    genes <- parsed
  }
  if (!is.character(genes) || length(genes) == 0L || any(is.na(genes))) {
    stop("`genes` must be a non-empty array of gene names.")
  }
  if (length(genes) > 200L) {
    stop("`genes` supports at most 200 genes per call.")
  }
  req_genes <- trimws(genes)
  if (any(!nzchar(req_genes))) {
    stop("`genes` must contain only non-empty strings.")
  }
  req_genes <- unique(req_genes)

  meta <- object@meta.data
  if (!(group_by %in% colnames(meta))) {
    stop(sprintf(
      "Metadata column '%s' not found. Available columns: %s",
      group_by, paste(colnames(meta), collapse = ", ")
    ))
  }

  assays <- SeuratObject::Assays(object)
  if (!(assay %in% assays)) {
    stop(sprintf(
      "Assay '%s' not found on object. Available assays: %s",
      assay, paste(assays, collapse = ", ")
    ))
  }

  assay_obj <- object[[assay]]
  avail_layers <- SeuratObject::Layers(assay_obj)
  has_split <- inherits(assay_obj, "Assay5") &&
    !(layer %in% avail_layers) &&
    any(startsWith(avail_layers, paste0(layer, ".")))
  if (!(layer %in% avail_layers) && !has_split) {
    stop(sprintf(
      "Layer '%s' not found in assay '%s'. Available layers: %s",
      layer, assay, paste(avail_layers, collapse = ", ")
    ))
  }
  if (has_split) {
    # Join only the requested layer on a local copy so .GlobalEnv$seurat_obj is untouched.
    assay_obj <- SeuratObject::JoinLayers(assay_obj, layers = layer)
    avail_layers <- SeuratObject::Layers(assay_obj)
  }
  if (!(layer %in% avail_layers)) {
    stop(sprintf(
      "Layer '%s' not found in assay '%s'. Available layers: %s",
      layer, assay, paste(avail_layers, collapse = ", ")
    ))
  }

  mat <- SeuratObject::LayerData(assay_obj, layer = layer)
  if (is.null(rownames(mat)) || is.null(colnames(mat))) {
    stop(sprintf("Layer '%s' in assay '%s' is missing row or column names.", layer, assay))
  }

  cells <- colnames(mat)
  grp_raw <- as.character(meta[cells, group_by])
  valid_idx <- which(!is.na(grp_raw) & nzchar(grp_raw))
  grp_vec <- grp_raw[valid_idx]
  groups <- sort(unique(grp_vec))
  n_cells_by_group <- if (length(groups) > 0L) {
    gtab <- table(grp_vec)
    stats::setNames(as.list(as.integer(gtab[groups])), groups)
  } else {
    .smartcyto_summary_empty_map()
  }

  present_genes <- req_genes[req_genes %in% rownames(mat)]
  missing_genes <- req_genes[!(req_genes %in% rownames(mat))]

  stats_rows <- list()
  if (length(present_genes) > 0L && length(groups) > 0L) {
    # Subset to the requested marker panel first so matrix ops stay sparse and small.
    sub_mat <- mat[present_genes, valid_idx, drop = FALSE]
    n_g_genes <- length(present_genes)
    by_group_res <- vector("list", length(groups))
    names(by_group_res) <- groups
    for (g in groups) {
      col_idx <- which(grp_vec == g)
      g_mat <- sub_mat[, col_idx, drop = FALSE]
      n_cells <- as.integer(length(col_idx))
      means <- as.numeric(Matrix::rowMeans(g_mat))
      pos_mask <- g_mat > min_expr
      n_expr <- as.integer(Matrix::rowSums(pos_mask))
      pos_sums <- as.numeric(Matrix::rowSums(g_mat * pos_mask))
      by_group_res[[g]] <- list(
        n_cells = n_cells,
        n_expr = n_expr,
        means = means,
        pos_sums = pos_sums
      )
    }
    stats_rows <- vector("list", n_g_genes * length(groups))
    k <- 1L
    for (gi in seq_len(n_g_genes)) {
      gene_name <- present_genes[[gi]]
      for (g in groups) {
        entry <- by_group_res[[g]]
        n_cells <- entry$n_cells
        n_expr <- entry$n_expr[[gi]]
        mean_val <- .smartcyto_summary_clean_num(entry$means[[gi]], 4L)
        mean_pos <- if (n_expr > 0L) {
          .smartcyto_summary_clean_num(entry$pos_sums[[gi]] / n_expr, 4L)
        } else {
          NA_real_
        }
        stats_rows[[k]] <- list(
          gene = gene_name,
          group = g,
          n_cells = n_cells,
          n_expressing = n_expr,
          pct_expressed = .smartcyto_summary_pct(n_expr, n_cells),
          mean_expr = mean_val,
          mean_expr_pos = mean_pos
        )
        k <- k + 1L
      }
    }
  }

  list(
    group_by = group_by,
    assay = assay,
    layer = layer,
    min_expr = min_expr,
    genes_present = as.list(present_genes),
    missing_genes = as.list(missing_genes),
    groups = as.list(groups),
    n_cells_by_group = n_cells_by_group,
    stats = stats_rows
  )
}
