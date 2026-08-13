# SeuratPrep (unsupervised clustering)

Runs the standard unsupervised clustering workflow on the session's Seurat
object:

`NormalizeData` → `FindVariableFeatures` → `ScaleData` → `RunPCA` →
`FindNeighbors` (dims 1:npcs) → `FindClusters` (one pass per resolution).

The clustered object becomes the session's in-memory object and overwrites
the common `seurat_object.qs2` file. Every agent's R session reloads it
automatically on its next call.

## Arguments

| Argument | Type | Default | Description |
|----------|------|---------|-------------|
| `resolutions` | numeric array (JSON) | `[0.5]` | Clustering resolution(s); one `FindClusters` pass per value, e.g. `[0.1, 0.5, 1]` |
| `npcs` | integer | `30` | Number of principal components for `FindNeighbors` (`dims = 1:npcs`) |
| `seed` | integer | `42` | Random seed for reproducibility |

## Returns

A JSON summary with one entry per resolution: `n_clusters` (number of
clusters) and `cells_per_cluster` (cell count per cluster).
