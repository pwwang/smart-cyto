Differential expression / marker detection via `biopipen.utils::RunSeuratDEAnalysis()`.

One tool, two modes — chosen by whether `ident_1` is given:

- **markers** — every group of `group_by` against the rest
  (`Seurat::FindMarkers(ident.1 = <group>)` once per group), one contiguous
  block of rows per group.
- **contrast** — `ident_1` against `ident_2` (omit `ident_2` to test
  `ident_1` against everything else).

The output table is the function's own `SeuratDEAnalysis` data frame: `gene`,
`p_val`, `avg_log2FC`, `pct.1`, `pct.2`, `p_val_adj`, `diff_pct` and the
`group_by` column. It is written to `differential-output/de.csv`, or to
`enrichment-input/<geneset>.csv` (the selected group's rows only) when
`geneset` is given. The object itself is not modified; the run is recorded
as `RunSeuratDEAnalysis` in `commands`.

## Arguments

- **object** — (auto-injected) The session's Seurat object.

- **group_by** (REQUIRED) — Metadata column to group cells by:
  `"seurat_clusters"`, `"celltype"`, or a clinical column such as `"Group"`
  or `"condition"`.

- **ident_1** (default: `null`) — The group of interest. Given, the call is a
  contrast: `ident_1` vs `ident_2`. `avg_log2FC > 0` means higher in
  `ident_1`.

- **ident_2** (default: `null`) — The reference group of the contrast.
  Requires `ident_1`.

- **assay** (default: `null`) — Assay to use. `null`: the object's default
  assay.

- **subset** (default: `null`) — R expression over the metadata selecting the
  cells to test, e.g. `"Group == 'tumor'"`. Evaluated like `dplyr::filter()`.

- **error** (default: `true`) — Raise when `ident_1`/`ident_2` is not a level
  of `group_by`; `false` returns an empty table with a warning instead.

- **`...` forwarded to `Seurat::FindMarkers()`** — `min.pct` (default 0.1),
  `logfc.threshold` (default 0.25), `only.pos`, `test.use`, … The JSON key
  is quoted (`"min.pct"`) and the number is JSON: `{"min.pct": 0.25}`.

Values that are R code rather than JSON literals are passed as strings and
evaluated in R — `"subset": "Group == 'tumor'"`. A plain string argument such
as `"ident_1": "tumor"` is used verbatim, never parsed.

## Returns

A JSON summary: `group_by`, `groups`, `n_rows`, `top_genes` (up to 10 per
group, by adjusted p-value then descending log2 fold change), `output_path`,
`gene_list_path` (with `selection`) and `commands`.
