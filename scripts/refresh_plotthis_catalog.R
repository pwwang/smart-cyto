# Refresh the plotthis function parameter lists from the installed R package.

# Usage:
#     Rscript scripts/refresh_plotthis_catalog.R

library(plotthis)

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
    stop("Failed to determine the path of the script. Please run with `Rscript scripts/refresh_plotthis_catalog.R`")
}

AGENT_DIR <- file.path(dirname(dirname(script_path)), "agent")
PLOTTHIS_DIR <- file.path(AGENT_DIR, "src", "mcp_server", "plotthis")

funcs <- ls("package:plotthis")

skip <- c(
    "dim_example", "enrich_example", "enrich_multidb_example",
    "gsea_example", "palette_list", "words_excluded",
    "element_textbox", "palette_this", "show_palettes",
    "theme_blank", "theme_box", "theme_this",
    # Plots won't be used for sample table visualization
    "ClusterTreePlot",
    "DimPlot", "EnrichMap", "EnrichNetwork", "FeatureDimPlot",
    "GSEAPlot", "GSEASummaryPlot", "ManhattanPlot", "Network",
    "RarefactionPlot", "ROCCurve", "SpatImagePlot", "SpatMasksPlot",
    "SpatPointsPlot", "SpatShapesPlot", "VelocityPlot", "VolcanoPlot",
    "WordCloudPlot"
)
plot_funcs <- setdiff(funcs, skip)

extract_section <- function(rd, tag) {
    # Rd_tag is stored per node, not globally
    tags <- vapply(rd, function(x) {
        attr(x, "Rd_tag", exact = TRUE)
    }, character(1))

    idx <- which(tags == tag)

    if (length(idx) == 0) return(NULL)

    # concatenate content inside the section
    paste(unlist(rd[idx]), collapse = "")
}

func_descr <- list()
for (f in sort(plot_funcs)) {
    cat(paste0("Processing ", f, " ...\n"))
    rd <- utils:::.getHelpFile(help(f))
    func_descr[[f]] <- trimws(extract_section(rd, "\\description"))
    func_file <- file.path(PLOTTHIS_DIR, paste0(f, ".md"))
    fcon <- file(func_file, "w")
    rdtxt <- capture.output(tools::Rd2txt(rd))
    rdtxt <- gsub("_\b", "", rdtxt, fixed = TRUE)
    writeLines(rdtxt, fcon)
    close(fcon)
}

# Remove stale docs for functions no longer in the catalog
stale <- setdiff(
    list.files(PLOTTHIS_DIR, pattern = "\\.md$"),
    paste0(names(func_descr), ".md")
)
if (length(stale)) {
    unlink(file.path(PLOTTHIS_DIR, stale))
    cat(sprintf("Removed %d stale doc(s): %s\n", length(stale), paste(stale, collapse = ", ")))
}

con <- file(file.path(PLOTTHIS_DIR, "functions.json"), "w")
writeLines(jsonlite::toJSON(func_descr, auto_unbox = TRUE, pretty = TRUE), con)
close(con)
cat(sprintf("\nDiscovered %d functions\n", length(func_descr)))
