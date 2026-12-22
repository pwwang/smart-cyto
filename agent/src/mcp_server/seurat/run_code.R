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
  "write.*(file)"      = "\\bwrite\\.(?:csv2|delim|xlsx2?|ftable)\\s*\\(",
  "write("             = "\\bwrite\\s*\\(",
  "writeBin/writeChar(" = "\\bwrite(?:Bin|Char)\\s*\\(",
  "save("              = "\\bsave(?:\\.image)?\\s*\\(",
  "dump/dput("         = "\\b(?:dump|dput)\\s*\\(",
  "sink("              = "\\bsink\\s*\\(",
  "dir.create/file.*(" = "\\b(?:dir\\.create|file\\.(?:create|copy|symlink|link|append))\\s*\\(",
  # The regex handles shallow nesting and quoted strings; smartcyto_code_has_cat_file_write
  # is the authoritative quote-aware balanced scanner for this entry.
  "cat(file=)"         = "\\bcat\\s*\\((?:(?:[^()\"']|\"(?:[^\"\\\\]|\\\\.)*\"|'(?:[^'\\\\]|\\\\.)*')|\\((?:(?:[^()\"']|\"(?:[^\"\\\\]|\\\\.)*\"|'(?:[^'\\\\]|\\\\.)*')|\\((?:(?:[^()\"']|\"(?:[^\"\\\\]|\\\\.)*\"|'(?:[^'\\\\]|\\\\.)*')|\\((?:(?:[^()\"']|\"(?:[^\"\\\\]|\\\\.)*\"|'(?:[^'\\\\]|\\\\.)*')|\\((?:[^()\"']|\"(?:[^\"\\\\]|\\\\.)*\"|'(?:[^'\\\\]|\\\\.)*')*\\))*\\))*\\))*\\))*\\bfile\\s*=(?!=)",
  "capture.output("    = "\\bcapture\\.output\\s*\\(",
  "write_rds("         = "\\bwrite_rds\\s*\\(",
  "write_xlsx("        = "\\bwrite_xlsx\\s*\\(",
  "ggsave("            = "\\bggsave\\s*\\(",
  "graphics device("   = "\\b(?:pdf|png|jpe?g|tiff|bmp|svg|dev\\.print)\\s*\\(",
  "savehistory("       = "\\bsavehistory\\s*\\(",
  "write_feather("     = "\\bwrite_feather\\s*\\(",
  "write_parquet("     = "\\bwrite_parquet\\s*\\(",
  "file("              = "\\bfile\\s*\\(",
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

# Quote-aware, balanced scan for `cat(..., file = ...)` at any paren depth.
# Tracks string literals/escapes and comments so parentheses or `file=` inside
# strings neither hide a real argument nor create a false positive.
smartcyto_skip_r_string <- function(chars, i) {
  quote <- chars[[i]]
  n <- length(chars)
  i <- i + 1L
  while (i <= n) {
    ch <- chars[[i]]
    if (ch == "\\") {
      i <- i + 2L
      next
    }
    if (ch == quote) {
      return(i + 1L)
    }
    i <- i + 1L
  }
  n + 1L
}

smartcyto_is_ws_char <- function(ch) {
  ch %in% c(" ", "\t", "\n", "\r", "\f", "\v")
}

smartcyto_is_ident_char <- function(ch) {
  grepl("^[A-Za-z0-9._]$", ch, perl = TRUE)
}

smartcyto_cat_args_have_file <- function(chars, i) {
  n <- length(chars)
  depth <- 1L
  while (i <= n) {
    ch <- chars[[i]]
    if (ch %in% c("\"", "'", "`")) {
      i <- smartcyto_skip_r_string(chars, i)
      next
    }
    if (ch == "#") {
      j <- which(chars[seq.int(i, n)] == "\n")
      if (length(j) == 0L) {
        return(FALSE)
      }
      i <- i + j[[1L]]
      next
    }
    if (ch == "(") {
      depth <- depth + 1L
      i <- i + 1L
      next
    }
    if (ch == ")") {
      depth <- depth - 1L
      i <- i + 1L
      if (depth == 0L) {
        return(FALSE)
      }
      next
    }
    if (depth == 1L && ch == "f" && i + 3L <= n &&
        paste0(chars[i:(i + 3L)], collapse = "") == "file" &&
        (i == 1L || !smartcyto_is_ident_char(chars[[i - 1L]])) &&
        (i + 4L > n || !smartcyto_is_ident_char(chars[[i + 4L]]))) {
      j <- i + 4L
      while (j <= n && smartcyto_is_ws_char(chars[[j]])) {
        j <- j + 1L
      }
      if (j <= n && chars[[j]] == "=" &&
          (j + 1L > n || chars[[j + 1L]] != "=")) {
        return(TRUE)
      }
    }
    i <- i + 1L
  }
  FALSE
}

smartcyto_code_has_cat_file_write <- function(code) {
  if (!grepl("\\bcat\\s*\\(", code, perl = TRUE)) {
    return(FALSE)
  }
  chars <- strsplit(code, "", fixed = TRUE)[[1L]]
  n <- length(chars)
  if (length(chars) == 0L) {
    return(FALSE)
  }
  i <- 1L
  while (i <= n) {
    ch <- chars[[i]]
    if (ch %in% c("\"", "'", "`")) {
      i <- smartcyto_skip_r_string(chars, i)
      next
    }
    if (ch == "#") {
      j <- which(chars[seq.int(i, n)] == "\n")
      if (length(j) == 0L) {
        return(FALSE)
      }
      i <- i + j[[1L]]
      next
    }
    if (ch == "c" && i + 2L <= n &&
        paste0(chars[i:(i + 2L)], collapse = "") == "cat" &&
        (i == 1L || !smartcyto_is_ident_char(chars[[i - 1L]]))) {
      j <- i + 3L
      while (j <= n && smartcyto_is_ws_char(chars[[j]])) {
        j <- j + 1L
      }
      if (j <= n && chars[[j]] == "(" &&
          smartcyto_cat_args_have_file(chars, j + 1L)) {
        return(TRUE)
      }
    }
    i <- i + 1L
  }
  FALSE
}

# Denied names that are file writers — used to tailor the recheck hint.
smartcyto_run_code_file_write_guards <- c(
  "unlink(",
  "file.remove(",
  "file.rename(",
  "writeLines(",
  "write.csv(",
  "write.table(",
  "saveRDS(",
  "fwrite(",
  "write_*(file)",
  "write.*(file)",
  "write(",
  "writeBin/writeChar(",
  "save(",
  "dump/dput(",
  "sink(",
  "dir.create/file.*(",
  "cat(file=)",
  "capture.output(",
  "write_rds(",
  "write_xlsx(",
  "ggsave(",
  "graphics device(",
  "savehistory(",
  "write_feather(",
  "write_parquet(",
  "file(",
  "qsave/qs_save("
)

# Return the names of the denied patterns `code` matches (empty when allowed).
smartcyto_run_code_denied <- function(code) {
  hits <- vapply(
    seq_along(smartcyto_run_code_denylist),
    function(idx) {
      name <- names(smartcyto_run_code_denylist)[[idx]]
      pattern <- smartcyto_run_code_denylist[[idx]]
      matched <- isTRUE(grepl(pattern, code, perl = TRUE))
      if (name == "cat(file=)") {
        matched <- matched || smartcyto_code_has_cat_file_write(code)
      }
      matched
    },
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
    hint <- if (denied[[1L]] %in% smartcyto_run_code_file_write_guards) {
      paste(
        "The denylist is best-effort and blocks the common file writers —",
        "use `write_artifact` to save text/data files (.csv, .tsv, .json,",
        ".txt, .md) inside the session, or a typed stage tool for analysis",
        "outputs (.qs2, HTML reports)."
      )
    } else {
      paste(
        "This is a guard, not a sandbox — use a catalog function or a",
        "typed stage tool instead."
      )
    }
    stop(sprintf(
      "run_r_code guard: the snippet matches the denied pattern '%s' and was not executed. %s",
      denied[[1L]], hint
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
