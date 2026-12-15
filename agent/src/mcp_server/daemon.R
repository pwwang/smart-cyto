# daemon.R — SQLite-backed R function dispatcher
#
# Launched as: Rscript daemon.R <db_path> [--stop-after=N] [--output-dir=<path>]
#   [--log-file=<path>] [--journal-mode=WAL|DELETE]
# The Python side (utils.py) writes function calls as rows in the `calls` table.
# This daemon polls the DB, claims pending calls atomically, executes them,
# and writes back results.  Both sides use SQLite WAL mode (or DELETE mode on
# shared filesystems) so concurrent readers and a single writer coexist.
#
# Dependencies: DBI, RSQLite, jsonlite

library(DBI)
library(RSQLite)

# ---------------------------------------------------------------------------
# CLI arguments
# ---------------------------------------------------------------------------
.args <- commandArgs(trailingOnly = TRUE)
if (length(.args) < 1L) {
    stop("Usage: Rscript daemon.R <db_path> [--stop-after=N] [--output-dir=<path>] [--log-file=<path>] [--journal-mode=WAL|DELETE]")
}
.db_path <- .args[[1L]]

.stop_after <- 3600
.plot_path <- sub("\\.db$", "-output", .db_path)
.log_path <- sub("\\.db$", ".log", .db_path)
.journal_mode <- "WAL"
if (length(.args) >= 2L) {
    for (.arg in .args[-1L]) {
        if (grepl("^--stop-after=", .arg)) {
            .stop_after <- as.numeric(sub("^--stop-after=", "", .arg))
        } else if (grepl("^--output-dir=", .arg)) {
            .plot_path <- sub("^--output-dir=", "", .arg)
        } else if (grepl("^--log-file=", .arg)) {
            .log_path <- sub("^--log-file=", "", .arg)
        } else if (grepl("^--journal-mode=", .arg)) {
            .journal_mode <- toupper(sub("^--journal-mode=", "", .arg))
            if (!(.journal_mode %in% c("WAL", "DELETE"))) {
                stop("Invalid --journal-mode: must be WAL or DELETE")
            }
        }
    }
}

stopifnot(file.exists(.db_path))

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
.log_message <- function(level, msg) {
    timestamp <- format(Sys.time(), "%Y-%m-%d %H:%M:%OS3")
    cat(sprintf("[%s] [%-5s] %s\n", timestamp, level, msg),
        file = .log_path, append = TRUE)
}

.log_message("INFO", paste("Daemon starting, pid =", Sys.getpid(),
                           "db =", .db_path,
                           "stop_after =", .stop_after,
                           "journal_mode =", .journal_mode))

# ---------------------------------------------------------------------------
# Database connection
# ---------------------------------------------------------------------------
conn <- dbConnect(SQLite(), .db_path)
# Set the busy timeout before any operation that may need a lock. A transient
# lock must never kill the daemon — it holds the whole loaded object.
dbExecute(conn, "PRAGMA busy_timeout=30000")
dbExecute(conn, paste0("PRAGMA journal_mode=", .journal_mode))

# Create schema if it doesn't exist
dbExecute(conn, "
    CREATE TABLE IF NOT EXISTS calls (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        function TEXT NOT NULL,
        args TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending',
        created_at TEXT NOT NULL DEFAULT (datetime('now')),
        started_at TEXT,
        finished_at TEXT,
        error TEXT,
        result TEXT
    )
")
dbExecute(conn, "
    CREATE TABLE IF NOT EXISTS daemon_state (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )
")

# ---------------------------------------------------------------------------
# Heartbeat helpers
# ---------------------------------------------------------------------------
.heartbeat <- function() {
    # Bookkeeping only: a transient lock must not take the daemon down.
    invisible(tryCatch(
        dbExecute(conn,
            "INSERT OR REPLACE INTO daemon_state (key, value) VALUES ('heartbeat', ?)",
            list(as.character(as.numeric(Sys.time())))
        ),
        error = function(e) NULL
    ))
}

# Persist a call's outcome. The busy timeout already waits 30 s; retry a
# little longer rather than exit and lose the in-memory object. If the write
# ultimately fails, the call stays `running` and the Python side times out —
# a loud failure, but not a dead daemon.
.db_write <- function(sql, params) {
    for (attempt in 1:6) {
        ok <- tryCatch({
            dbExecute(conn, sql, params)
            TRUE
        }, error = function(e) FALSE)
        if (ok) return(TRUE)
        Sys.sleep(5)
    }
    .log_message("ERROR", "could not record a call result (database busy)")
    FALSE
}

.register_pid <- function() {
    dbExecute(conn,
        "INSERT OR REPLACE INTO daemon_state (key, value) VALUES ('pid', ?)",
        list(as.character(Sys.getpid()))
    )
    dbExecute(conn,
        "INSERT OR REPLACE INTO daemon_state (key, value) VALUES ('hostname', ?)",
        list(as.character(Sys.info()[["nodename"]]))
    )
}

.cleanup <- function() {
    dbExecute(conn, "DELETE FROM daemon_state WHERE key IN ('pid', 'heartbeat', 'hostname')")
    dbDisconnect(conn)
}

#' Call a function with a list of arguments
#'
#' Different from `do.call`, this is a faster version, especially when there are
#' big objects in the list.
#'
#' @param fn A function to call
#' @param args A list of arguments to pass to the function
#' @param quote Whether to quote the arguments
#' @param envir The environment to evaluate the function in
#' @return The result of the function call
#' @export
do_call <- function(fn, args, quote = FALSE, envir = parent.frame()) {
    # source: Gmisc
    # author: Max Gordon <max@gforge.se>

    if (quote) {
        args <- lapply(args, enquote)  # nocov
    }

    if (is.null(names(args)) ||
        is.data.frame(args)) {
        argn <- args
        args <- list()
    } else {
        # Add all the named arguments
        argn <- lapply(names(args)[names(args) != ""], as.name)
        names(argn) <- names(args)[names(args) != ""]
        # Add the unnamed arguments
        argn <- c(argn, args[names(args) == ""])
        args <- args[names(args) != ""]
    }

    if (inherits(fn, "character")) {
        if (is.character(fn)) {
            fn <- strsplit(fn, "[:]{2,3}")[[1]]
            fn <- if (length(fn) == 1) {
                get(fn[[1]], envir = envir, mode = "function")
            } else {
                get(fn[[2]], envir = asNamespace(fn[[1]]), mode = "function")
            }
        }
        call <- as.call(c(list(fn), argn))
    } else if (inherits(fn, "function")) {
        f_name <- deparse(substitute(fn))
        call <- as.call(c(list(as.name(f_name)), argn))
        args[[f_name]] <- fn
    } else if (inherits(fn, "name")) {  # nocov
        call <- as.call(c(list(fn, argn)))  # nocov
    }

    eval(call,
        envir = args,
        enclos = envir
    )
}

# ---------------------------------------------------------------------------
# Function registry
# ---------------------------------------------------------------------------
# Add new callable functions here.  Each must accept named arguments as a
# list (the JSON `args` dict from Python is decoded to an R list by jsonlite).
.setup <- function(code) {
    eval(parse(text = code), envir = .GlobalEnv)
    invisible(NULL)
}

# ---------------------------------------------------------------------------
# Main loop
# ---------------------------------------------------------------------------
.register_pid()
.heartbeat()

.tic <- 0  # idle-start timestamp; 0 means "not idling"

while (TRUE) {
    .heartbeat()

    # Atomically claim the next pending call
    claimed <- FALSE
    call_id <- NULL
    fn_name <- NULL
    fn_args <- NULL

    tryCatch({
        dbExecute(conn, "BEGIN IMMEDIATE")
        row <- dbGetQuery(conn,
            "SELECT id, function, args FROM calls WHERE status = 'pending' ORDER BY id LIMIT 1"
        )
        if (nrow(row) > 0L) {
            # Status-guarded claim: a call cancelled by the Python side while
            # it was still queued (timed out before we got to it) must NOT
            # run. Only claim the row when this update actually flips it.
            affected <- dbExecute(conn,
                "UPDATE calls SET status = 'running', started_at = datetime('now') WHERE id = ? AND status = 'pending'",
                list(row$id[[1L]])
            )
            if (affected == 1L) {
                call_id <- row$id[[1L]]
                fn_name <- row[["function"]][[1L]]
                fn_args <- row[["args"]][[1L]]
                claimed <- TRUE
            }
        }
        dbExecute(conn, "COMMIT")
    }, error = function(e) {
        .log_message("WARN", paste("BEGIN IMMEDIATE failed:", conditionMessage(e)))
        try(dbExecute(conn, "ROLLBACK"), silent = TRUE)
    })

    if (claimed) {
        .tic <- 0  # reset idle timer — we have work
        .log_message("INFO", sprintf("Call #%d: %s", call_id, fn_name))

        # Parse args JSON
        parsed_args <- tryCatch(
            jsonlite::fromJSON(fn_args, simplifyVector = FALSE),
            error = function(e) list()
        )
        if (is.null(parsed_args)) parsed_args <- list()

        # Evaluate r: args. An uncaught eval error (e.g. a missing
        # r:seurat_obj) would crash the whole daemon loop — write a clean
        # call error instead, and skip execution.
        r_args_ok <- TRUE
        for (key in names(parsed_args)) {
            val <- parsed_args[[key]]
            if (is.character(val) && length(val) == 1 && startsWith(val, "r:")) {
                evaled <- tryCatch(
                    eval(parse(text = substring(val, 3))),
                    error = function(e) {
                        .log_message("ERROR", paste("Bad r: argument", key, ":", conditionMessage(e)))
                        dbExecute(conn,
                            paste0("UPDATE calls SET status = 'error',",
                                   " finished_at = datetime('now'),",
                                   " error = ? WHERE id = ?"),
                            list(paste("Error evaluating r: argument '", key, "': ", conditionMessage(e), sep = ""), call_id)
                        )
                        NULL
                    }
                )
                if (is.null(evaled)) {
                    r_args_ok <- FALSE
                    break
                }
                parsed_args[[key]] <- evaled
            }
        }

        # Look up the function — handle pkg::func and pkg:::func notation.
        # Skip when an r: arg already failed: the call row is already
        # marked 'error' with the real message (e.g. missing seurat_obj) —
        # overwriting it with "Unknown function" would mask the cause.
        if (!r_args_ok) {
            fn <- NULL
        } else {
            fn <- tryCatch(
                {
                    if (grepl("[:]{2,3}", fn_name)) {
                        parts <- strsplit(fn_name, "[:]{2,3}")[[1]]
                        get(parts[[2]], envir = asNamespace(parts[[1]]), mode = "function")
                    } else {
                        get(fn_name, envir = .GlobalEnv, mode = "function")
                    }
                },
                error = function(e) {
                    .log_message("ERROR", paste("Unknown function:", fn_name))
                    dbExecute(conn,
                        paste0("UPDATE calls SET status = 'error',",
                               " finished_at = datetime('now'),",
                               " error = ? WHERE id = ?"),
                        list(paste("Unknown function:", fn_name), call_id)
                    )
                    NULL
                }
            )
        }

        if (!is.null(fn) && r_args_ok) {
            # Execute — wrap everything (including JSON serialization) so
            # a non-serializable return value (e.g. ggplot) doesn't crash the daemon.
            .log_message("DEBUG", sprintf("Call #%d: executing", call_id))
            outcome <- tryCatch({
                devpars <- parsed_args$devpars
                if (is.null(devpars)) devpars <- list()
                parsed_args$devpars <- NULL
                result <- do_call(fn, parsed_args)

                # Seurat objects can't be serialized — store in .GlobalEnv
                # so subsequent calls can reference it via the r: protocol,
                # and return a JSON-serializable status instead. The call
                # modified the object, so autosave it to the session's qs2
                # file when the setup registered one (seurat_persist.R's
                # smartcyto_register_qs2). A failed autosave never fails the
                # call — it is reported in the result instead.
                if (inherits(result, "Seurat")) {
                    .GlobalEnv$seurat_obj <- result
                    result <- list(
                        ok = TRUE,
                        message = paste0(fn_name, ": Seurat object updated (",
                                         ncol(result), " cells x ",
                                         nrow(result), " features)"),
                        modified = TRUE,
                        persisted = FALSE
                    )
                    if (exists("smartcyto_autosave", mode = "function")) {
                        saved <- smartcyto_autosave()
                        if (isTRUE(saved$ok)) {
                            result$persisted <- TRUE
                            result$message <- paste0(
                                result$message, "; ", saved$message
                            )
                        } else {
                            result$persist_error <- saved$message
                        }
                    }
                }

                # Serialize to JSON.  NULL needs special handling because
                # jsonlite::toJSON(NULL) produces "{}", not "null".
                result_json <- if (is.null(result)) {
                    "null"
                } else {
                    tryCatch(
                        jsonlite::toJSON(
                            result, auto_unbox = TRUE, null = "null",
                            dataframe = "rows"
                        ),
                        error = function(e) NULL
                    )
                }

                if (!is.null(result_json)) {
                    list(status = "done", result = result_json, error = NULL)
                } else {
                    # JSON serialization failed — assume a plot object
                    .log_message("DEBUG", sprintf(
                        "Call #%d: toJSON failed, trying plot fallback", call_id))
                    dir.create(.plot_path, showWarnings = FALSE, recursive = TRUE)
                    plotfile <- file.path(.plot_path, paste0(call_id, ".png"))
                    res <- ifelse(is.null(devpars$res), 70, devpars$res)
                    width <- ifelse(
                        !is.null(devpars$width),
                        devpars$width,
                        ifelse(is.null(attr(result, "width")), 10, attr(result, "width"))
                    )
                    height <- ifelse(
                        !is.null(devpars$height),
                        devpars$height,
                        ifelse(is.null(attr(result, "height")), 10, attr(result, "height"))
                    )
                    png(plotfile, res = res, width = width * res, height = height * res)
                    print(result)
                    dev.off()
                    list(status = "done",
                         result = paste0("plot://", plotfile),
                         error = NULL)
                }
            }, error = function(e) {
                list(status = "error", result = NULL, error = conditionMessage(e))
            })

            if (outcome$status == "error") {
                .log_message("ERROR", sprintf("Call #%d: %s", call_id, outcome$error))
                .db_write(
                    paste0("UPDATE calls SET status = 'error',",
                           " finished_at = datetime('now'),",
                           " error = ? WHERE id = ?"),
                    list(outcome$error, call_id)
                )
            } else {
                .log_message("INFO", sprintf("Call #%d: done", call_id))
                .db_write(
                    paste0("UPDATE calls SET status = 'done',",
                           " finished_at = datetime('now'),",
                           " result = ? WHERE id = ?"),
                    list(outcome$result, call_id)
                )
            }
        }
    } else {
        # No pending calls — start or continue idling
        if (.tic == 0) {
            .tic <- as.numeric(Sys.time())
            .log_message("INFO", "Idle — no pending calls")
        }
    }

    # Idle timeout
    if (.tic > 0 && (as.numeric(Sys.time()) - .tic) >= .stop_after) {
        .log_message("INFO", paste("Shutting down — idle for", .stop_after, "seconds"))
        break
    }

    Sys.sleep(1)
}

.cleanup()
