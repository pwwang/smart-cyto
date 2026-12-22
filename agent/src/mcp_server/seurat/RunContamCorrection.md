Contaminant (ambient) RNA correction via `biopipen.utils::RunContamCorrection()`.

Run on the QC'd object. Corrects the counts in the `RNA` assay (the original
counts go to a `Contaminated` assay, dropped afterwards unless
`keep_contam_assay`). Records `RunContamCorrection` in `commands` and
overwrites `seurat_object.qs2`.

Optional stage: only run it when the user asks for contamination correction.

## Arguments

- **object** — (auto-injected) The session's Seurat object.

- **method** (default: `"decontx"`) — `"decontx"` (the celda package) or
  `"sccdc"` (the scCDC package), case-insensitive.

- **decontXArgs** (default: `{}`) — Arguments forwarded to `celda::decontX()`
  (see `?celda::decontX`). Only for `method = "decontx"`. `batch`, if supplied,
  must be a character vector with one value per cell (length `ncol(object)`),
  not a metadata column name. Omit `batch` in Smart-Cyto to let the wrapper use
  the `Sample` column when multiple samples exist; passing `batch = "Sample"`
  as a single string fails.

- **scCDCArgs** (default: `{}`) — Arguments for the scCDC package, an object
  with three sections, each an object of arguments:
  - `Detection` → `scCDC::ContaminationDetection()`
  - `Quantification` → `scCDC::ContaminationQuantification()`
  - `Correction` → the correction step
  Only for `method = "sccdc"`.

- **keep_contam_assay** (default: `false`) — Keep the `Contaminated` assay
  (the pre-correction counts) on the object.

## Returns

A JSON summary with `method`, `n_cells`, `n_features`,
`contamination_column` (`decontX_contamination` for decontX) and `commands`.

## Details

For `method = "decontx"`, `decontXArgs` is passed directly to
`celda::decontX()`. `batch` is a per-cell vector, not a metadata column name:
it must have one value per cell (length `ncol(object)`). Passing a single
string such as `batch = "Sample"` fails with
`length of Dimnames[[2]] (1) is not equal to Dim[2] (...)`.

In Smart-Cyto, omit `batch` from `decontXArgs`; the stage wrapper uses the
object's `Sample` metadata column when present and containing more than one
sample. If you pass `batch` explicitly, pass a per-cell vector such as
`object$Sample`, not the string `"Sample"`.

decontX on a large merged object can run past a 20-minute client limit. The
daemon call can continue after the client times out; inspect
`seurat_object.json` and the object before retrying. A blind retry can run a
second decontX and exhaust memory.

## Common errors

- `length of Dimnames[[2]] (1) is not equal to Dim[2] (...)`:
  `decontXArgs$batch` was a single string such as `"Sample"` instead of a
  per-cell vector. Omit `batch` (the Smart-Cyto wrapper fills it from `Sample`)
  or pass `object$Sample`.

- `OUT_OF_ME+` after a long decontX call: the client timed out before the
  daemon finished. Inspect the object and sidecar before retrying.
