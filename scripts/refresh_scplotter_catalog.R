# Refresh the scplotter function parameter lists from the installed R package.
#
# scplotter is an R package for scRNA-seq data visualization that works with
# Seurat objects. Unlike plotthis (general-purpose plotting from sample tables),
# scplotter is designed for single-cell-specific plots: UMAP/tSNE embeddings,
# feature expression, violin plots, dot plots, heatmaps, etc.
#
# Usage:
#     Rscript scripts/refresh_scplotter_catalog.R

library(scplotter)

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
    stop("Failed to determine the path of the script. Please run with `Rscript scripts/refresh_scplotter_catalog.R`")
}

AGENT_DIR <- file.path(dirname(dirname(script_path)), "agent")
SCPLOTTER_DIR <- file.path(AGENT_DIR, "src", "mcp_server", "scplotter")

# All exported scplotter functions are scRNA-seq visualization functions.
# Unlike plotthis (where we skip non-relevant functions), scplotter is
# purpose-built for single-cell data — every function is relevant.
funcs <- ls("package:scplotter")

# Skip non-function objects (data, constants, etc.) that may be exported
skip <- c()
for (f in funcs) {
    obj <- tryCatch(get(f, mode = "function"), error = function(e) NULL)
    if (is.null(obj)) skip <- c(skip, f)
}

# Exclude categories not relevant to scRNA-seq analysis:
# - Clonal*Plot: clonal expansion / TCR-BCR repertoire (not scRNA-seq)
# - eq/ge/gt/le/lt: internal comparison helpers, not plotting functions
# - Spat*Plot: spatial transcriptomics plots
for (f in funcs) {
    if (grepl("^Clonal.*Plot$", f)) skip <- c(skip, f)
    if (grepl("^(eq|ge|gt|le|lt|ne|sel|shared|top|uniq)$", f)) skip <- c(skip, f)
    if (grepl("^(and|or)$", f)) skip <- c(skip, f)
    if (grepl("^Spat.*Plot$", f)) skip <- c(skip, f)
}
skip <- unique(skip)

plot_funcs <- setdiff(funcs, skip)

if (length(plot_funcs) == 0) {
    stop("No scplotter functions found. Is scplotter installed?")
}

extract_section <- function(rd, tag) {
    tags <- vapply(rd, function(x) {
        attr(x, "Rd_tag", exact = TRUE)
    }, character(1))

    idx <- which(tags == tag)
    if (length(idx) == 0) return(NULL)
    paste(unlist(rd[idx]), collapse = "")
}

dir.create(SCPLOTTER_DIR, showWarnings = FALSE, recursive = TRUE)

func_descr <- list()
for (f in sort(plot_funcs)) {
    cat(paste0("Processing ", f, " ...\n"))
    rd <- tryCatch(
        utils:::.getHelpFile(help(f)),
        error = function(e) NULL
    )
    if (is.null(rd)) {
        cat(paste0("  Skipping ", f, " (no help found)\n"))
        next
    }

    desc <- extract_section(rd, "\\description")
    if (is.null(desc) || nchar(trimws(desc)) == 0) {
        cat(paste0("  Skipping ", f, " (no description)\n"))
        next
    }
    func_descr[[f]] <- trimws(desc)

    func_file <- file.path(SCPLOTTER_DIR, paste0(f, ".md"))
    fcon <- file(func_file, "w")
    rdtxt <- capture.output(tools::Rd2txt(rd))
    rdtxt <- gsub("_\b", "", rdtxt, fixed = TRUE)
    writeLines(rdtxt, fcon)
    close(fcon)
}

con <- file(file.path(SCPLOTTER_DIR, "functions.json"), "w")
writeLines(jsonlite::toJSON(func_descr, auto_unbox = TRUE, pretty = TRUE), con)
close(con)
cat(sprintf("\nDiscovered %d scplotter functions\n", length(func_descr)))
