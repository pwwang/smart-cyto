# Session artifact panel

Status: implemented (branch `copilotkit`, 2026-09-10).

Scope: the right-hand **Artifacts** sidebar — what it shows, where the list comes from, and
the endpoint contract behind it. Related reading:
[data-object-lifecycle.md](data-object-lifecycle.md) for what the files *mean*
(`seurat_object.qs2` stages, the autosave path); this document covers listing and previewing
them.

## Intent

A session writes real files to disk: a sample table, a Seurat object and its stage sidecar,
dozens of plots, a QC report, marker tables, logs. Until now the only trace of them in the UI
was whatever the agent happened to paste into chat — a plot URL here, a report link there —
so a user who scrolled past a plot had no way back to it, and no way to see what a session
had produced at all.

The panel is a **read-only inventory of the session's working directory**, refreshed while the
agent works. It never writes, moves or deletes anything, and it is not a file browser: it
lists artifacts, it does not let you navigate the filesystem. Clicking a plot enlarges it;
every row offers a download link to the file the agent produced.

## Where the files live

`{SC_MCP_WORKING_DIRECTORY}/.smart-cyto/{session_id}/` — the directory
`mcp_server.utils.workdir()` creates and every MCP tool writes into. Names are **not** fixed
beyond `seurat_object.qs2` / `seurat_object.json`:

| Artifact | Written by | Name |
|---|---|---|
| Sample table | `discover_dataset` / `edit_sampletable` | `samples.tsv` |
| Prepared object + stage sidecar | `load_seurat`, `run_seurat_prep`, autosave | `seurat_object.qs2`, `seurat_object.json` |
| Plots | the R daemon, via `call_*_function` | `{daemon_tag}-output/*.png` (e.g. `seurat_analysis-output/8.png`) |
| QC report | `run_qc_report` | `{daemon_tag}-output/qc_report.html` |
| Marker table | `get_cluster_markers` | `cluster_markers.csv` |
| Cell-type mapping | `set_cell_types` | `cell_types.json` |
| R daemon queue + log | every R call | `{daemon_tag}.db` (+ `-wal`/`-shm`), `{daemon_tag}.log` |

That table is a description, not a specification. The plot directory is named after whichever
daemon tag made it, the report is written *next to* the plots, and any tool added later will
write something new — which is why the listing walks the directory instead of reading a fixed
file list (see [Why a walk](#why-a-walk-not-a-fixed-list)).

## Endpoint contract

`GET /artifacts/{session_id}` on the agent server (`agent/src/session_server.py`, the FastAPI
app `langgraph.json` mounts as `http.app`).

Response `200` — a JSON array, possibly empty:

```json
[
  {
    "name": "8.png",
    "rel_path": "seurat_analysis-output/8.png",
    "url": "/resource/home/me/workdir/.smart-cyto/paramguard-demo-3966014e/seurat_analysis-output/8.png",
    "kind": "plot",
    "ext": ".png",
    "size": 41234,
    "mtime": "2026-09-10T13:35:12.482113+00:00"
  }
]
```

| Field | Meaning |
|---|---|
| `name` | Basename, for display |
| `rel_path` | Path relative to the session directory — the stable identity of an artifact, and what the panel merges on |
| `url` | `/resource/<absolute path>` — the exact form the `/resource/` proxy and `session_server` already serve |
| `kind` | `plot` \| `table` \| `object` \| `report` \| `data` \| `log` \| `internal` |
| `ext` | Lowercased suffix, `.db-wal` included |
| `size` | Bytes |
| `mtime` | ISO-8601 UTC, so the browser can format it |

Entries are sorted newest-first.

`kind` is derived from the extension (`_ARTIFACT_KINDS`). Anything unlisted — the SQLite job
queue, its `-wal`/`-shm` journals, a qdrant store, a stray file — is `internal`, the group the
panel collapses. JSON is `data` (that is where `seurat_object.json` and `cell_types.json`
land) and the QC HTML is `report`.

Degenerate cases are all `200`:

- unknown but well-formed session id → `[]` (never a `500`, never a `404` — a session with no
  artifacts yet is the normal state of every new session)
- empty session directory → `[]`
- an unreadable file mid-walk (raced a write) → skipped, the rest of the listing survives

A session id that is not a single path segment (`..`, `.`, `a/b`, empty) is a `404`: the id
arrives from the URL and is joined onto `.smart-cyto/`, so anything that could climb out is
refused before the join rather than sanitized after it.

### Containment

Every listed file must pass two checks, both applied to the **resolved** path:

1. `_is_allowed_resource()` — the existing `/resource/` guard (working directory or MCP data
   directory). No second, parallel path scheme.
2. `is_relative_to(session_root)` — strictly tighter, and the check that drops a symlink
   pointing outside the session.

The walk descends at most 3 levels below the session root and skips directories past the cap.

## Preview

Plots already showed a thumbnail; everything else was a row with a download link. Previews extend that to the
text-like kinds, with two invariants: **a preview is a glance, never the file**, and **a refused preview says why**.

### Endpoint

`GET /artifacts/{session_id}/preview?path=<rel_path>` — `rel_path` is exactly the listing's, so nested artifacts work
(`seurat_analysis-output/qc_report.html`). The path arrives from the browser and is treated as hostile: empty,
absolute, any `..` segment, or anything whose **resolved** path leaves the session root is a 400 before the filesystem
is touched — the same resolved-path check the listing uses, which is what drops a symlink out of the session. A path
that is well-formed but missing is a 404.

| Field | Meaning |
|---|---|
| `previewable` | whether anything below is content |
| `kind` | the listing's classification |
| `reason` | `unsupported` (kind not previewable) or `binary` (NUL byte / not UTF-8) |
| `truncated` | the head was cut, by bytes or by the row cap — always explicit |
| `bytes_read` | what actually came off disk (`0` for a refused kind) |
| `total_size` | always present, from `stat()` |
| `lines_shown`, `total_lines` | `total_lines` only when the file was fully in hand; a preview never scans to the end just to count |
| `text` / `columns` + `rows` | per kind |

### Caps and kinds

`PREVIEW_MAX_BYTES = 64 KiB`, `PREVIEW_MAX_ROWS = 50`. Read **once**, from the head:

- `table` (csv/tsv) → header + up to 50 rows, parsed with `csv.reader` and the delimiter chosen by extension, so
  RFC-4180 quoting and embedded delimiters are the stdlib's problem rather than a split's. It is not a CSV parser over
  the whole file: a quoted field spanning the byte cap arrives unterminated, which raises — the fallback then keeps
  the rows that did parse, and a row cut mid-field is dropped rather than shown half.
- `data` (json) → pretty-printed when it parses, raw head when it does not (the common case for a cut head).
- `log` / `markdown` / `report` (html) → text; the client renders markdown, and the report in a sandboxed iframe.
- `plot` → not previewed here; the panel already has its `url` and draws the image itself.
- `object`, `internal` → refused with `reason: "unsupported"` **without reading a byte** — that rule exists for the
  382 MB `seurat_object.qs2` (observed: `bytes_read: 0`, a 192-byte response), and it is what keeps the SQLite queue
  and its `-wal`/`-shm` journals out of the browser.

### Verified against real artifacts

| Artifact | Result |
|---|---|
| `samples.tsv` (1.1 KB) | table, 12 rows, not truncated, 1.4 KB response |
| `cluster_markers.csv` (1.4 MB) | table, 64 KiB read → 50 rows, `truncated: true`, **3.1 KB** response |
| `cell_types.json`, `seurat_object.json` | pretty-printed, complete |
| `seurat_analysis.log` | 62 lines, complete |
| `seurat_analysis-output/qc_report.html` | report, nested path resolves, 37 lines |
| `seurat_object.qs2` (382 MB), `seurat_analysis.db` | `previewable: false`, `bytes_read: 0` |
| `../../../../etc/passwd`, `/etc/passwd`, `../seurat_object.qs2` | HTTP 400 `Invalid path` |

The cap is the point: a 1.4 MB marker table previews for 3 KB of traffic, and the 382 MB object costs one `stat()`.

### Frontend

Previews are **lazy** — fetched when a row is opened, never during the 5 s listing poll and never for the whole list —
and they open in the **overlay** the plots already use, not inline: the panel is 320 px wide, and a table or a
rendered report belongs in a bigger surface. The overlay carries the file name, its size, the rendered preview, an
explicit truncation notice ("showing the first N lines of a file that is X") and a Download action. Rows that cannot
preview keep their download link and say so rather than looking inert.

## Frontend

```
ArtifactPanel (src/components/artifact-panel)
  └─ useArtifacts(sessionId)            → { artifacts, isLoading, error, refresh }
       └─ GET /api/artifacts/<id>       → Next.js proxy (src/app/api/artifacts/[[...slug]])
            └─ GET {agent}/artifacts/<id>
                 └─ {SC_MCP_WORKDIR}/.smart-cyto/<id>/  (filesystem walk)
```

The proxy mirrors `/resource/`: request-time `getAgentUrl()`, status codes passed through
untouched (the agent's answer **is** the answer). The browser only ever talks to this origin,
so the `download` attribute on each row's link works.

### Refresh and states

The hook polls every 5 s while a session is open — the same cadence as the sidebar's title
poll — plus a manual refresh button in the header.

Merging is a **union keyed on `rel_path`**:

```ts
mergeArtifacts(prev, next) = [...next, ...prev.filter(a => !seen.has(a.rel_path))]
```

The agent rewrites `seurat_object.qs2` mid-run, and a poll can land while a writer has
truncated a file or while a directory is briefly unreadable. A shrunken response must
therefore never blank the panel — the previously listed artifacts stay until the session
changes. The trade-off is deliberate: a genuinely deleted file lingers in the panel until the
session is switched. Diffing mtimes would fix that; nothing needs it yet.

| State | Rendering |
|---|---|
| First load, nothing yet | Spinner |
| Nothing at all | "No artifacts yet — they appear here as the agent works." |
| Fetch failed | The error line **above** the existing list — a failed poll never blanks the panel |
| Session switched | List cleared immediately, and a response for the old session is dropped (a `cancelled` flag per effect run, so nothing is written after unmount either) |

Grouping: **Plots** (thumbnail grid, click to enlarge in an overlay), **Tables**, **Objects**,
**Reports & data**, and a collapsed **Session files** holding `log` + `internal`. Each row
carries a kind icon, the name, a human-readable size, a relative mtime and a download link.
The header count covers every artifact, including the collapsed group.

### Layout

`SmartCytoLayout` takes an optional `artifactContent` node and renders it in a right
`aside w-80` (`border-l`, hidden below `lg` like the left sidebar, so the chat column keeps
`flex-1 min-w-0` and never squashes). Collapsed, it leaves a 9px rail holding the re-open
button, and the choice is persisted in `localStorage` under
`smart-cyto:artifact-panel-collapsed` — read in an effect rather than a state initializer so
the server and client render the same markup.

## Why a walk, not a fixed list

A hardcoded list of artifacts would need editing every time a tool starts writing a new file
(cell types, module scores, a new plot format), and it would break the moment a name varies —
which it already does: the plot directory is `{daemon_tag}-output/`, named for whichever
daemon made the plots. Classification by extension, then, is the only part that has to know
about kinds at all; adding a new artifact type means adding one line to `_ARTIFACT_KINDS`, or
nothing at all (an unknown extension degrades to `internal` rather than disappearing).

The cost is the walk itself — a few dozen `stat()` calls per poll on a directory holding one
large object file. That is cheap next to the 5 s interval, and it is the only approach that
stays correct for artifacts the panel has never heard of.
