# smart-cyto-base

Base Docker image for the [Smart-Cyto](https://github.com/pwwang/smart-cyto) single-cell RNA-seq analysis agent.

## Overview

`smart-cyto-base` is Layer 1 of Smart-Cyto's layered Docker build (`base` -> `rpkgs` -> `agent`). It provides the slimmed micromamba/conda foundation containing Python 3.13, `uv`, R 4.5, and the core Bioconductor and Seurat packages required at runtime.

## Contents

- **System & CLI**: `python=3.13`, `uv`, `curl`, `wget`, `procps-ng`, `fontconfig`, `libiconv`, `jq`, `mscorefonts`
- **R / Bioconductor core**: `r-base=4.5`, `DESeq2`, `edgeR`, `BiocParallel`, `celda`, `scDblFinder`, `ComplexHeatmap`, `glmgampoi`, `presto`, `Seurat`, `SeuratObject`, `SeuratWrappers`, `SeuratDisk`, `DoubletFinder`, `scCDC`, `harmony`, `sctransform`, `uwot`, `tidyseurat`, `qs2`, `hdf5r`, `DBI`, `RSQLite`, `ggpubr`, `Matrix`, `dplyr`, `rlang`, `jsonlite`, `logger`

## Build & Slimming

Built from `Dockerfile.base` and `docker/environment_base.yml` using a two-stage micromamba build. Build-time artifacts (compilers, headers, static libs, docs, caches, metadata) are removed via `docker/cleanup.py` and `docker/cleanup.list` while preserving runtime-required R `data`/`extdata` directories.

## Related Images

- `justold/smart-cyto-rpkgs`: Adds pinned custom R packages on top of this image
- `justold/smart-cyto-agent`: Final agent & MCP hub runtime image
- `justold/smart-cyto-app`: Next.js standalone frontend image
