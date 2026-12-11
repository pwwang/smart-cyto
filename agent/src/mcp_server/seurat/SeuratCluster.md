# SeuratCluster (unsupervised clustering)

Clusters the session's prepped Seurat object:

`FindNeighbors` (dims 1:npcs) → `FindClusters` (one pass per resolution) →
`RunUMAP` (dims 1:npcs).

It runs on the `pca` reduction that `SeuratPrep` (`run_seurat_prep`) computed,
so it can be called again at new resolutions — the normalize/scale/PCA work is
not repeated.

The clustered object becomes the session's in-memory object and overwrites the
common `seurat_object.qs2` file, so every agent's R session reloads it
automatically on its next call.

## Arguments

| Argument | Type | Default | Description |
|----------|------|---------|-------------|
| `resolutions` | numeric array (JSON) | `[0.5]` | Clustering resolution(s); one `FindClusters` pass per value, e.g. `[0.1, 0.5, 1]`. The last value's clusters remain in `seurat_clusters` |
| `npcs` | integer | `30` | Number of principal components for `FindNeighbors` (`dims = 1:npcs`); must match the preparation's |
| `seed` | integer | `42` | Random seed for reproducibility |
| `run_umap` | boolean | `TRUE` | Compute the UMAP embedding with `dims = 1:npcs`. Set to `false` to skip it (the object then has no `umap` reduction) |
| `force_rerun` | boolean | `FALSE` | Re-run even when every requested resolution was already applied to the persisted object. Without it, an identical re-run is refused before any R work (it would reproduce the same partition) |

A re-run whose `resolutions` are all already recorded on the object is
rejected with `guard: "duplicate-clustering"` unless `force_rerun` is `TRUE`.

## Returns

A JSON summary with one entry per resolution: `n_clusters` (number of
clusters) and `cells_per_cluster` (cell count per cluster).

The clustered object carries the `umap` reduction (dims 1:npcs) alongside
`pca`, so plotting tools can use `reduction = "umap"` without a further
embedding step.
