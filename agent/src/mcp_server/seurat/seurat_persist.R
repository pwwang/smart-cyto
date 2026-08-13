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

# Save the in-memory Seurat object to the common qs2 file.
# Updates .smartcyto_seurat_loaded_at so the reload guard sees the object
# as current.
smartcyto_save_seurat <- function(qs2_file) {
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
  invisible(TRUE)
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
  fresh <- !exists("seurat_obj", envir = .GlobalEnv) ||
    !exists(".smartcyto_seurat_loaded_at", envir = .GlobalEnv) ||
    file.info(qs2_file)$mtime > get(".smartcyto_seurat_loaded_at", envir = .GlobalEnv)
  if (fresh) {
    # The daemon's stdout/stderr go to DEVNULL; its own log lives next to
    # the SQLite DB as {tag}.log. Append the reload line there (tag is
    # "seurat_analysis" for every caller of these helpers).
    .log_path <- sub("seurat_object\\.qs2$", "seurat_analysis.log", qs2_file)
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
  }
  invisible(fresh)
}
