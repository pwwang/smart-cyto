Load samples into a Seurat object and perform QC via `biopipen.utils::LoadSeuratAndPerformQC()`.

This function reads the raw data files listed in the sample table,
constructs a Seurat object, performs quality control, and stores the
object in memory for downstream analysis. Cell QC is performed either
per-sample or on the whole object.

## Arguments

- **meta** — (REQUIRED, auto-injected) Metadata of the samples. Required columns:
  `Sample`, `RNAData`. The `RNAData` column should contain:
  - A directory containing `barcodes.tsv.gz`, `features.tsv.gz`, `matrix.mtz.gz`
    (10X Genomics), loaded by `Seurat::Read10X` or `Seurat::ReadParseBio`
  - A `.loom` file, loaded by `SeuratDisk::Connect()`
  - A `.h5` file, loaded by `Seurat::Read10X_h5()`
  - A Seurat object with a "Sample" column in `meta.data`

  **This argument is automatically injected by the tool from the session's
  sample table. Do NOT pass it in `params`.**

- **min_cells** (default: `0`) — Include features detected in at least this many
  cells. Applied to all samples via `Seurat::CreateSeuratObject()`. You can also
  pass a named list with per-sample values plus a `"DEFAULT"` key.  Not
  applicable for loom files or when `meta` is already a Seurat object.

- **min_features** (default: `0`) — Include cells where at least this many
  features are detected. Applied to all samples via `Seurat::CreateSeuratObject()`.
  You can also pass a named list with per-sample values plus a `"DEFAULT"` key.
  Not applicable for loom files or when `meta` is already a Seurat object.

- **features** (default: `null`) — A named character vector or a file path to
  rename features. If a file path, it should be a TAB-delimited file with two
  columns (no header, `#`-comments ignored): original name, new name.

- **samples** (default: `null`) — Samples to load. If `null`, all samples in the
  sample table are loaded. Pass a character vector of sample names to load a
  subset.

- **cell_qc** (default: `null`) — Cell QC filtering criteria as an R expression
  string for `dplyr::filter()`. You can also pass a named list with per-sample
  expressions plus a `"DEFAULT"` key.
  Common example: `"nFeature_RNA > 200 & percent.mt < 20"`.

- **gene_qc** (default: `null`) — Gene QC criteria as a list with fields:
  - `min_cells`: Minimum number of cells a gene must be expressed in to keep.
  - `excludes`: Character vector of gene patterns to exclude (regex supported;
    multiple patterns can be comma-separated in a single string).
  Example: `{"min_cells": 3, "excludes": "^MT-|^RPL|^RPS"}`.

- **ccs_args** (default: `null`) — Arguments for `RunSeuratCellCycleScoring()`
  to perform cell cycle scoring after QC. Pass a list of named arguments.

- **contam_correction** (default: `null`) — Contaminant RNA correction method.
  Supported values: `"decontx"` (celda package), `"sccdc"` (scCDC package).

- **decontXArgs** (default: `{}`) — Arguments passed to `celda::decontX()` when
  `contam_correction = "decontx"`.

- **scCDCArgs** (default: `{"Detection": {}, "Quantification": {}, "Correction": {}}`) —
  Arguments for the scCDC pipeline when `contam_correction = "sccdc"`. A list
  with three sub-lists: `Detection`, `Quantification`, and `Correction`.

- **cache** (default: `null`) — Directory to cache results. Set to `false` to
  disable caching. Useful during development to avoid re-running QC.
