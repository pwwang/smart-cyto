# Result-producing analysis for the session's Seurat object, plus metadata
# mutation.
#
#   smartcyto_mutate_meta()  MutateSeuratMeta — add/recode/derive metadata
#                            columns; modifies the object (autosaved)
#   smartcyto_de()           RunSeuratDEAnalysis — marker (group_by) or
#                            contrast (ident_1/ident_2) mode
#   smartcyto_enrichment()   RunEnrichment — enrichment over a gene list
#
# The analyses never change the object: each returns a table, written under
# <workdir> and summarised back to the tool, so the agent sees a few numbers
# and the artifact panel has the full table. They still record themselves in
# `commands` (a stage analysis DID run), appending to the resident
# `seurat_obj` — which the analyses leave untouched on disk.
#
# smartcyto_mutate_meta keeps the object as the session's in-memory
# `seurat_obj` and overwrites the common `seurat_object.qs2` file (see
# seurat_persist.R). It must not change the cells — a mutation that changes
# the number of rows in meta.data is refused rather than saved.
#
# Requires seurat_persist.R to be sourced in the same setup (it is, by every
# tool that sources this file).

# The daemon parses JSON with simplifyVector = FALSE, so every JSON array
# arrives as a list of leaves: "Group == 'x'" is a 1-element list, and
# c(1, 2) a 2-element one. Collapse the leaves into one expression string.
smartcyto_expr_text <- function(value) {
  while (is.list(value)) {
    value <- unlist(value, recursive = TRUE, use.names = FALSE)
  }
  if (length(value) == 0L) stop("empty R expression")
  paste(as.character(value), collapse = "")
}

# One parsed expression — parse_expr() already returns exactly one; indexing
# it with [[1]] would return a call's first element (a symbol) instead.
smartcyto_parse <- function(value) {
  rlang::parse_expr(smartcyto_expr_text(value))
}

# The tool's named arguments arrive as plain values: strings stay strings
# (`group_by`, `ident_1`, `ident_2`, `subset`), numbers stay numbers
# (`min.pct`). The wrapped functions decide what is an expression —
# RunSeuratDEAnalysis parses `subset` itself. Never parse these here.
smartcyto_analysis_args <- function(...) list(...)

# One DE table row as a named list: the fields the summary exposes. Columns
# the table lacks are omitted, and NA/NaN/infinite values serialise as null
# (jsonlite's `na = "null"`; NaN must be turned into NA explicitly).
smartcyto_de_row <- function(row) {
  out <- list()
  if ("gene" %in% colnames(row)) {
    out$gene <- as.character(row[["gene"]])
  }
  for (col in c("avg_log2FC", "p_val", "p_val_adj", "pct.1", "pct.2")) {
    if (!col %in% colnames(row)) next
    value <- as.numeric(row[[col]])
    out[[col]] <- if (is.nan(value) || is.infinite(value)) {
      NA_real_
    } else {
      signif(value, 4)
    }
  }
  out
}

# Exact DE threshold counts for a DE table slice (handles NA/NaN/Inf and
# 0-row tables cleanly). `n_sig_fdr05` counts finite `p_val_adj < 0.05`;
# up/down require finite non-zero `avg_log2FC`.
.smartcyto_de_threshold_counts <- function(df) {
  n_rows <- as.integer(nrow(df))
  if (n_rows == 0L) {
    return(list(
      n_rows = 0L,
      n_sig_fdr05 = 0L,
      n_up_fdr05 = 0L,
      n_down_fdr05 = 0L,
      n_sig_fdr05_lfc05 = 0L,
      n_up_fdr05_lfc05 = 0L,
      n_down_fdr05_lfc05 = 0L
    ))
  }
  padj <- if ("p_val_adj" %in% colnames(df)) {
    suppressWarnings(as.numeric(df[["p_val_adj"]]))
  } else {
    rep(NA_real_, n_rows)
  }
  lfc <- if ("avg_log2FC" %in% colnames(df)) {
    suppressWarnings(as.numeric(df[["avg_log2FC"]]))
  } else {
    rep(NA_real_, n_rows)
  }
  valid_p <- !is.na(padj) & is.finite(padj)
  valid_lfc <- !is.na(lfc) & is.finite(lfc)
  sig05 <- valid_p & (padj < 0.05)
  sig05_lfc05 <- sig05 & valid_lfc & (abs(lfc) > 0.5)
  list(
    n_rows = n_rows,
    n_sig_fdr05 = as.integer(sum(sig05)),
    n_up_fdr05 = as.integer(sum(sig05 & valid_lfc & (lfc > 0))),
    n_down_fdr05 = as.integer(sum(sig05 & valid_lfc & (lfc < 0))),
    n_sig_fdr05_lfc05 = as.integer(sum(sig05_lfc05)),
    n_up_fdr05_lfc05 = as.integer(sum(sig05_lfc05 & (lfc > 0))),
    n_down_fdr05_lfc05 = as.integer(sum(sig05_lfc05 & (lfc < 0)))
  )
}

# A compact summary of a DE/marker table: rows, threshold counts (overall and
# per group), the group values and the top genes per group (by adjusted
# p-value, then descending log2 fold change). `top_stats` is the same rows with
# their statistics, index-aligned to `top_genes`, so the agent can report
# significance and fold changes.
smartcyto_summarise_de <- function(de, group_by, out_csv, selected = NULL) {
  has_group <- group_by %in% colnames(de)
  grp_vals <- if (has_group) as.character(de[[group_by]]) else character(0)
  groups <- if (has_group) {
    sort(unique(grp_vals[!is.na(grp_vals)]))
  } else {
    character(0)
  }
  overall_counts <- .smartcyto_de_threshold_counts(de)
  per_group_counts <- stats::setNames(list(), character(0))
  top <- list()
  top_stats <- list()
  for (g in groups) {
    sub <- de[!is.na(grp_vals) & grp_vals == g, , drop = FALSE]
    if (nrow(sub) == 0L) next
    per_group_counts[[g]] <- .smartcyto_de_threshold_counts(sub)
    p_vals <- if ("p_val" %in% colnames(sub)) sub$p_val else rep(NA_real_, nrow(sub))
    skip <- ifelse(is.na(sub$p_val_adj), p_vals, sub$p_val_adj)
    # "Top markers" are up-regulated: a cluster's negative-log2FC genes are
    # other groups' markers and must not head its label prompt.
    up <- !is.na(sub$avg_log2FC) & sub$avg_log2FC > 0
    if (any(up)) {
      sub <- sub[up, , drop = FALSE]
      skip <- skip[up]
    }
    sub <- sub[order(skip, -sub$avg_log2FC), , drop = FALSE]
    n <- min(10L, nrow(sub))
    top[[g]] <- as.list(sub$gene[seq_len(n)])
    top_stats[[g]] <- lapply(seq_len(n), function(i) {
      smartcyto_de_row(sub[i, , drop = FALSE])
    })
  }
  list(
    group_by = group_by,
    groups = as.list(groups),
    n_rows = nrow(de),
    n_sig_fdr05 = overall_counts$n_sig_fdr05,
    n_up_fdr05 = overall_counts$n_up_fdr05,
    n_down_fdr05 = overall_counts$n_down_fdr05,
    n_sig_fdr05_lfc05 = overall_counts$n_sig_fdr05_lfc05,
    n_up_fdr05_lfc05 = overall_counts$n_up_fdr05_lfc05,
    n_down_fdr05_lfc05 = overall_counts$n_down_fdr05_lfc05,
    per_group_counts = per_group_counts,
    top_genes = top,
    top_stats = top_stats,
    de_head = lapply(seq_len(min(5L, nrow(de))), function(i) {
      smartcyto_de_row(de[i, , drop = FALSE])
    }),
    output_path = out_csv,
    # The single group's rows, when one was selected (the enrichment list).
    gene_list_path = if (is.null(selected)) {
      ""
    } else {
      file.path(dirname(out_csv), paste0(selected[[group_by]][[1]], ".csv"))
    },
    commands = smartcyto_commands()
  )
}

# Mutate the object's metadata. `mutaters` is a JSON array of
# [column, R expression] pairs — a JSON object keyed by column names does
# not survive jsonlite's unboxing — or the `...` object's keys. Applied by
# biopipen.utils::MutateSeuratMeta, so a mutater named `x:ident` also sets
# `x` as the new identity column. Its values are expression *text*:
# MutateSeuratMeta parses them itself, and as.character() of a call would
# come back as a vector of pieces, not the expression.
smartcyto_mutate_meta <- function(object, qs2_file, mutaters = list(), ...) {
  mutaters <- c(
    setNames(
      lapply(mutaters, function(pair) smartcyto_expr_text(unlist(pair[[2]]))),
      vapply(mutaters, function(pair) unlist(pair[[1]]), character(1))
    ),
    lapply(smartcyto_analysis_args(...), smartcyto_parse)
  )
  if (length(mutaters) == 0L) {
    stop("No mutaters given — nothing to mutate.")
  }

  n_before <- nrow(object@meta.data)
  cols_before <- colnames(object@meta.data)
  meta_before <- object@meta.data

  object <- biopipen.utils::MutateSeuratMeta(object, mutaters)

  # A metadata mutation must never change the cells — a subsetting or
  # row-dropping expression is refused before anything is saved.
  if (nrow(object@meta.data) != n_before) {
    stop(
      "The mutation changed the number of cells (", n_before, " -> ",
      nrow(object@meta.data), "). A metadata mutation must not add, drop ",
      "or reorder cells. Mutaters:\n  ",
      paste(unlist(mutaters), collapse = "\n  ")
    )
  }

  object <- biopipen.utils::AddSeuratCommand(
    object, "MutateSeuratMeta", params = list(impl = "smartcyto_mutate_meta")
  )
  assign("seurat_obj", object, envir = .GlobalEnv)
  smartcyto_save_seurat(qs2_file, stage = "modified")

  cols_after <- colnames(object@meta.data)
  # Only the common columns whose values actually differ.
  changed <- intersect(cols_after, cols_before)
  changed <- changed[!vapply(
    changed,
    function(col) identical(meta_before[[col]], object@meta.data[[col]]),
    logical(1)
  )]
  affected <- intersect(names(mutaters), cols_after)
  # The affected columns' values, so the caller can check the result (types,
  # levels, counts) while it is still a message.
  values <- lapply(affected, function(col) {
    values <- as.character(object@meta.data[[col]])
    counts <- table(values[!is.na(values)])
    paste0(names(counts), ":", as.integer(counts), collapse = ", ")
  })
  names(values) <- affected
  list(
    n_cells = ncol(object),
    columns_added = as.list(setdiff(cols_after, cols_before)),
    columns_changed = as.list(changed),
    columns_removed = as.list(setdiff(cols_before, cols_after)),
    values = values,
    active_idents = unique(as.character(SeuratObject::Idents(object))),
    commands = smartcyto_commands()
  )
}

# Differential expression: markers (no ident_1 — one gene set per group of
# `group_by`) or a two-group contrast (ident_1 vs ident_2). Writes the
# function's own table to `out_csv` (one row per gene, grouped by `group_by`)
# and, with `selection`, also `selection.csv` in the same directory — that
# group's rows only, which is the gene list an enrichment test runs on.
smartcyto_de <- function(object, qs2_file, out_csv, selection = NULL, ...) {
  args <- smartcyto_analysis_args(...)
  if (length(args) == 0L) {
    stop("No DE arguments given — `group_by` is required.")
  }
  if ("cache" %in% names(args)) {
    args[["cache"]] <- NULL
  }
  if (!is.null(args[["ident_2"]]) && is.null(args[["ident_1"]])) {
    stop("`ident_1` is required when `ident_2` is given.")
  }
  group_by <- args[["group_by"]]

  dir.create(dirname(out_csv), recursive = TRUE, showWarnings = FALSE)
  de <- as.data.frame(do.call(
    biopipen.utils::RunSeuratDEAnalysis,
    c(list(object = object, cache = dirname(out_csv)), args)
  ))
  # write.table, not write.csv: base write.csv has no columnnames argument.
  utils::write.table(
    de, out_csv, sep = ",", row.names = FALSE, col.names = TRUE, quote = TRUE
  )

  selected <- NULL
  if (!is.null(selection)) {
    selected <- de[as.character(de[[group_by]]) == selection, , drop = FALSE]
    if (nrow(selected) == 0L) {
      stop(
        "'", selection, "' is not a group of '", group_by, "'. Groups: ",
        paste(sort(unique(as.character(de[[group_by]]))), collapse = ", ")
      )
    }
    selected_csv <- file.path(
      dirname(out_csv), paste0(selection, ".csv")
    )
    utils::write.table(
      selected, selected_csv, sep = ",", row.names = FALSE, col.names = TRUE,
      quote = TRUE
    )
  }

  params <- args
  params$cache <- dirname(out_csv)
  assign(
    "seurat_obj",
    biopipen.utils::AddSeuratCommand(seurat_obj, "RunSeuratDEAnalysis",
                                     params = params),
    envir = .GlobalEnv
  )
  smartcyto_summarise_de(de, args$group_by, out_csv, selected)
}

# Enrichment over `userlist` against the gene sets in `dbs` (an object of
# term -> genes, or a list of such objects) through biopipen's RunEnrichment
# (enrichit's EnrichIt). biopipen ships no gene sets, so `dbs` is required.
smartcyto_enrichment <- function(object, qs2_file, out_csv, ...) {
  args <- smartcyto_analysis_args(...)
  if (is.null(args[["userlist"]]) || length(args[["userlist"]]) == 0L) {
    return(list(
      n_results = 0L,
      databases = list(),
      top = list(),
      output_path = "",
      message = paste(
        "The gene list is empty (no genes matched the userlist selection)."
      ),
      commands = smartcyto_commands()
    ))
  }
  if (is.null(args[["dbs"]]) || length(args[["dbs"]]) == 0L) {
    stop(
      "`dbs` (the gene sets) is required — biopipen.utils ships none. ",
      "Pass each gene set as an object of term -> genes."
    )
  }

  enrichment <- as.data.frame(do.call(biopipen.utils::RunEnrichment, args))
  dir.create(dirname(out_csv), recursive = TRUE, showWarnings = FALSE)
  utils::write.table(
    enrichment, out_csv, sep = ",", row.names = FALSE, col.names = TRUE,
    quote = TRUE
  )
  assign(
    "seurat_obj",
    biopipen.utils::AddSeuratCommand(seurat_obj, "RunEnrichment",
                                     params = args),
    envir = .GlobalEnv
  )

  n <- min(10L, nrow(enrichment))
  top_cols <- intersect(
    c("Database", "Term", "ID", "Description", "Overlap", "GeneRatio",
      "Count", "P.value", "Adjusted.P.value", "pvalue", "p.adjust", "Rank"),
    colnames(enrichment)
  )
  list(
    n_results = nrow(enrichment),
    databases = as.list(if (nrow(enrichment) > 0L) {
      sort(unique(as.character(enrichment$Database)))
    } else {
      character(0)
    }),
    top = lapply(seq_len(n), function(i) {
      enrichment[i, top_cols, drop = FALSE]
    }),
    output_path = out_csv,
    commands = smartcyto_commands()
  )
}
