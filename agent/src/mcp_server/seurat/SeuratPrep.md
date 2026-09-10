# SeuratPrep (unsupervised clustering)

Runs the standard unsupervised clustering workflow on the session's Seurat
object:

`NormalizeData` → `FindVariableFeatures` → `ScaleData` → `RunPCA` →
`FindNeighbors` (dims 1:npcs) → `FindClusters` (one pass per resolution) →
`RunUMAP` (dims 1:npcs).

The clustered object becomes the session's in-memory object and overwrites
the common `seurat_object.qs2` file. Every agent's R session reloads it
automatically on its next call.

## Arguments

| Argument | Type | Default | Description |
|----------|------|---------|-------------|
| `resolutions` | numeric array (JSON) | `[0.5]` | Clustering resolution(s); one `FindClusters` pass per value, e.g. `[0.1, 0.5, 1]` |
| `npcs` | integer | `30` | Number of principal components for `FindNeighbors` (`dims = 1:npcs`) |
| `seed` | integer | `42` | Random seed for reproducibility |
| `run_umap` | boolean | `TRUE` | Compute the UMAP embedding with `dims = 1:npcs`. Set to `false` to skip it (the object then has no `umap` reduction) |

## Returns

A JSON summary with one entry per resolution: `n_clusters` (number of
clusters) and `cells_per_cluster` (cell count per cluster).

The prepared object carries the `umap` reduction (dims 1:npcs) alongside
`pca`, so plotting tools can use `reduction = "umap"` without a further
embedding step.
