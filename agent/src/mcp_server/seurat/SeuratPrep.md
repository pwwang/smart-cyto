# SeuratPrep (object preparation)

Prepares the session's Seurat object for clustering:

`NormalizeData` → `FindVariableFeatures` → `ScaleData` → `RunPCA`.

The stage ends at PCA. `FindNeighbors` → `FindClusters` → `RunUMAP` are the
separate `SeuratCluster` step (`run_seurat_clustering`), which is re-runnable at
new resolutions without redoing this preparation.

The prepped object becomes the session's in-memory object and overwrites the
common `seurat_object.qs2` file. Every agent's R session reloads it
automatically on its next call.

## Arguments

| Argument | Type | Default | Description |
|----------|------|---------|-------------|
| `npcs` | integer | `30` | Number of principal components to compute with `RunPCA`; the clustering stage clusters on `dims = 1:npcs`, so it must match there |
| `seed` | integer | `42` | Random seed for reproducibility |

## Returns

A JSON summary with `npcs` and `reductions` (the reductions on the prepped
object, e.g. `["pca"]`). The cluster summary belongs to `SeuratCluster`.
