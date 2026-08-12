# Per-sample QC summary for a loaded Seurat object.
#
# Loaded into the R daemon's .GlobalEnv via `source()` (see the run_qc_report
# MCP tool in main.py). The daemon's `r:` protocol passes the in-memory
# `seurat_obj` directly, so no serialization of the object happens.
#
# Returns a plain JSON-serializable list (no plot objects — the daemon's plot
# fallback would print() a garbage plot on mixed returns).

smartcyto_qc_report <- function(object, group_by = "Sample",
                                min_features = 200, min_counts = 500,
                                max_percent_mt = 20, mt_pattern = "^MT-") {
    md <- object@meta.data

    # Compute percent.mt if absent (e.g. when LoadSeuratAndPerformQC was
    # called without it).
    if (!"percent.mt" %in% colnames(md)) {
        md$percent.mt <- Seurat::PercentageFeatureSet(object, pattern = mt_pattern)
    }

    if (!group_by %in% colnames(md)) {
        group <- rep("All", nrow(md))
    } else {
        group <- as.character(md[[group_by]])
    }

    metrics <- c("nCount_RNA", "nFeature_RNA", "percent.mt")
    thresholds <- list(
        min_features = min_features,
        min_counts = min_counts,
        max_percent_mt = max_percent_mt
    )

    stat_cols <- function(sub, col) {
        vals <- sub[[col]]
        if (length(vals) == 0) return(NULL)
        c(round(median(vals), 1), round(mean(vals), 1))
    }

    summary <- lapply(sort(unique(group)), function(g) {
        idx <- group == g
        sub <- md[idx, , drop = FALSE]
        n_cells <- nrow(sub)

        passing <- rep(TRUE, n_cells)
        if ("nCount_RNA" %in% colnames(sub)) {
            passing <- passing & sub$nCount_RNA >= min_counts
        }
        if ("nFeature_RNA" %in% colnames(sub)) {
            passing <- passing & sub$nFeature_RNA >= min_features
        }
        if ("percent.mt" %in% colnames(sub)) {
            passing <- passing & sub$percent.mt <= max_percent_mt
        }
        n_passing <- sum(passing)

        out <- list(
            group = g,
            n_cells = n_cells,
            n_passing = n_passing
        )
        out$pass_rate <- if (n_cells > 0) round(n_passing / n_cells, 4) else 0
        for (col in metrics) {
            if (col %in% colnames(sub)) {
                st <- stat_cols(sub, col)
                out[[paste0("median_", col)]] <- st[1]
                out[[paste0("mean_", col)]] <- st[2]
            }
        }
        out
    })

    list(
        group_by = group_by,
        thresholds = thresholds,
        summary = summary
    )
}
