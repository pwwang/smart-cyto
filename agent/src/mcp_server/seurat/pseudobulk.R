# Donor-level pseudobulk aggregation and edgeR quasi-likelihood DE helpers.
#
#   smartcyto_pseudobulk_counts()  Aggregate raw counts by donor per cell type
#                                  and write pseudobulk-output/
#                                  pseudobulk_counts.<celltype>.csv (genes x donors).
#   smartcyto_pseudobulk_de()      Run the audited edgeR-QLF donor-level model:
#                                  donor sums -> DGEList -> filterByExpr -> TMM ->
#                                  model.matrix -> estimateDisp -> glmQLFit ->
#                                  glmQLFTest(coef=<group term>) -> topTags(n=Inf).
#                                  Writes pseudobulk-output/
#                                  edgeR@<celltype>@<contrast>.csv.
#
# Neither function modifies the Seurat object on disk or in .GlobalEnv.
# If edgeR is absent, smartcyto_pseudobulk_de() returns a not_computed result
# and never substitutes another test.

.smartcyto_pb_safe_celltype <- function(value) {
  out <- gsub("[^A-Za-z0-9_-]+", "_", as.character(value))
  out <- gsub("^_+|_+$", "", out)
  if (!nzchar(out)) "NA" else out
}

.smartcyto_pb_safe_part <- function(value) {
  out <- gsub("[^A-Za-z0-9._-]+", "_", as.character(value))
  out <- gsub("^_+|_+$", "", out)
  if (!nzchar(out)) "NA" else out
}

.smartcyto_pb_clean_num <- function(x) {
  val <- as.numeric(x)
  if (length(val) != 1L || is.na(val) || is.nan(val) || is.infinite(val)) {
    return(NA_real_)
  }
  signif(val, 4)
}

.smartcyto_pb_empty_named_list <- function() {
  stats::setNames(list(), character(0))
}

.smartcyto_pb_check_nonempty_str <- function(value, name) {
  if (!is.character(value) || length(value) != 1L || is.na(value) || !nzchar(trimws(value))) {
    stop(sprintf("`%s` must be a non-empty string.", name))
  }
  trimws(value)
}

.smartcyto_pb_check_min_cells <- function(min_cells) {
  if (is.null(min_cells)) return(NULL)
  if (is.logical(min_cells) || !is.numeric(min_cells) || length(min_cells) != 1L ||
      is.na(min_cells) || is.nan(min_cells) || is.infinite(min_cells) ||
      min_cells < 1 || min_cells != floor(min_cells)) {
    stop("`min_cells` must be a positive integer or NULL.")
  }
  as.integer(min_cells)
}

.smartcyto_pb_check_padj <- function(padj) {
  if (is.logical(padj) || !is.numeric(padj) || length(padj) != 1L ||
      is.na(padj) || is.nan(padj) || is.infinite(padj) ||
      padj <= 0 || padj > 1) {
    stop("`padj` must be a finite number in (0, 1].")
  }
  as.numeric(padj)
}

.smartcyto_pb_check_lfc <- function(lfc) {
  if (is.logical(lfc) || !is.numeric(lfc) || length(lfc) != 1L ||
      is.na(lfc) || is.nan(lfc) || is.infinite(lfc) ||
      lfc < 0) {
    stop("`lfc` must be a finite number >= 0.")
  }
  as.numeric(lfc)
}

.smartcyto_pb_check_collisions <- function(labels, safe_labels, kind) {
  if (anyDuplicated(safe_labels) > 0L) {
    dup_vals <- unique(safe_labels[duplicated(safe_labels)])
    details <- vapply(dup_vals, function(dv) {
      hits <- unique(labels[safe_labels == dv])
      sprintf("%s -> '%s'", paste(sprintf("'%s'", hits), collapse = ", "), dv)
    }, character(1))
    stop(sprintf(
      "Filename sanitization collision for %s: %s.",
      kind, paste(details, collapse = "; ")
    ))
  }
  invisible(TRUE)
}

.smartcyto_pb_counts_matrix <- function(object, assay = "RNA", layer = "counts", join = TRUE) {
  assays <- SeuratObject::Assays(object)
  if (!(assay %in% assays)) {
    stop(sprintf(
      "Assay '%s' not found on object. Available assays: %s",
      assay, paste(assays, collapse = ", ")
    ))
  }
  assay_obj <- object[[assay]]
  avail <- SeuratObject::Layers(assay_obj)
  has_split <- inherits(assay_obj, "Assay5") &&
    !(layer %in% avail) &&
    any(startsWith(avail, paste0(layer, ".")))
  if (!(layer %in% avail) && !has_split) {
    stop(sprintf(
      "Layer '%s' not found in assay '%s'. Available layers: %s",
      layer, assay, paste(avail, collapse = ", ")
    ))
  }
  if (!isTRUE(join)) {
    if (layer %in% avail) {
      cnts <- SeuratObject::LayerData(assay_obj, layer = layer)
      if (is.null(colnames(cnts)) || is.null(rownames(cnts))) {
        stop(sprintf("Layer '%s' in assay '%s' is missing row or column names.", layer, assay))
      }
    }
    return(NULL)
  }
  if (has_split) {
    # Join only the requested layer on the local copy so .GlobalEnv$seurat_obj is not mutated.
    assay_obj <- SeuratObject::JoinLayers(assay_obj, layers = layer)
    avail <- SeuratObject::Layers(assay_obj)
  }
  if (!(layer %in% avail)) {
    stop(sprintf(
      "Layer '%s' not found in assay '%s'. Available layers: %s",
      layer, assay, paste(avail, collapse = ", ")
    ))
  }
  cnts <- SeuratObject::LayerData(assay_obj, layer = layer)
  if (is.null(colnames(cnts)) || is.null(rownames(cnts))) {
    stop(sprintf("Layer '%s' in assay '%s' is missing row or column names.", layer, assay))
  }
  cnts
}

.smartcyto_pb_check_donor_map <- function(meta, sample_col, col_name) {
  if (!(col_name %in% colnames(meta))) {
    stop(sprintf(
      "Metadata column '%s' not found. Available columns: %s",
      col_name, paste(colnames(meta), collapse = ", ")
    ))
  }
  samples <- as.character(meta[[sample_col]])
  vals <- as.character(meta[[col_name]])
  ok <- !is.na(samples) & nzchar(samples)
  split_vals <- split(vals[ok], samples[ok])
  donor_val <- character(length(split_vals))
  names(donor_val) <- names(split_vals)
  for (d in names(split_vals)) {
    uniq <- unique(split_vals[[d]][!is.na(split_vals[[d]]) & nzchar(split_vals[[d]])])
    if (length(uniq) > 1L) {
      stop(sprintf(
        "Donor '%s' in '%s' maps to multiple values of '%s': %s",
        d, sample_col, col_name, paste(sort(uniq), collapse = ", ")
      ))
    }
    donor_val[[d]] <- if (length(uniq) == 1L) uniq[[1L]] else NA_character_
  }
  donor_val
}

.smartcyto_pb_aggregate <- function(cnts, meta, ct_cells, sample_col, min_cells = NULL) {
  n_cells_before_na <- length(ct_cells)
  samples <- as.character(meta[ct_cells, sample_col])
  valid <- !is.na(samples) & nzchar(samples)
  n_na_sample <- sum(!valid)
  ct_cells <- ct_cells[valid]
  samples <- samples[valid]
  if (length(ct_cells) == 0L) {
    return(list(
      pb_all = NULL,
      donors = character(0),
      kept_donors = character(0),
      dropped_donors = character(0),
      cell_counts = integer(0),
      n_cells_total = as.integer(n_cells_before_na),
      n_cells_valid_sample = 0L,
      n_cells_kept = 0L,
      n_cells_na_sample = as.integer(n_na_sample)
    ))
  }
  tab <- table(samples)
  donors <- sort(names(tab))
  cell_counts <- as.integer(tab[donors])
  names(cell_counts) <- donors

  s <- factor(samples, levels = donors)
  ind <- Matrix::sparseMatrix(
    i = seq_along(s),
    j = as.integer(s),
    x = 1,
    dims = c(length(s), length(donors)),
    dimnames = list(ct_cells, donors)
  )
  pb_all <- as.matrix(cnts[, ct_cells, drop = FALSE] %*% ind)
  storage.mode(pb_all) <- "double"

  if (is.null(min_cells)) {
    kept_donors <- donors
  } else {
    mc <- as.integer(min_cells)
    kept_donors <- donors[cell_counts >= mc]
  }
  dropped_donors <- setdiff(donors, kept_donors)
  n_cells_kept <- if (length(kept_donors) > 0L) sum(cell_counts[kept_donors]) else 0L

  list(
    pb_all = pb_all,
    donors = donors,
    kept_donors = kept_donors,
    dropped_donors = dropped_donors,
    cell_counts = cell_counts,
    n_cells_total = as.integer(n_cells_before_na),
    n_cells_valid_sample = as.integer(length(ct_cells)),
    n_cells_kept = as.integer(n_cells_kept),
    n_cells_na_sample = as.integer(n_na_sample)
  )
}

.smartcyto_pb_select_celltypes <- function(meta, celltype_col, celltypes = NULL) {
  raw_ct <- as.character(meta[[celltype_col]])
  present <- sort(unique(raw_ct[!is.na(raw_ct) & nzchar(raw_ct)]))
  if (is.null(celltypes) || length(celltypes) == 0L) {
    return(present)
  }
  req <- unique(as.character(unlist(celltypes, use.names = FALSE)))
  missing <- setdiff(req, present)
  if (length(missing) > 0L) {
    stop(sprintf(
      "Cell type(s) not found in '%s': %s. Available: %s",
      celltype_col, paste(missing, collapse = ", "), paste(present, collapse = ", ")
    ))
  }
  req
}

.smartcyto_pb_write_table_atomic <- function(df, out_csv) {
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

.smartcyto_pb_write_matrix <- function(pb_mat, out_csv) {
  df <- data.frame(gene = rownames(pb_mat), pb_mat, check.names = FALSE, stringsAsFactors = FALSE)
  .smartcyto_pb_write_table_atomic(df, out_csv)
}

smartcyto_pseudobulk_counts <- function(
  object,
  out_dir,
  celltype_col = "celltype",
  sample_col = "Sample",
  group_col = "Group",
  layer = "counts",
  assay = "RNA",
  celltypes = NULL,
  min_cells = NULL,
  out_rel_dir = "pseudobulk-output"
) {
  celltype_col <- .smartcyto_pb_check_nonempty_str(celltype_col, "celltype_col")
  sample_col <- .smartcyto_pb_check_nonempty_str(sample_col, "sample_col")
  group_col <- .smartcyto_pb_check_nonempty_str(group_col, "group_col")
  layer <- .smartcyto_pb_check_nonempty_str(layer, "layer")
  assay <- .smartcyto_pb_check_nonempty_str(assay, "assay")
  min_cells <- .smartcyto_pb_check_min_cells(min_cells)

  meta <- object@meta.data
  for (col in c(celltype_col, sample_col, group_col)) {
    if (!(col %in% colnames(meta))) {
      stop(sprintf(
        "Metadata column '%s' not found. Available columns: %s",
        col, paste(colnames(meta), collapse = ", ")
      ))
    }
  }
  donor_groups <- .smartcyto_pb_check_donor_map(meta, sample_col, group_col)
  cts <- .smartcyto_pb_select_celltypes(meta, celltype_col, celltypes)
  safe_cts <- vapply(cts, .smartcyto_pb_safe_celltype, character(1))
  .smartcyto_pb_check_collisions(cts, safe_cts, "celltypes")
  cnts <- .smartcyto_pb_counts_matrix(object, assay = assay, layer = layer, join = TRUE)

  ct_results <- list()
  output_paths <- character(0)
  all_donors_seen <- character(0)

  raw_ct <- as.character(meta[[celltype_col]])
  for (idx in seq_along(cts)) {
    ct <- cts[[idx]]
    safe_ct <- unname(safe_cts[[idx]])
    ct_cells <- rownames(meta)[!is.na(raw_ct) & raw_ct == ct]
    agg <- .smartcyto_pb_aggregate(cnts, meta, ct_cells, sample_col, min_cells = min_cells)
    all_donors_seen <- union(all_donors_seen, agg$donors)

    donor_rows <- list()
    if (length(agg$donors) > 0L) {
      totals <- colSums(agg$pb_all)
      detected <- colSums(agg$pb_all > 0)
      donor_rows <- lapply(agg$donors, function(d) {
        g <- unname(donor_groups[[d]])
        list(
          donor = d,
          group = if (is.na(g)) NULL else g,
          n_cells = as.integer(agg$cell_counts[[d]]),
          kept = d %in% agg$kept_donors,
          total_counts = as.numeric(totals[[d]]),
          detected_genes = as.integer(detected[[d]])
        )
      })
    }

    written <- FALSE
    rel_path <- ""
    ct_status <- "done"
    ct_reason <- NULL
    groups_kept <- .smartcyto_pb_empty_named_list()
    if (length(agg$kept_donors) > 0L) {
      fname <- paste0("pseudobulk_counts.", safe_ct, ".csv")
      out_csv <- file.path(out_dir, fname)
      rel_path <- file.path(out_rel_dir, fname)
      .smartcyto_pb_write_matrix(agg$pb_all[, agg$kept_donors, drop = FALSE], out_csv)
      written <- TRUE
      output_paths <- c(output_paths, rel_path)
      kg <- unname(donor_groups[agg$kept_donors])
      kg <- kg[!is.na(kg)]
      if (length(kg) > 0L) {
        gtab <- table(kg)
        groups_kept <- stats::setNames(as.list(as.integer(gtab)), names(gtab))
      }
    } else {
      ct_status <- "not_computed"
      ct_reason <- if (length(agg$donors) > 0L) {
        "All donors dropped by min_cells"
      } else {
        "No cells with non-empty sample label"
      }
    }

    cells_map <- if (length(agg$cell_counts) > 0L) {
      stats::setNames(as.list(as.integer(agg$cell_counts)), names(agg$cell_counts))
    } else {
      .smartcyto_pb_empty_named_list()
    }

    ct_results[[length(ct_results) + 1L]] <- list(
      celltype = ct,
      safe_celltype = safe_ct,
      status = ct_status,
      reason = ct_reason,
      output_path = rel_path,
      written = written,
      n_genes = as.integer(nrow(cnts)),
      n_cells_total = agg$n_cells_total,
      n_cells_valid_sample = agg$n_cells_valid_sample,
      n_cells_kept = agg$n_cells_kept,
      n_cells_na_sample = agg$n_cells_na_sample,
      n_donors_total = as.integer(length(agg$donors)),
      n_donors_kept = as.integer(length(agg$kept_donors)),
      n_donors_dropped = as.integer(length(agg$dropped_donors)),
      cells_per_donor = cells_map,
      dropped_donors = as.list(agg$dropped_donors),
      groups = groups_kept,
      donors = donor_rows
    )
  }

  list(
    output_dir = out_rel_dir,
    celltype_col = celltype_col,
    sample_col = sample_col,
    group_col = group_col,
    assay = assay,
    layer = layer,
    min_cells = if (is.null(min_cells)) NULL else as.integer(min_cells),
    n_genes = as.integer(nrow(cnts)),
    n_celltypes = as.integer(length(ct_results)),
    n_total_donors = as.integer(length(all_donors_seen)),
    output_paths = as.list(output_paths),
    celltypes = ct_results
  )
}

.smartcyto_pb_parse_contrasts <- function(contrasts) {
  if (is.null(contrasts) || length(contrasts) == 0L) {
    stop("`contrasts` must be a non-empty list of [ident_1, ident_2] pairs.")
  }
  out <- list()
  for (item in contrasts) {
    if (is.list(item) && !is.null(names(item)) &&
        all(c("ident_1", "ident_2") %in% names(item))) {
      v1 <- item$ident_1
      v2 <- item$ident_2
      if (!is.character(v1) || length(v1) != 1L || !is.character(v2) || length(v2) != 1L) {
        stop("Each contrast must specify two string group labels [ident_1, ident_2].")
      }
      g1 <- trimws(v1)
      g2 <- trimws(v2)
    } else {
      raw_vec <- unlist(item, use.names = FALSE)
      if (!is.character(raw_vec) || length(raw_vec) != 2L) {
        stop("Each contrast must specify exactly two string group labels [ident_1, ident_2].")
      }
      g1 <- trimws(raw_vec[[1L]])
      g2 <- trimws(raw_vec[[2L]])
    }
    if (is.na(g1) || is.na(g2) || !nzchar(g1) || !nzchar(g2) || identical(g1, g2)) {
      stop(sprintf("Invalid contrast (%s vs %s): need two distinct non-empty labels.", g1, g2))
    }
    out[[length(out) + 1L]] <- c(g1, g2)
  }
  out
}

.smartcyto_pb_resolve_design <- function(design, covariates, meta, sample_col) {
  if (!is.character(design) || length(design) != 1L || is.na(design) ||
      !startsWith(trimws(design), "~")) {
    stop("`design` must be a formula string starting with '~', e.g. '~ group'.")
  }
  cov_cols <- if (is.null(covariates) || length(covariates) == 0L) {
    character(0)
  } else {
    unique(as.character(unlist(covariates, use.names = FALSE)))
  }
  cov_cols <- cov_cols[!is.na(cov_cols) & nzchar(trimws(cov_cols))]
  cov_cols <- trimws(cov_cols)
  if ("group" %in% cov_cols) {
    stop("`covariates` cannot include reserved name 'group' (it is mapped from `group_col`).")
  }

  design_trimmed <- trimws(design)
  formula_obj <- tryCatch(stats::as.formula(design_trimmed), error = function(e) {
    stop(sprintf("Invalid `design` formula '%s': %s", design_trimmed, conditionMessage(e)))
  })
  terms_obj <- stats::terms(formula_obj)
  term_labels <- attr(terms_obj, "term.labels")
  if (!("group" %in% term_labels)) {
    stop("`design` must include the 'group' term (e.g. '~ group' or '~ group + sex').")
  }
  factors_mat <- attr(terms_obj, "factors")
  term_orders <- attr(terms_obj, "order")
  if (!is.null(factors_mat) && "group" %in% rownames(factors_mat) &&
      length(term_orders) == ncol(factors_mat)) {
    bad_idx <- which(term_orders > 1L & factors_mat["group", ] != 0L)
    if (length(bad_idx) > 0L) {
      stop(sprintf(
        "Interaction term(s) involving 'group' are not supported by single-term glmQLFTest (%s). Use an additive formula such as '~ group + covariate'.",
        paste(term_labels[bad_idx], collapse = ", ")
      ))
    }
  }

  formula_vars <- all.vars(formula_obj)
  extra_vars <- setdiff(formula_vars, "group")
  is_default_design <- identical(gsub("\\s+", "", design_trimmed), "~group")
  if (!is_default_design && length(cov_cols) > 0L) {
    unlisted <- setdiff(cov_cols, extra_vars)
    if (length(unlisted) > 0L) {
      stop(sprintf(
        "Covariate(s) %s listed in `covariates` are not referenced in custom `design` '%s'.",
        paste(sprintf("'%s'", unlisted), collapse = ", "),
        design_trimmed
      ))
    }
  }

  all_covs <- unique(c(cov_cols, extra_vars))

  # When caller keeps default "~ group" and supplies covariates, append them.
  if (is_default_design && length(cov_cols) > 0L) {
    formula_obj <- stats::reformulate(c("group", all_covs))
    terms_obj <- stats::terms(formula_obj)
    term_labels <- attr(terms_obj, "term.labels")
  }

  cov_maps <- list()
  for (col in all_covs) {
    if (!(col %in% colnames(meta))) {
      stop(sprintf(
        "Covariate column '%s' not found. Available columns: %s",
        col, paste(colnames(meta), collapse = ", ")
      ))
    }
    raw_map <- .smartcyto_pb_check_donor_map(meta, sample_col, col)
    # Preserve numeric covariates as numeric; keep others as character (factorised per contrast).
    if (is.numeric(meta[[col]])) {
      num_map <- suppressWarnings(as.numeric(raw_map))
      names(num_map) <- names(raw_map)
      cov_maps[[col]] <- num_map
    } else {
      cov_maps[[col]] <- raw_map
    }
  }

  list(
    formula = formula_obj,
    design_str = paste(deparse(formula_obj), collapse = " "),
    term_labels = term_labels,
    cov_cols = all_covs,
    cov_maps = cov_maps
  )
}

smartcyto_pseudobulk_de <- function(
  object,
  out_dir,
  contrasts,
  celltype_col = "celltype",
  sample_col = "Sample",
  group_col = "Group",
  layer = "counts",
  assay = "RNA",
  celltypes = NULL,
  design = "~ group",
  covariates = NULL,
  test = "edgeR-QLF",
  min_cells = NULL,
  padj = 0.05,
  lfc = 0.0,
  out_rel_dir = "pseudobulk-output"
) {
  if (!identical(test, "edgeR-QLF")) {
    stop(sprintf(
      "Unsupported pseudobulk test '%s'. Only 'edgeR-QLF' is implemented; no substitute test is run.",
      test
    ))
  }
  celltype_col <- .smartcyto_pb_check_nonempty_str(celltype_col, "celltype_col")
  sample_col <- .smartcyto_pb_check_nonempty_str(sample_col, "sample_col")
  group_col <- .smartcyto_pb_check_nonempty_str(group_col, "group_col")
  layer <- .smartcyto_pb_check_nonempty_str(layer, "layer")
  assay <- .smartcyto_pb_check_nonempty_str(assay, "assay")
  min_cells <- .smartcyto_pb_check_min_cells(min_cells)
  padj <- .smartcyto_pb_check_padj(padj)
  lfc <- .smartcyto_pb_check_lfc(lfc)
  parsed_contrasts <- .smartcyto_pb_parse_contrasts(contrasts)

  meta <- object@meta.data
  for (col in c(celltype_col, sample_col, group_col)) {
    if (!(col %in% colnames(meta))) {
      stop(sprintf(
        "Metadata column '%s' not found. Available columns: %s",
        col, paste(colnames(meta), collapse = ", ")
      ))
    }
  }
  donor_groups <- .smartcyto_pb_check_donor_map(meta, sample_col, group_col)
  design_info <- .smartcyto_pb_resolve_design(design, covariates, meta, sample_col)
  # Validate assay/layer existence without joining split Assay5 layers before edgeR probe.
  .smartcyto_pb_counts_matrix(object, assay = assay, layer = layer, join = FALSE)
  cts <- .smartcyto_pb_select_celltypes(meta, celltype_col, celltypes)
  safe_cts <- vapply(cts, .smartcyto_pb_safe_celltype, character(1))
  .smartcyto_pb_check_collisions(cts, safe_cts, "celltypes")
  contrast_labels <- vapply(parsed_contrasts, function(cc) paste(cc[[1L]], "vs", cc[[2L]]), character(1))
  safe_contrasts <- vapply(parsed_contrasts, function(cc) {
    paste0(.smartcyto_pb_safe_part(cc[[1L]]), "_vs_", .smartcyto_pb_safe_part(cc[[2L]]))
  }, character(1))
  .smartcyto_pb_check_collisions(contrast_labels, safe_contrasts, "contrasts")

  # Probe edgeR directly on the daemon; never substitute another DE test.
  if (!requireNamespace("edgeR", quietly = TRUE)) {
    n_req <- as.integer(length(parsed_contrasts) * length(cts))
    return(list(
      computed = FALSE,
      reason = "edgeR package is not installed on the R daemon; no substitute test was run.",
      test = test,
      missing_packages = list("edgeR"),
      edgeR_version = NULL,
      design = design_info$design_str,
      covariates = as.list(design_info$cov_cols),
      min_cells = if (is.null(min_cells)) NULL else as.integer(min_cells),
      output_dir = out_rel_dir,
      n_contrasts_requested = n_req,
      n_contrasts_computed = 0L,
      n_contrasts_not_computed = n_req,
      output_paths = list(),
      results = list()
    ))
  }

  cnts <- .smartcyto_pb_counts_matrix(object, assay = assay, layer = layer, join = TRUE)

  raw_ct <- as.character(meta[[celltype_col]])
  results <- list()
  output_paths <- character(0)
  n_computed <- 0L
  n_not_computed <- 0L

  for (ct_idx in seq_along(cts)) {
    ct <- cts[[ct_idx]]
    safe_ct <- unname(safe_cts[[ct_idx]])
    ct_cells <- rownames(meta)[!is.na(raw_ct) & raw_ct == ct]
    agg <- .smartcyto_pb_aggregate(cnts, meta, ct_cells, sample_col, min_cells = min_cells)
    all_groups <- if (length(agg$donors) > 0L) unname(donor_groups[agg$donors]) else character(0)
    kept_groups <- if (length(agg$kept_donors) > 0L) unname(donor_groups[agg$kept_donors]) else character(0)

    for (cc_idx in seq_along(parsed_contrasts)) {
      cc <- parsed_contrasts[[cc_idx]]
      g1 <- cc[[1L]]
      g2 <- cc[[2L]]
      contrast_label <- contrast_labels[[cc_idx]]
      safe_contrast <- safe_contrasts[[cc_idx]]

      all_in_contrast <- agg$donors[!is.na(all_groups) & all_groups %in% c(g1, g2)]
      sel_donors <- agg$kept_donors[!is.na(kept_groups) & kept_groups %in% c(g1, g2)]
      n_dropped_contrast <- length(setdiff(all_in_contrast, sel_donors))
      sel_groups <- if (length(sel_donors) > 0L) unname(donor_groups[sel_donors]) else character(0)

      n1 <- sum(sel_groups == g1)
      n2 <- sum(sel_groups == g2)
      c1 <- if (n1 > 0L) sum(agg$cell_counts[sel_donors[sel_groups == g1]]) else 0L
      c2 <- if (n2 > 0L) sum(agg$cell_counts[sel_donors[sel_groups == g2]]) else 0L
      donors_by_group <- stats::setNames(list(as.integer(n1), as.integer(n2)), c(g1, g2))
      cells_by_group <- stats::setNames(list(as.integer(c1), as.integer(c2)), c(g1, g2))
      cells_map <- if (length(sel_donors) > 0L) {
        stats::setNames(as.list(as.integer(agg$cell_counts[sel_donors])), sel_donors)
      } else {
        .smartcyto_pb_empty_named_list()
      }

      base_entry <- list(
        celltype = ct,
        safe_celltype = safe_ct,
        contrast = contrast_label,
        safe_contrast = safe_contrast,
        ident_1 = g1,
        ident_2 = g2,
        design = design_info$design_str,
        n_genes_input = as.integer(nrow(cnts)),
        n_donors_total = as.integer(length(all_in_contrast)),
        n_donors_kept = as.integer(length(sel_donors)),
        n_donors_dropped_min_cells = as.integer(n_dropped_contrast),
        n_donors_by_group = donors_by_group,
        n_cells_by_group = cells_by_group,
        cells_per_donor = cells_map
      )

      if (n1 < 1L || n2 < 1L) {
        n_not_computed <- n_not_computed + 1L
        results[[length(results) + 1L]] <- c(base_entry, list(
          status = "not_computed",
          reason = sprintf(
            "Both contrast groups need at least 1 donor after filtering (%s: %d, %s: %d).",
            g1, n1, g2, n2
          ),
          output_path = "",
          coef_index = NULL,
          coef_name = NULL,
          n_genes_tested = 0L
        ))
        next
      }

      # Reference level is ident_2 so positive logFC means higher in ident_1.
      grp <- factor(sel_groups, levels = c(g2, g1))
      sample_df <- data.frame(group = grp, row.names = sel_donors, stringsAsFactors = FALSE)
      cov_na <- FALSE
      for (col in design_info$cov_cols) {
        vals <- unname(design_info$cov_maps[[col]][sel_donors])
        if (any(is.na(vals))) {
          cov_na <- TRUE
          na_msg <- sprintf("Missing values in covariate '%s' for donors in contrast '%s'.", col, contrast_label)
          break
        }
        if (is.numeric(vals)) {
          sample_df[[col]] <- vals
        } else {
          sample_df[[col]] <- factor(as.character(vals))
        }
      }
      if (cov_na) {
        n_not_computed <- n_not_computed + 1L
        results[[length(results) + 1L]] <- c(base_entry, list(
          status = "not_computed",
          reason = na_msg,
          output_path = "",
          coef_index = NULL,
          coef_name = NULL,
          n_genes_tested = 0L
        ))
        next
      }

      design_mat <- tryCatch(
        stats::model.matrix(design_info$formula, data = sample_df),
        error = function(e) e
      )
      if (inherits(design_mat, "error")) {
        n_not_computed <- n_not_computed + 1L
        results[[length(results) + 1L]] <- c(base_entry, list(
          status = "not_computed",
          reason = paste("Could not build design matrix:", conditionMessage(design_mat)),
          output_path = "",
          coef_index = NULL,
          coef_name = NULL,
          n_genes_tested = 0L
        ))
        next
      }
      qr_rank <- qr(design_mat)$rank
      if (qr_rank < ncol(design_mat)) {
        n_not_computed <- n_not_computed + 1L
        results[[length(results) + 1L]] <- c(base_entry, list(
          status = "not_computed",
          reason = "Design matrix is rank-deficient for this contrast.",
          output_path = "",
          coef_index = NULL,
          coef_name = NULL,
          n_genes_tested = 0L
        ))
        next
      }
      if (nrow(design_mat) <= qr_rank) {
        n_not_computed <- n_not_computed + 1L
        results[[length(results) + 1L]] <- c(base_entry, list(
          status = "not_computed",
          reason = sprintf(
            "Insufficient residual degrees of freedom (%d donors, %d parameters).",
            nrow(design_mat), qr_rank
          ),
          output_path = "",
          coef_index = NULL,
          coef_name = NULL,
          n_genes_tested = 0L
        ))
        next
      }

      group_term_idx <- which(design_info$term_labels == "group")
      coef_idx <- which(attr(design_mat, "assign") == group_term_idx)
      if (length(coef_idx) != 1L) {
        n_not_computed <- n_not_computed + 1L
        results[[length(results) + 1L]] <- c(base_entry, list(
          status = "not_computed",
          reason = sprintf(
            "Expected exactly 1 coefficient for 'group' term, found %d.",
            length(coef_idx)
          ),
          output_path = "",
          coef_index = NULL,
          coef_name = NULL,
          n_genes_tested = 0L
        ))
        next
      }
      coef_idx <- as.integer(coef_idx[[1L]])
      coef_name <- colnames(design_mat)[[coef_idx]]

      fname <- paste0("edgeR@", safe_ct, "@", safe_contrast, ".csv")
      out_csv <- file.path(out_dir, fname)
      rel_path <- file.path(out_rel_dir, fname)

      # Audited edgeR-QLF pipeline wrapped in per-contrast tryCatch with atomic CSV write:
      # DGEList -> filterByExpr -> TMM -> estimateDisp -> glmQLFit ->
      # glmQLFTest(coef=<group>) -> topTags(n=Inf) -> atomic write.
      run_res <- tryCatch({
        y <- edgeR::DGEList(counts = agg$pb_all[, sel_donors, drop = FALSE], group = grp)
        keep <- if (length(design_info$cov_cols) == 0L) {
          edgeR::filterByExpr(y, group = grp)
        } else {
          edgeR::filterByExpr(y, design = design_mat)
        }
        if (sum(keep) == 0L) {
          list(ok = FALSE, reason = "No genes passed filterByExpr for this contrast.")
        } else {
          y <- y[keep, , keep.lib.sizes = FALSE]
          y <- edgeR::calcNormFactors(y, method = "TMM")
          y <- edgeR::estimateDisp(y, design_mat)
          fit <- edgeR::glmQLFit(y, design_mat)
          qlf <- edgeR::glmQLFTest(fit, coef = coef_idx)
          tt <- as.data.frame(edgeR::topTags(qlf, n = Inf)$table)
          tt$gene <- rownames(tt)

          req_cols <- c("gene", "logFC", "logCPM", "F", "PValue", "FDR")
          missing_cols <- setdiff(req_cols, colnames(tt))
          if (length(missing_cols) > 0L) {
            stop(sprintf(
              "edgeR::topTags output missing expected column(s): %s",
              paste(missing_cols, collapse = ", ")
            ))
          }
          out_df <- tt[, req_cols, drop = FALSE]
          .smartcyto_pb_write_table_atomic(out_df, out_csv)
          list(ok = TRUE, out_df = out_df)
        }
      }, error = function(e) {
        list(ok = FALSE, reason = conditionMessage(e))
      })

      if (!isTRUE(run_res$ok)) {
        n_not_computed <- n_not_computed + 1L
        results[[length(results) + 1L]] <- c(base_entry, list(
          status = "not_computed",
          reason = run_res$reason,
          output_path = "",
          coef_index = NULL,
          coef_name = NULL,
          n_genes_tested = 0L
        ))
        next
      }

      out_df <- run_res$out_df
      output_paths <- c(output_paths, rel_path)
      n_computed <- n_computed + 1L

      sig_mask <- !is.na(out_df$FDR) & out_df$FDR < padj
      if (lfc > 0) {
        sig_mask <- sig_mask & !is.na(out_df$logFC) & abs(out_df$logFC) > lfc
      }
      n_sig <- as.integer(sum(sig_mask))
      n_up <- as.integer(sum(sig_mask & !is.na(out_df$logFC) & out_df$logFC > 0))
      n_down <- as.integer(sum(sig_mask & !is.na(out_df$logFC) & out_df$logFC < 0))

      ord <- order(out_df$FDR, -abs(out_df$logFC))
      n_top <- min(10L, nrow(out_df))
      top_idx <- if (n_top > 0L) ord[seq_len(n_top)] else integer(0)
      top_genes <- if (n_top > 0L) as.list(as.character(out_df$gene[top_idx])) else list()
      top_stats <- lapply(top_idx, function(i) {
        list(
          gene = as.character(out_df$gene[[i]]),
          logFC = .smartcyto_pb_clean_num(out_df$logFC[[i]]),
          logCPM = .smartcyto_pb_clean_num(out_df$logCPM[[i]]),
          F = .smartcyto_pb_clean_num(out_df$F[[i]]),
          PValue = .smartcyto_pb_clean_num(out_df$PValue[[i]]),
          FDR = .smartcyto_pb_clean_num(out_df$FDR[[i]])
        )
      })

      results[[length(results) + 1L]] <- c(base_entry, list(
        status = "done",
        output_path = rel_path,
        coef_index = coef_idx,
        coef_name = coef_name,
        n_genes_tested = as.integer(nrow(out_df)),
        padj = padj,
        lfc = lfc,
        n_sig_fdr = n_sig,
        n_up = n_up,
        n_down = n_down,
        top_genes = top_genes,
        top_stats = top_stats
      ))
    }
  }

  top_reason <- NULL
  if (n_computed == 0L) {
    uniq_reasons <- unique(vapply(results, function(r) {
      if (!is.null(r$reason) && nzchar(as.character(r$reason))) as.character(r$reason) else ""
    }, character(1)))
    uniq_reasons <- uniq_reasons[nzchar(uniq_reasons)]
    top_reason <- if (length(uniq_reasons) > 0L) {
      paste0("No contrasts computed: ", paste(uniq_reasons, collapse = "; "))
    } else {
      "No contrasts were computed."
    }
  }

  list(
    computed = n_computed > 0L,
    reason = top_reason,
    test = test,
    missing_packages = list(),
    edgeR_version = as.character(utils::packageVersion("edgeR")),
    design = design_info$design_str,
    covariates = as.list(design_info$cov_cols),
    min_cells = if (is.null(min_cells)) NULL else as.integer(min_cells),
    output_dir = out_rel_dir,
    n_contrasts_requested = as.integer(length(results)),
    n_contrasts_computed = as.integer(n_computed),
    n_contrasts_not_computed = as.integer(n_not_computed),
    output_paths = as.list(output_paths),
    results = results
  )
}
