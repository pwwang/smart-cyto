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
  (see `?celda::decontX`). Only for `method = "decontx"`.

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
