# General-purpose R evaluation for the run_r_code MCP tool.
#
# This is the escape hatch for analyses no catalog function covers (e.g.
# summarising a metadata column). It is a GUARD, NOT A SANDBOX: the denylist
# below is best-effort and catches accidents and obvious escapes, not a
# determined one. `eval(parse(...))` in .GlobalEnv can reach anything the R
# process can — treat the switch (SC_ALLOW_R_CODE) as the real control.
#
# Source this file in the setup of the run_r_code tool, alongside
# seurat_persist.R (the same pattern as the other Seurat tools).

# Denied patterns, as PCRE regexes. The `\b` before a name keeps an
# innocuous suffix from matching (e.g. `seq(` for "q(", `curl(` for "url(").
smartcyto_run_code_denylist <- c(
  "system("            = "\\bsystem\\s*\\(",
  "system2("           = "\\bsystem2\\s*\\(",
  "shell("             = "\\bshell\\s*\\(",
  "pipe("              = "\\bpipe\\s*\\(",
  "download.file("     = "\\bdownload\\.file\\s*\\(",
  "url("               = "\\burl\\s*\\(",
  "socketConnection("  = "\\bsocketConnection\\s*\\(",
  "install.packages("  = "\\binstall\\.packages\\s*\\(",
  "dyn.load("          = "\\bdyn\\.load\\s*\\(",
  "quit("              = "\\bquit\\s*\\(",
  "q("                 = "\\bq\\s*\\(",
  "setwd("             = "\\bsetwd\\s*\\(",
  "unlink("            = "\\bunlink\\s*\\(",
  "file.remove("       = "\\bfile\\.remove\\s*\\(",
  "file.rename("       = "\\bfile\\.rename\\s*\\(",
  "writeLines("        = "\\bwriteLines\\s*\\(",
  "write.csv("         = "\\bwrite\\.csv\\s*\\(",
  "write.table("       = "\\bwrite\\.table\\s*\\(",
  "saveRDS("           = "\\bsaveRDS\\s*\\(",
  "fwrite("            = "\\bfwrite\\s*\\(",
  "write_*(file)"      = "\\bwrite_(?:csv|csv2|tsv|delim|excel_csv|excel_csv2|lines|file)\\s*\\(",
  "write.*(file)"      = "\\bwrite\\.(?:csv2|delim|xlsx|ftable)\\s*\\(",
  "write("             = "\\bwrite\\s*\\(",
  "writeBin/writeChar(" = "\\bwrite(?:Bin|Char)\\s*\\(",
  "save("              = "\\bsave(?:\\.image)?\\s*\\(",
  "dump/dput("         = "\\b(?:dump|dput)\\s*\\(",
  "sink("              = "\\bsink\\s*\\(",
  "dir.create/file.*(" = "\\b(?:dir\\.create|file\\.(?:create|copy|symlink|link|append))\\s*\\(",
  "cat(file=)"         = "\\bcat\\s*\\([^)]*\\bfile\\s*=",
  "qsave/qs_save("     = "\\b(?:qsave|qs_save)\\s*\\(",
  "Sys.setenv("        = "\\bSys\\.setenv\\s*\\(",
  "options("           = "\\boptions\\s*\\(",
  "file writes"        = "<<-|\\]\\s*<-",
  ".smartcyto_"        = "\\.smartcyto_",
  "eval(parse("        = "\\beval\\s*\\(\\s*parse\\s*\\(",
  "parse(text="        = "\\bparse\\s*\\(\\s*text\\s*=",
  "backtick"           = "`",
  ":::"                = ":::",
  "Rscript"            = "\\bRscript\\b",
  "source(/ or ~)"     = "\\bsource\\s*\\(\\s*[\"']?\\s*(?:/|~|[A-Za-z]:[\\\\/])"
)

# Return the names of the denied patterns `code` matches (empty when allowed).
smartcyto_run_code_denied <- function(code) {
  hits <- vapply(
    smartcyto_run_code_denylist,
    function(pattern) isTRUE(grepl(pattern, code, perl = TRUE)),
    logical(1L)
  )
  names(smartcyto_run_code_denylist)[hits]
}

# Evaluate `code` in .GlobalEnv and return its value. The session's
# `seurat_obj` lives there, so a snippet can use it directly. A snippet that
# returns a `Seurat` object goes through the daemon's normal capture +
# autosave path (see seurat_persist.R) — nothing is special-cased here.
#
# Raises on a denied pattern or a snippet error; the daemon turns either into
# a call error. Every outcome is appended to the daemon's log.
smartcyto_run_code <- function(code) {
  # The daemon logs to {tag}.log next to its SQLite DB; derive the same path
  # seurat_persist.R uses from the session's registered qs2 file.
  log_path <- local({
    qs2_file <- get0(".smartcyto_qs2_file", envir = .GlobalEnv, ifnotfound = NULL)
    if (is.null(qs2_file) || !nzchar(qs2_file)) {
      return(NULL)
    }
    sub("seurat_object(_subset)?\\.qs2$", "seurat_analysis.log", qs2_file)
  })
  audit <- function(outcome) {
    if (is.null(log_path)) {
      return(invisible(NULL))
    }
    snippet <- substr(gsub("[\r\n]+", " ", code), 1L, 200L)
    cat(
      sprintf("[run_r_code] %s | %s\n", outcome, snippet),
      file = log_path,
      append = TRUE
    )
    invisible(NULL)
  }

  # Re-checked here so a caller that bypasses the Python tool (or reaches the
  # daemon directly) still gets the check — defense in depth.
  denied <- smartcyto_run_code_denied(code)
  if (length(denied) > 0L) {
    audit(sprintf("DENIED (%s)", denied[[1L]]))
    stop(sprintf(
      "run_r_code guard: the snippet matches the denied pattern '%s' and was not executed.",
      denied[[1L]]
    ))
  }

  # Capture stdout so cat()/print() snippets (whose value is NULL) still return
  # their text. A non-NULL value is left untouched for normal JSON serialization.
  captured <- NULL
  result <- tryCatch(
    {
      output <- capture.output(
        value <- eval(parse(text = code), envir = .GlobalEnv)
      )
      captured <- output
      value
    },
    error = function(e) {
      audit(paste0("ERROR: ", conditionMessage(e)))
      stop(e)
    }
  )
  if (is.null(result) && length(captured) > 0L) {
    text <- paste(captured, collapse = "\n")
    if (nzchar(text)) {
      audit("OK")
      return(text)
    }
  }
  audit("OK")
  result
}
