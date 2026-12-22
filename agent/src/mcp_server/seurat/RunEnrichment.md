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

Gene sets come from a `biopipen.utils` gene-set function
(`list_enrichment_gene_sets`), an `enrichit` built-in database name (or a
list of names), any Enrichr library name, or a local `.gmt` file.

`enrichit` ships these offline databases (no download): `BioCarta_2016`,
`GO_Biological_Process_2025`, `GO_Cellular_Component_2025`,
`GO_Molecular_Function_2025`, `KEGG_2021_Human`, `MSigDB_Hallmark_2020`,
`Reactome_Pathways_2024`, `WikiPathways_2024_Human`. Any other plain name
is fetched from Enrichr on demand.

## Arguments

- **object** — (auto-injected) The session's Seurat object.

- **userlist** (REQUIRED) — Character vector of gene identifiers to test. Use
  the same identifier system as in `dbs` (for example, the packaged human
  GO/KEGG gene sets use human upper-case gene symbols). It must be non-empty
  to produce results. An empty vector, or one whose identifiers do not match
  any gene-set identifier, does not error: it warns
  (`[EnrichIt] User list is empty.` or
  `[EnrichIt] User list contains no genes that are in the gene sets.`) and
  returns an empty result. See Matching below.

  In `params`: a JSON array of gene names, `"from:<geneset>"` (the gene list
  `run_de` wrote for that group), `"file:<path>"` (one gene per line), or
  `"de:<csv_filename>"` for a `differential-output` DE table. Add `:up` or
  `:down` to keep only up- or down-regulated genes:
  `"de:de.Olg@A_vs_B.csv:down"`. A `de:` input keeps significant DEGs
  (`p_val_adj < 0.05` and `abs(avg_log2FC) > 0.5`; `:up` uses
  `avg_log2FC > 0.5`, `:down` uses `avg_log2FC < -0.5`), sorted by
  `p_val_adj` ascending, and extracts the `gene` column. The filename is a
  plain name inside `differential-output` — no path components.

- **dbs** (REQUIRED) — Gene sets or database names/GMT paths. Accepted R forms
  in `EnrichIt()`:
  - A named list of databases, where each database is a named list of
    term-to-genes character vectors, e.g.
    `list(DB1 = list(TermA = c("G1", "G2"), TermB = c("G2", "G3")))`.
  - A list whose elements are all character vectors, such as one named
    collection `list(YAP_CCN_panel = c("YAP1", "YAP2", "YAP3"))`. Such a list
    is wrapped automatically as one database, with one term per vector; the
    terms keep the vector names and the database name is derived from the
    expression passed as `dbs`.
  - A character vector of database names accepted by `FetchGMT()` (built-in or
    Enrichr library names), URLs, or local GMT paths. Named elements use their
    names as database names; for unnamed elements the names are derived from
    `basename()` with a trailing `.gz` and the file extension removed.

  In `params`: a JSON object of `term -> [genes]`, a list of such objects =
  several collections (each must be named); a built-in database name such as
  `"GO_Biological_Process_2025"` or `"KEGG_2021_Human"`, a list of names
  (`["GO_Biological_Process_2025", "KEGG_2021_Human"]`), or `"file:<path>"`
  for a `.gmt` file (term TAB gene TAB gene …, one term per line); the
  collection is named after the file.

- **style** (default: `"enrichr"`) — `"enrichr"` or `"clusterProfiler"`.
  It also selects the default `method`.

- **method** (default: `"fisher"` for enrichr, `"hypergeometric"` for
  clusterProfiler) — The test.

- **use_matched_only** (default: `false` for enrichr, `true` for
  clusterProfiler) — Restrict the test to genes present in at least one of
  the gene sets.

- **padjust_method** (default: `"BH"`) — `BH`, `bonferroni`, `holm`,
  `hochberg`, `hommel`, `BY` or `fdr`.

- **background** (default: `null`) — Vector of all genes in the universe or a
  number of genes in the universe. `null`: `20000` for enrichr (if a vector is
  given, its length is used with no membership check against `userlist` or
  `dbs`), otherwise the number of unique genes in the gene set for
  clusterProfiler.

- **return_all** (default: `false`) — Keep terms with zero overlap (and
  enrichr terms with a zero odds ratio).

The **`top_n`** tool argument (not in `params`) keeps only the first N
genes of `userlist` — useful for a full marker table, e.g. the top 100.
It applies to every `userlist` source (JSON array, `from:`, `file:` and
`de:`); a `de:` list is ordered by `p_val_adj` before the cutoff, so
`top_n` selects the most significant DEGs.

## Returns

A JSON summary: `n_results`, `databases`, `top` (up to 10 rows),
`output_path` and `commands`.

In `EnrichIt()`, when the user list is empty or shares no gene with a
database, a zero-row data frame with the same columns is returned for that
database, with a warning. When every database is empty the overall result has
zero rows; callers should check `nrow(result) == 0`.

## Matching

Gene identifiers are matched literally, so matching is case- and
species-sensitive. For example, mouse symbols such as `Prg4` do not match the
packaged human GO/KEGG libraries, which use human upper-case symbols (`PRG4`).
`style = "clusterProfiler"` defaults `use_matched_only = TRUE`, so only matched
genes count and a user list with no shared identifiers yields zero rows (with a
warning).
