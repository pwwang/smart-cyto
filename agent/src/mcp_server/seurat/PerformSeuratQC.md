Cell and gene QC via `biopipen.utils::PerformSeuratQC()`.

Run on the merged object from `load_seurat`. Adds the QC metrics
(`percent.mt`, `percent.ribo`, `percent.hb`, `percent.plat`) and marks the
passing cells in a `.QC` column, so the report can show what the criteria
would keep. **It does not drop the failing cells** — the object keeps every
cell until the finishing step; re-run with different criteria freely.

Records `PerformSeuratQC` in the object's `commands` and overwrites
`seurat_object.qs2`.

## Arguments

- **object** — (auto-injected) The session's Seurat object.

- **cell_qc** (default: `null`) — Cell QC criteria as one R expression string
  over the metadata, e.g. `"nFeature_RNA > 200 & nCount_RNA > 500 & percent.mt < 20"`.
  Evaluated like `dplyr::filter()` (a bare column name reads `meta.data`).
  You can also pass a named list of expressions per sample (`"DEFAULT"` for
  the rest). `null` means every cell passes. Use the column names the QC
  metrics use (`nFeature_RNA`, `nCount_RNA`, `percent.mt`, …).

- **gene_qc** (default: `null`) — Gene QC as an object:
  - `min_cells` — keep genes detected in at least this many cells (default `null`).
  - `excludes` — a regular expression, or a comma-separated string of
    patterns, for genes to exclude (e.g. `"^MT-|^RP[SL]"`), default `null`.

## Returns

A JSON summary with `n_cells`, `n_cells_failing`, `n_features`,
`n_features_failing`, `by_sample` and the resulting `commands`.
