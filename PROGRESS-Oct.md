# Smart-Cyto — Process Log (since Sept 10, 2026)

## Session artifact panel in a right sidebar

**Request:** "Add a sidebar on the right to show the artifacts generated in the session
(sample table file, object file, plots etc)".

**Shape.** The agent server owns the filesystem, so the listing lives there:
`GET /artifacts/{session_id}` in `agent/src/session_server.py` walks
`{SC_MCP_WORKING_DIRECTORY}/.smart-cyto/<session_id>/` (depth ≤ 3), classifies each file
(`plot`/`table`/`object`/`report`/`data`/`log`/`internal`) and returns
`{name, rel_path, url, kind, ext, size, mtime}` with `url` in the existing
`/resource/<abs path>` form. It reuses the module's existing session-dir root and the
`/resource/` containment guard, tightened with `is_relative_to(session_root)` — so a
symlink escaping the session is dropped, `..` never becomes the root, and a missing dir
returns `[]` rather than an error. A session id that is not a single path segment 404s.
The browser reaches it through `src/app/api/artifacts/[[...slug]]/route.ts`, a
request-time proxy mirroring `/resource`.

**Discovery is a walk, not a fixed list** — the real directories differ: the plot folder is
named after the daemon tag (`seurat_analysis-output/`), `cell_types.json` and
`cluster_markers.csv` only exist on annotated runs, and QC writes its HTML report beside
the plots. A hardcoded list would silently under-report.

**UI.** `ArtifactPanel` (right `aside`, `w-80`, collapsible with the choice in
`localStorage`, hidden below `lg` like the left one, wired through a new
`artifactContent` prop on `SmartCytoLayout`) groups artifacts as Plots (thumbnails, click
to enlarge in an overlay) / Tables / Objects / Reports & data / collapsed Session files.
`useArtifacts` polls every 5 s and merges as a monotonic union, so a poll that lands
mid-write can never blank the list; a failed poll keeps the list and shows the error.

**Verified** live against the real session `01a08b7b-ffd1-7ed3-b3e1-14702d4d9726` (the
12-sample PBMC run): 11 artifacts — `18.png` (thumbnail rendered in the panel),
`cluster_markers.csv` (1.4 MB), `samples.tsv`, `seurat_object.qs2` (382 MB),
`cell_types.json`, `seurat_object.json`, `qc_report.html` — plus 4 session internals under
the collapsed group. Tests: vitest **47 passed** (7 files), pytest **82 passed**
(nine files) in 351 s, `npm run build` clean with `/api/artifacts/[[...slug]]` in the
route table.

Docs: new `docs/design/artifact-panel.md`, a README feature bullet, and CLAUDE.md (test
counts, the three-column call-stack tree, the new API route row, an artifact-proxy
section).

## Transcript tool blocks restyled as a rail

**Request:** change the session-message styling, "especially the blocks (e.g. tool call, subagent spawn)", borrowing
the Hermes desktop's look. Three stances were sketched (bare / carded / rail); the owner picked **the rail, with
squarer corners**.

- `src/components/tool-rendering.tsx` — the transcript's default tool renderer, registered via
  `useDefaultRenderTool` in `use-generative-ui-examples.tsx` — is now a rail: one compact row per call, with a
  hairline rail, a status dot, a monospace tool name, a dim one-line summary and a chevron.
- States: running (amber, pulsing, auto-expanded), done (emerald, collapsed onto the result's first line), failed
  (rose, **always expanded** — an error must not need a click).
- Subagent spawns branch off the rail with an indented dashed group and a `subagent` chip; the `name (subagent_type)`
  label and the `anchorId` the SubAgentMonitor scrolls to are preserved.
- `--radius-block: 0.125rem` added to both themes and applied to every chip/detail surface in these blocks —
  deliberately much squarer than the app's `--radius: 0.75rem`, borrowing Hermes' ~2px geometry. Retunable in one
  place.
- **Two things were left out rather than faked**, because CopilotKit v2's render props (verified in its typings)
  are `{ parameters, status: "inProgress" | "executing" | "complete", result? }`: there is **no elapsed time** to
  show (no timestamp exists), and **no failure status** (an errored call arrives as `complete`), so a failed row is
  recognised only from the documented error payload shape every MCP tool here returns. Both are recorded in
  `docs/design/message-blocks.md` so a later reader doesn't "fix" them into heuristics.
- Tests: 14 new, real total **61 passed across 8 files**; `npm run build` clean; verified live in the running app —
  the transcript renders as compact rows with colored dots, `subagent` chips on both subagent calls, and chevrons.

Known: the dense row truncates long summaries aggressively; density is one value to tune if it reads too tight.

## Tool-block rail: more air, and the copy control inside the row

Follow-up on owner feedback after actually using the rail: the rows were "a little tight", and the "copy" icons
"appeared in between (right on) the rails (should they be inside the blocks?)".

- **Density.** `py-[3px]` → `py-[5px]`, name/summary gap `2` → `2.5`, summary `11` → `11.5px`, detail box
  `px-2.5 py-2` → `px-3 py-2.5` with `mt-1.5 mb-2`, plus `my-0.5` on each row (`CopilotChatToolCallsView` renders a
  fragment, so there is no group element to hang `space-y` on). Measured in the live page: rows 22 → 26px, row gap
  0 → 2px, whole transcript 5813 → 5887px.
- **Those icons were CopilotKit's**, not the rail's: one `CopyButton` per assistant message, rendered *after* the
  tool calls, so it landed between two rails while copying the prose above it. Its `copyButton` slot receives only
  `{ onClick }` — it cannot be scoped to tool parts — so the supported `messageView` children override is used
  instead, placing the toolbar above the tool-call view. That branch renders inside a `display: contents` wrapper,
  so the override reproduces the message wrapper itself (without it the transcript silently re-spaces: 13 message
  wrappers collapsed to 0 mid-pass).
- **Every tool row now carries its own copy control** — revealed on hover and `focus-within`, with a 1.5s "Copied"
  tick — writing the tool name, one `key: value` line per argument (`session_id` dropped, it is injected per call)
  and the pretty-printed result. A failed row keeps its control even though its toggle is disabled; a row with no
  arguments and no result gets none.
- **Live DOM counts** (session `01a08b7b-…`): 9 tool rows → 9 in-row copy controls; the 11 CopilotKit copies remain,
  all on prose, **0 inside a tool row** — nothing doubled up, nothing removed, so copying a text answer still works.
- Tests **68 passed** across 8 files (+7), `npm run build` clean, verified live.

Trade-off recorded in the design doc: the hidden button keeps its width reserved (revealing via `display` would
reflow the row under the cursor), so summaries ellipsise about two characters earlier.
