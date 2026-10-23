# Smart-Cyto — Progress Report, October 2026

## Summary

Smart-Cyto now carries a single-cell RNA-seq study from a sample table to a finished, auditable
report. The analysis is organised as fourteen defined stages, run by specialist agents under an
orchestrator, with every stage's inputs, parameters and outputs recorded. October's work moved the
system from a working prototype to a validated workflow: the full 12-sample PBMC pipeline runs end
to end, three representative usage scenarios were exercised through the chat interface, and several
defects that changed analytical results were found and corrected.

## 1. Workflow

The pipeline is implemented as fourteen stages grouped into seven specialist agents plus the
orchestrator:

| Group | Stages |
|---|---|
| Sample table | discover and curate the sample sheet |
| Preprocessing | load, QC, QC report, ambient-RNA correction, doublet detection, normalisation/scale/PCA |
| Clustering | neighbours, clustering across resolutions, UMAP |
| Cell-type annotation | marker-based annotation with an LLM ensemble, labels written back to the object |
| Differential expression | cluster markers, two-group contrasts, pathway enrichment |
| Metadata | derived columns and cell-type relabelling |
| Insights and reporting | narrative, assembled HTML report |

Stages are atomic: the object is saved between stages and every stage can be re-run on its own.
Re-clustering at a new resolution, for example, does not repeat normalisation. A `commands` timeline
records each step with its parameters, which becomes the report's audit trail.

Planning is status-driven: before choosing a next step the orchestrator checks what already exists
in the session, rather than following a fixed script.

## 2. Analysis correctness

Several defects were fixed this month; each changed what the pipeline reported, so they are worth
stating explicitly.

- **QC filtering.** QC marking and filtering are now separate, and filtering happens before
  normalisation and PCA. Previously cells that failed QC could still enter downstream steps.
- **Differential expression.** Contrast comparisons (group A versus group B) were silently running
  in marker mode because their arguments were being dropped. They now run as requested, with the
  correct grouping, and enrichment consumes the resulting gene list correctly.
- **Result tables.** Marker and DE tables now carry headers and are ordered by up-regulation, so
  downstream enrichment no longer fails or ranks genes in the wrong direction.
- **Delegation.** Marker, DE and enrichment requests are routed to the dedicated differential
  expression agent, so these analyses are computed consistently instead of by ad-hoc code.
- **Traceability.** Each stage records a short summary (QC thresholds and retained cells, doublet
  rate, cluster count), and these appear in the report next to the results they produced.

## 3. Reporting

A single self-contained HTML report is assembled from the session's own files: object summary,
commands timeline, stage summaries, sample table, cell types, cluster markers, differential
expression, figures, the QC report, and a written narrative. Sections are built only from artifacts
that exist; a stage that did not run is listed as missing rather than described. The report is
checked on disk (file present, embedded figures non-empty) before it is presented, and its link is
returned in the conversation.

## 4. Validation

| Scenario | What it exercised | Outcome |
|---|---|---|
| Re-cluster an existing object | clustering and annotation on a prepared object, then report | completed; report generated |
| Full pipeline from a sample table | 12-sample PBMC: discovery, QC, clustering, annotation, report | completed; report generated |
| Ad-hoc metadata task | derived column plus a fresh report | completed; report generated |

The full PBMC run loads **43,857 cells across 12 samples**; QC retains **41,229** (nFeature_RNA
200–6,000, mitochondrial fraction below 20%). Clustering and annotation complete, and the annotated
runs produce in the range of **25–32 labelled clusters**, with low-quality clusters labelled
`Unknown` rather than forced into a cell type.

End-to-end runs of this dataset complete in well under half an hour on the development machine.

## 5. Interaction and reliability

- **Three composer modes.** *Agent* runs normally; *Plan* proposes an editable plan and waits for
  approval, with the approved steps becoming the task list; *Ask* answers without touching the data.
- **Artifacts.** A session panel lists plots, tables, objects and reports; text and table files can
  be previewed without loading large objects into the browser.
- **Continuity.** The orchestrator resumes automatically when a background analysis step finishes,
  and when a request is left incomplete. Guards prevent it from looping or resuming work the user
  has walked away from.
- **Failure behaviour.** A failed background step stops the chain and is reported; attempts are not
  silently retried.

## 6. Open items

- **Literature grounding** for the insights narrative: the narrative is currently built only from
  the session's own results. A search tool is not yet integrated.
- **Suggestions from the `commands` timeline**: the record exists, but the assistant does not yet
  propose follow-up analyses from it.
- **Broader validation**: all end-to-end validation so far uses PBMC. Other tissues and
  experimental designs should be exercised before routine use.
