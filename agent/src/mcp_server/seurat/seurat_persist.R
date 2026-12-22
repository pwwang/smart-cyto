# Shared Seurat object persistence for the R daemon's .GlobalEnv.
#
# The session's Seurat object lives in .GlobalEnv as `seurat_obj`. These
# helpers persist it to the common `seurat_object.qs2` file (biopipen.utils
# qs2 format) and reload it, guarding on the file's mtime so that every
# daemon reloads the common object exactly when another agent has
# overwritten the file.
#
# Source this file in the setup of any call that may need a Seurat object
# (setup runs before every call when force_setup=TRUE).

# Write the stage sidecar (seurat_object.json, next to the qs2 file) that
# records what the persisted object contains — this is what makes a QC'd
# object distinguishable from a clustered one (see get_seurat_object_status).
# Best-effort: a sidecar failure must never fail the save itself.
smartcyto_write_stage_sidecar <- function(qs2_file, stage) {
  tryCatch({
    meta <- seurat_obj@meta.data
    cluster_cols <- grep(
      "^(seurat_clusters|RNA_snn_res)", colnames(meta), value = TRUE
    )
    # The annotated column is written by smartcyto_set_cell_types (celltype.R);
    # its presence is what tells the agent an object has LLM-derived cell types.
    has_celltype <- "celltype" %in% colnames(meta)
    payload <- list(
      stage = stage,
      saved_at = format(Sys.time(), "%Y-%m-%dT%H:%M:%SZ", tz = "UTC"),
      n_cells = ncol(seurat_obj),
      n_features = nrow(seurat_obj),
      reductions = as.list(names(seurat_obj@reductions)),
      # The stage history — authoritative (DESIGN.md, "Status-first
      # planning"). Every object-returning biopipen stage writes its name
      # here, so this is what tells a QC'd object from a clustered one.
      commands = smartcyto_commands(),
      has_clusters = length(cluster_cols) > 0L,
      has_celltype = has_celltype,
      n_celltypes = if (has_celltype) {
        length(unique(as.character(meta[["celltype"]])))
      } else {
        0L
      },
      size_bytes = unname(file.info(qs2_file)$size)
    )
    # Which resolutions clustering ran at (written by
    # smartcyto_seurat_cluster). Omitted before clustering has run.
    resolutions <- seurat_obj@misc$smartcyto$resolutions
    if (!is.null(resolutions)) {
      payload$resolutions <- as.list(as.numeric(resolutions))
      clustered_at <- seurat_obj@misc$smartcyto$clustered_at
      if (!is.null(clustered_at)) {
        payload$clustered_at <- clustered_at
      }
      if ("seurat_clusters" %in% colnames(meta)) {
        payload$n_clusters <- length(unique(as.character(meta[["seurat_clusters"]])))
      }
    }
    jsonlite::write_json(
      payload,
      sub("\\.qs2$", ".json", qs2_file),
      auto_unbox = TRUE
    )
  }, error = function(e) NULL)
  invisible(NULL)
}

# Save the in-memory Seurat object to the common qs2 file.
# Updates .smartcyto_seurat_loaded_at so the reload guard sees the object
# as current. `stage` labels the saved object in the sidecar: "loaded"
# (load_seurat), "prepared" (run_seurat_prep) or "modified" (autosave).
smartcyto_save_seurat <- function(qs2_file, stage = "modified") {
  if (!exists("seurat_obj", envir = .GlobalEnv)) {
    stop("No Seurat object in memory. Load the object first.")
  }
  # LoadSeuratAndPerformQC produces a Seurat v5 assay with per-sample split
  # layers (counts.C1…, data.C1…), which breaks GetAssayData-based access
  # (e.g. scplotter::FeatureStatPlot — "GetAssayData doesn't work for
  # multiple layers in v5 assay"). Join the layers so the persisted (and
  # therefore every reloaded) object has plain counts/data/scale.data.
  # A no-op for already-joined or v3 objects.
  if ("Assay5" %in% class(seurat_obj[["RNA"]])) {
    seurat_obj[["RNA"]] <- SeuratObject::JoinLayers(seurat_obj[["RNA"]])
    assign("seurat_obj", seurat_obj, envir = .GlobalEnv)
  }
  biopipen.utils::save_obj(seurat_obj, qs2_file, type = "qs2")
  assign(
    ".smartcyto_seurat_loaded_at",
    file.info(qs2_file)$mtime,
    envir = .GlobalEnv
  )
  assign(
    ".smartcyto_loaded_qs2_file",
    qs2_file,
    envir = .GlobalEnv
  )
  smartcyto_write_stage_sidecar(qs2_file, stage)
  invisible(TRUE)
}

# Register the session's qs2 file for autosave. Call this in the setup of
# any call that may modify the object (see smartcyto_autosave).
smartcyto_register_qs2 <- function(qs2_file) {
  assign(".smartcyto_qs2_file", qs2_file, envir = .GlobalEnv)
  invisible(qs2_file)
}

# Persist the in-memory object after a modification. Called by the daemon
# when a call returned a Seurat object (see daemon.R). Returns an invisible
# list(ok, message) — never raises, so a failed autosave cannot turn a
# successful call into an error.
smartcyto_autosave <- function() {
  qs2_file <- get0(".smartcyto_qs2_file", envir = .GlobalEnv, ifnotfound = NULL)
  if (!isTRUE(get0(".smartcyto_autosave_enabled", envir = .GlobalEnv,
                   ifnotfound = TRUE))) {
    return(invisible(list(ok = FALSE, message = "autosave is disabled")))
  }
  if (is.null(qs2_file) || !nzchar(qs2_file)) {
    return(invisible(list(
      ok = FALSE,
      message = "no qs2 file registered for this session"
    )))
  }
  if (!exists("seurat_obj", envir = .GlobalEnv)) {
    return(invisible(list(
      ok = FALSE,
      message = "no Seurat object in memory"
    )))
  }
  tryCatch(
    {
      smartcyto_save_seurat(qs2_file, stage = "modified")
      invisible(list(ok = TRUE, message = paste0("saved to ", qs2_file)))
    },
    error = function(e) {
      invisible(list(
        ok = FALSE,
        message = paste0("qs2 save failed: ", conditionMessage(e))
      ))
    }
  )
}

# Report which of `requested` features are absent from the session's object.
# Used by call_seurat_function after a successful call that named features:
# several Seurat functions (PercentageFeatureSet, AddModuleScore) silently
# ignore features that are not in the object, so the caller should be told.
#
# Returns character(0) — never an error — when the object is not loaded or
# the vector is empty, so this can never turn a successful call into a
# failure. The explicit as.character() matters: the daemon hands JSON arrays
# over as lists, over which setdiff() returns NULL.
smartcyto_missing_features <- function(requested) {
  requested <- as.character(unlist(requested))
  requested <- requested[!is.na(requested) & nzchar(requested)]
  if (length(requested) == 0L ||
      !exists("seurat_obj", envir = .GlobalEnv)) {
    return(character(0))
  }
  tryCatch(
    setdiff(requested, rownames(seurat_obj)),
    error = function(e) character(0)
  )
}

# Merge the per-sample objects LoadSeuratSamples returns into one object.
# LoadSeuratAndPerformQC does this inline for each sample and merge; this is
# that merge without the QC. Samples are added one at a time and released as
# they merge, so the peak stays near two copies of the data.
smartcyto_merge_samples <- function(object_list) {
  if (length(object_list) == 0L) {
    stop("No samples were loaded.")
  }
  obj <- object_list[[1]]
  for (sam in names(object_list)[-1]) {
    obj <- merge(obj, object_list[[sam]])
    object_list[[sam]] <- NULL
    invisible(gc())
  }
  obj
}

# Sample labels for LoadSeuratSamples, always a character vector.
#
# The daemon hands `samples` over as a list (a JSON array) or NULL when the
# caller omitted it. LoadSeuratSamples defaults NULL to meta$Sample, which
# leaves numeric-looking labels ("71") as integers and passes one to
# CreateSeuratObject(project = sam) — rejecting a non-character project.name.
# Coerce explicit labels to character and derive omitted ones from meta the
# same way, as character. Ordinary string labels pass through unchanged.
smartcyto_sample_labels <- function(meta, samples = NULL) {
  meta_labels <- if (inherits(meta, "Seurat")) {
    meta@meta.data$Sample
  } else {
    as.data.frame(meta)$Sample
  }
  if (is.null(samples) || length(samples) == 0L) {
    return(as.character(meta_labels))
  }
  as.character(unlist(samples))
}

# Load the named sample into .GlobalEnv as `seurat_obj` (merging the samples
# if there are several) and save it — the load stage, without QC. QC is
# smartcyto_run_qc (stage_tools.R), run on the merged object.
# Returns FALSE when no sample produced data, so the tool can report why.
smartcyto_load_seurat <- function(meta, qs2_file, samples = NULL, ...) {
  meta_samples <- is.null(samples) || length(samples) == 0L
  samples <- smartcyto_sample_labels(meta, samples)
  # Keep meta's Sample labels character too, so the `meta$Sample == sam`
  # comparisons and the copied metadata stay string-typed for numeric-looking
  # labels rather than integer columns.
  if (inherits(meta, "Seurat")) {
    if ("Sample" %in% colnames(meta@meta.data)) {
      meta@meta.data$Sample <- as.character(meta@meta.data$Sample)
    }
    # Mirror LoadSeuratSamples' own dedupe of meta-derived Seurat labels.
    if (meta_samples) {
      samples <- unique(samples)
    }
  } else {
    meta <- as.data.frame(meta)
    if ("Sample" %in% colnames(meta)) {
      meta$Sample <- as.character(meta$Sample)
    }
  }
  object_list <- biopipen.utils::LoadSeuratSamples(
    meta, samples = samples, ...
  )
  if (length(object_list) == 0L) {
    return(list(loaded = FALSE, n_cells = 0L, n_features = 0L))
  }
  n_samples <- length(object_list)
  object <- smartcyto_merge_samples(object_list)
  # LoadSeuratSamples records no command of its own. DESIGN.md's stage table
  # makes `LoadSeuratSamples` the prerequisite for QC, and a synthesized
  # answer disappears as soon as the next stage writes a command — so the
  # load wrapper records it for real. Every later save carries it forward.
  object <- biopipen.utils::AddSeuratCommand(
    object, "LoadSeuratSamples", params = list(impl = "smartcyto_load_seurat")
  )
  assign("seurat_obj", object, envir = .GlobalEnv)
  smartcyto_save_seurat(qs2_file, stage = "loaded")

  list(
    loaded = TRUE,
    n_samples = n_samples,
    n_cells = ncol(object),
    n_features = nrow(object)
  )
}

# The stage history of the in-memory object: as.list(names(seurat_obj@commands)).
# list() — not character(0) — when nothing is loaded, which serializes to the
# [] a JSON consumer expects. smartcyto_load_seurat records LoadSeuratSamples
# itself; this fallback only covers objects loaded before that marker existed,
# where reporting "no stages done" over an object that exists would be worse
# than naming the stage that must have run.
smartcyto_commands <- function() {
  if (!exists("seurat_obj", envir = .GlobalEnv)) {
    return(list())
  }
  commands <- names(seurat_obj@commands)
  if (length(commands) == 0L) {
    return(list("LoadSeuratSamples"))
  }
  as.list(commands)
}

# Reload the common qs2 file into .GlobalEnv, but ONLY when it is newer
# than the in-memory object (or when nothing is in memory yet). A no-op
# when the qs2 file does not exist, so calls keep working on the in-memory
# object before any persistence has happened.
# Returns TRUE when a reload happened.
smartcyto_reload_seurat <- function(qs2_file) {
  if (!file.exists(qs2_file)) {
    return(invisible(FALSE))
  }
  loaded_file <- get0(
    ".smartcyto_loaded_qs2_file", envir = .GlobalEnv, ifnotfound = ""
  )
  fresh <- !exists("seurat_obj", envir = .GlobalEnv) ||
    !exists(".smartcyto_seurat_loaded_at", envir = .GlobalEnv) ||
    !identical(loaded_file, qs2_file) ||
    file.info(qs2_file)$mtime > get(".smartcyto_seurat_loaded_at", envir = .GlobalEnv)
  if (fresh) {
    # The daemon's stdout/stderr go to DEVNULL; its own log lives next to
    # the SQLite DB as {tag}.log. Append the reload line there (tag is
    # "seurat_analysis" for every caller of these helpers).
    .log_path <- sub("seurat_object(_subset)?\\.qs2$", "seurat_analysis.log", qs2_file)
    write(
      sprintf(
        "[persist] reloading seurat_obj from %s (mtime %s)",
        qs2_file,
        format(file.info(qs2_file)$mtime)
      ),
      file = .log_path,
      append = TRUE
    )
    assign(
      "seurat_obj",
      biopipen.utils::load_obj(qs2_file, type = "qs2"),
      envir = .GlobalEnv
    )
    assign(
      ".smartcyto_seurat_loaded_at",
      file.info(qs2_file)$mtime,
      envir = .GlobalEnv
    )
    assign(
      ".smartcyto_loaded_qs2_file",
      qs2_file,
      envir = .GlobalEnv
    )
  }
  invisible(fresh)
}

# The loaded object's reduction names, for the Python tools' case-insensitive
# `reduction` resolution. NULL when no Seurat object is in memory — the
# caller then leaves the value alone and R reports whatever is wrong.
smartcyto_reduction_names <- function() {
  if (!exists("seurat_obj", envir = .GlobalEnv)) {
    return(NULL)
  }
  object <- get("seurat_obj", envir = .GlobalEnv)
  if (!inherits(object, "Seurat")) {
    return(NULL)
  }
  SeuratObject::Reductions(object)
}
