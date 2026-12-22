Load the session's samples into one Seurat object via `biopipen.utils::LoadSeuratSamples()`.

Load only — no QC. Each sample is read from its path in the sample table,
built into a Seurat object, and the samples are merged into one object that
stores the merged, raw objects in memory as `seurat_obj` and saves them to
`seurat_object.qs2`. QC is the separate `run_qc` stage (`PerformSeuratQC`),
so it can be re-run without reloading; `LoadSeuratSamples` itself is not
recorded in `commands`.

## Arguments

- **meta** — (REQUIRED, auto-injected) Metadata of the samples. Required columns:
  `Sample`, `RNAData`. The `RNAData` column should contain the path to the 10X
  or ParseBio data, either a directory or a file:
  - A directory containing `barcodes.tsv.gz`, `features.tsv.gz`, `matrix.mtx.gz`
    (10X Genomics), loaded by `Seurat::Read10X`, `Seurat::ReadParseBio`, or the
    HIVE data. Prefixed filenames such as `'<prefix>.barcodes.tsv.gz'` are also
    supported.
  - A `.loom` file, loaded by `SeuratDisk::Connect()` and converted to a Seurat
    object.
  - A `.h5` file, loaded by `Seurat::Read10X_h5()`.

  **This argument is automatically injected by the tool from the session's
  sample table. Do NOT pass it in `params`.**

- **min_cells** (default: `0`) — Include features detected in at least this many
  cells. Applied to all samples via `Seurat::CreateSeuratObject()`. You can also
  pass a named list with per-sample values plus a `"DEFAULT"` key.

- **min_features** (default: `0`) — Include cells where at least this many
  features are detected. Applied to all samples via `Seurat::CreateSeuratObject()`.
  You can also pass a named list with per-sample values plus a `"DEFAULT"` key.
  A loading threshold, not QC: use `run_qc`'s `cell_qc` for a QC criterion.

- **features** (default: `null`) — A named character vector or a file path to
  rename features. If a file path, it should be a TAB-delimited file with two
  columns (no header, `#`-comments ignored): original name, new name.

- **samples** (default: `null`) — Samples to load. If `null`, every sample in
  the sample table is loaded. Pass a character vector of sample names to load
  a subset.

## Returns

A JSON summary with `loaded`, the selected `samples`, `n_samples`,
`n_cells` and `n_features`. With `loaded: false`, no sample produced data —
report that rather than running QC.

## Prerequisites

Reading an HDF5 `.h5` file requires the `hdf5r` package on the host. If it is
not installed, loading fails with `Please install hdf5r to read HDF5 files.`
Matrix-market files or directories do not require `hdf5r`.
