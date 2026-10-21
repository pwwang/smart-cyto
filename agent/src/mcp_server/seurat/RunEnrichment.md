Over-representation (enrichment) analysis via `biopipen.utils::RunEnrichment()`
(enrichit's `EnrichIt()`).

Tests a gene list (`userlist`) against named gene sets (`dbs`): for each
gene set, which terms are over-represented among the genes. Two styles:

- **`enrichr`** (default) — Fisher's exact test weighted by set size; the
  table has `Term`, `Overlap` (`k/M` genes in the term), `P.value`,
  `Adjusted.P.value`, `Odds.Ratio`, `Combined.Score`, `Genes`, `Rank`,
  `Database`.
- **`clusterProfiler`** — hypergeometric test; the table has `ID`,
  `Description`, `GeneRatio`, `BgRatio`, `pvalue`, `p.adjust`, `qvalue`,
  `geneID`, `Count`, `Database`.

The table is written to `enrichment-output/<geneset>.csv` (default name
`enrichment.csv`). The object is not modified; the run is recorded as
`RunEnrichment` in `commands`.

biopipen ships no gene sets: `dbs` must come from a gene-set function
(`list_enrichment_gene_sets`) or a local gene-set file.

## Arguments

- **object** — (auto-injected) The session's Seurat object.

- **userlist** (REQUIRED) — The genes to test. In `params`: a JSON array of
  gene names, `"from:<geneset>"` (the gene list `run_de` wrote for that
  group), or `"file:<path>"` (one gene per line).

- **dbs** (REQUIRED) — The gene sets: a JSON object of `term -> [genes]`,
  or a list of such objects = several collections (each must be named). Or
  `"file:<path>"` for a `.gmt` file (term TAB gene TAB gene …, one term per
  line); the collection is named after the file.

- **style** (default: `"enrichr"`) — `"enrichr"` or `"clusterProfiler"`.
  It also selects the default `method`.

- **method** (default: `"fisher"` for enrichr, `"hypergeometric"` for
  clusterProfiler) — The test.

- **use_matched_only** (default: `false` for enrichr, `true` for
  clusterProfiler) — Restrict the test to genes present in at least one of
  the gene sets.

- **padjust_method** (default: `"BH"`) — `BH`, `bonferroni`, `holm`,
  `hochberg`, `hommel`, `BY` or `fdr`.

- **background** (default: `null`) — Number of genes considered (the
  universe size). `null`: 20000 for enrichr (at least the set size),
  otherwise the gene-set size.

- **return_all** (default: `false`) — Keep terms with zero overlap (and
  enrichr terms with a zero odds ratio).

The **`top_n`** tool argument (not in `params`) keeps only the first N
genes of `userlist` — useful for a full marker table, e.g. the top 100.

## Returns

A JSON summary: `n_results`, `databases`, `top` (up to 10 rows),
`output_path` and `commands`.
