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
  default 0.075). Only for `tool = "DoubletFinder"`.

- **scDblFinderArgs** (default: `{}`) — Arguments forwarded to
  `scDblFinder::scDblFinder()` (`ncores`, …). Only for `tool = "scDblFinder"`.

- **filter** (default: `true`) — Drop the cells classified as doublets from
  the object. Set `false` to keep them (e.g. to colour them in a plot first).

## Returns

A JSON summary with `tool`, `n_cells_before`, `n_cells`, `n_doublets`,
`n_removed`, `filtered` and `commands`.
