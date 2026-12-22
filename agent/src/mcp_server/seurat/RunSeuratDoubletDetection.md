Doublet detection via `biopipen.utils::RunSeuratDoubletDetection()`.

Run on the QC'd (optionally contamination-corrected) object. Marks each
cell's doublet score and droplet type in the metadata, and by default drops
the doublets. Records `RunSeuratDoubletDetection` in `commands` and
overwrites `seurat_object.qs2`.

Optional stage: only run it when the user asks for doublet detection.

## Arguments

- **object** — (auto-injected) The session's Seurat object.

- **tool** (default: `"DoubletFinder"`) — `"DoubletFinder"` or `"scDblFinder"`.

- **DoubletFinderArgs** (default: `{}`) — Arguments for the DoubletFinder
  run (see `RunSeuratDoubletFinder()`): `ident`, `ncores`, `PCs` (default 30),
  `pN` (default 0.25), `pK`, `doublets` (the expected doublet proportion,
  default 0.075). Only for `tool = "DoubletFinder"`. `ident`, if supplied, must
  name an existing cluster column (for example `seurat_clusters`), not a sample
  column such as `Sample`.

- **scDblFinderArgs** (default: `{}`) — Arguments forwarded to
  `RunSeuratScDblFinder()` / `scDblFinder::scDblFinder()` (`ncores`, `samples`,
  `clusters`, …). Only for `tool = "scDblFinder"`. This function calls
  `scDblFinder` on a counts matrix, not a `SingleCellExperiment`. Pass per-cell
  label vectors for `samples` and `clusters`; a metadata column name only works
  on an SCE. Passing a single string such as `samples = "Sample"` fails with
  `Passing a column name to the samples or clusters argument only works if sce is a SingleCellExperiment. Please pass the vector of labels.`
  The Smart-Cyto wrapper expands a metadata column name such as `"Sample"` to
  its per-cell vector, so the wrapper JSON form
  `{"tool":"scDblFinder","scDblFinderArgs":{"samples":"Sample"},"filter":true}`
  is valid there.

- **filter** (default: `true`) — Drop the cells classified as doublets from
  the object. Set `false` to keep them (e.g. to colour them in a plot first).

## Returns

A JSON summary with `tool`, `n_cells_before`, `n_cells`, `n_doublets`,
`n_removed`, `filtered` and `commands`.

## Prerequisites

With `tool = "DoubletFinder"` (the default), the object must already contain a
PCA reduction. Without PCA, calls fail with
`DoubletFinder requires a PCA reduction ...` or
`'pca' not found in this Seurat object`. In a pipeline that runs doublet
detection before PCA (as Smart-Cyto does), use `tool = "scDblFinder"` unless
the object already has PCA.

`DoubletFinderArgs$ident` must name an existing cell-level cluster column (for
example `seurat_clusters`); `Sample` is a sample label, not a cluster identity.
If `ident` is absent or not found, the wrapper runs
`FindNeighbors()`/`FindClusters()`, which also requires PCA.

`tool = "scDblFinder"` does not require PCA.
