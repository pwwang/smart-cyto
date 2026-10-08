# Smart-Cyto — Process Log (since Sept 10, 2026)

## Session artifact panel in a right sidebar
<!--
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
-->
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
<!--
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

## Transcript typography: JetBrains Mono, 15px, and inline code that lines up

Owner: "adjust the fonts (family and/or size) … especially when codes embedded between plain text; fonts look
unaligned". Chosen from a type specimen: **JetBrains Mono** for code, **15px** for the transcript body.

**Root causes, measured on the live transcript over CDP rather than assumed:**

- **The prose's inline code was in a font the app never chose.** It computed to the system
  `ui-monospace, …, Menlo, …, monospace` stack. The app's mono was loaded and in use — but only by the tool rows,
  where `--font-code` is applied as an inline style; it never reached prose, because CopilotKit routes every
  `code`/`kbd`/`samp`/`pre` inside `[data-copilotkit]` through `--cpk-default-mono-font-family`, and only the
  *proportional* counterpart had been overridden.
- **Inline code was sized in absolute units with its own leading** (streamdown's `text-sm`, i.e. 0.875rem with a
  1.25rem line-height) against a 16px/24px paragraph, so its inline box never sat inside the paragraph's strut.
  Line-box pitch measured 24px for a plain line against **25.5px** for a line carrying code — every code-bearing line
  pushed the paragraph down 1.5px. That is what "unaligned" actually was.
- **The chip background streamdown ships never compiles**: its `bg-muted` class is not in our built CSS, so inline
  code had `rgba(0, 0, 0, 0)` and ran into the prose with no chip at all.

**Changed.** `globals.css`: the Google Fonts import now loads JetBrains Mono; `--font-code` leads with it; `--font-mono`
aliases it so Tailwind's token and streamdown's `font-mono` cannot drift from it; `--cpk-default-mono-font-family`
points at it; `--text-body: 15px`, `--leading-body: 1.65` (unitless on purpose, so it re-resolves at inline code's own
size), `--text-code-block: 12.5px`. A new **unlayered** typography block keyed on `[data-copilotkit]` and streamdown's
`data-streamdown` hooks beats the libraries' layers and Tailwind's utilities without a single `!important`. Inline code
is `0.9em`, `line-height: inherit`, baseline-aligned, `overflow-wrap: anywhere`, ligatures off, `--radius-block`
corners, `background: var(--muted)`. Its side padding is offset by a negative inline margin so a following comma stays
attached — at the full 0.35em the transcript read "… ( C1-C4 , CT1-CT4 )". `tabular-nums` for the sidebar's numbers;
the table rule was retargeted after the first attempt matched nothing (streamdown renders `table-wrapper`, not `table`).

**Measured before → after:** prose 16px/24px → **15px/24.75px**; user bubble 16/24 → 15/24.75; inline code 14px
(0.875 of its parent) → **13.5px (0.9em)**; face `ui-monospace` → **JetBrains Mono**; inline-code line-height 20px →
22.275px; background transparent → `var(--muted)`; padding/radius 6px/4px → 4.7px/2px; line pitch 24/24/**25.5/25.5**
→ **24.75 ×4**. The before column was captured by restoring `HEAD`'s CSS for one measurement run and hashing the file
back afterwards; the numbers reproduced across two runs.

Tests **68 passed** (8 files), `npm run build` clean, and the result checked by eye in the live app.
-->
## Artifact previews for text-like files

Owner: "Add preview for the artifacts. We already have it for plots, add for other file types, if binary, we can't
preview, but files like txt, tsv, markdown, etc, we can do. If the files are too big, just show first lines for
preview."

- New agent-side `GET /artifacts/{session_id}/preview?path=<rel_path>`: reads at most **64 KiB** from the head (a
  glance, never the file) and at most 50 table rows, and refuses `object`/`internal` kinds **without reading a byte**
  — a NUL byte or a non-UTF-8 head is `reason: "binary"`. The client-supplied path is hostile input: empty,
  absolute, any `..` segment, or a resolved path outside the session is a 400 before the filesystem is touched; a
  well-formed but missing path is 404. Nested listing paths resolve (`seurat_analysis-output/qc_report.html`).
- Tables parse with `csv.reader` and a delimiter chosen by extension — quoting and embedded delimiters are the
  stdlib's problem, not a split's — and a row cut mid-field by the byte cap is dropped rather than shown half.
  `truncated` is always explicit, `total_size` always present, and `total_lines` only when the file was fully in
  hand: a preview never scans to the end just to count.
- Frontend: previews are **lazy** (fetched when a row is opened, never during the 5 s listing poll) and render in the
  overlay the plots already use — the panel is 320 px wide, so a table or a rendered report belongs in a bigger
  surface. Markdown via Streamdown, JSON/log/text preformatted, the HTML report in a **sandboxed** iframe, csv/tsv as
  a real table, with an explicit truncation notice ("showing the first N lines of a file that is X") and a Download
  action. Rows that cannot preview keep their download link and say so instead of looking inert.
- Verified live against the real session: `samples.tsv` → 12 rows, 1.4 KB response; `cluster_markers.csv` (1.4 MB) →
  64 KiB read, 50 rows, **3.1 KB** response; `cell_types.json`/`seurat_object.json` pretty-printed; `seurat_analysis.log`
  62 lines; `qc_report.html` 37 lines; `seurat_object.qs2` (382 MB) and `seurat_analysis.db` → `previewable: false`,
  `bytes_read: 0`; and `../../../../etc/passwd`, `/etc/passwd`, `../seurat_object.qs2` → HTTP 400 `Invalid path`.
  The cap is the point: a 1.4 MB table previews for 3 KB of traffic, and the 382 MB object costs one `stat()`.
- Tests: vitest **86 passed** (8 files, +18), the new pytest file **30 passed** (no R daemon), `npm run build` clean.

## Sticky request boxes

Owner: "when scrolling, I want the request boxes to stay at the top if they are going to be hidden due to scrolling.
Multiple request message boxes should be stacked and they become anchors to scroll the page to the real position of
the request messages." The four design answers: **cap at the last 3 plus a "+N earlier" pill that expands**; **one
truncated line plus the position**; **click scrolls only, no highlight**; **float over the transcript with a soft fade
beneath**.

- Pinning lives in a **pure module** (`src/lib/sticky-requests.ts`): a request is pinned once its bottom is above the
  scroller's top edge, the collapsed stack shows the last 3 (`STICKY_CAP`), and each label is the request's position
  among **all** of a session's requests ("3 of 5") — not just among the pinned. DOM-free, so it is unit-tested under
  jsdom, which has no layout.
- Requests are marked through a **supported CopilotKit slot** — `MESSAGE_VIEW`'s `userMessage.children`, the same
  route the assistant-message override already uses — adding `data-request-id` and `data-message-id`. That slot's
  props carry no message array and no index, so positions come from DOM order.
- The stack mounts in **`ChatLayout`'s** scroller, not the one the brief named: measured live, `SmartCytoLayout`'s
  `overflow-y-auto` div is 907/907 and does **not** scroll; the messages scroll in ChatLayout's
  `flex-1 min-h-0 overflow-y-auto` (801/5836).
- Tracking is `scroll` (passive, rAF-coalesced) plus a `MutationObserver` rather than an `IntersectionObserver`:
  streaming growth moves everything below it without firing a scroll event, and IO only reports at threshold
  crossings. A signature guard skips `setState` when a frame changed nothing.
- Clicking a row uses `scrollTo` with the stack's height + 8px as the offset — `scrollIntoView({block: "start"})`
  would land the message *under* the floating stack — and adds **no highlight**. Reset on session change rides the
  existing `CopilotChat key={currentSessionId}` remount (verified by switching sessions).
- Measured live on a 5-request session: **3 pinned rows** labelled `3 of 5` / `4 of 5` / `5 of 5`, a **`+2 earlier`**
  pill expanding to all 5 (`aria-expanded`, `max-h-[40vh]`), the stack 110px tall with the **composer 692px clear** of
  it, the fade `pointer-events: none`, **nothing pinned at `scrollTop` 0**, and clicking "3 of 5" moved `scrollTop`
  5035 → 1642 with no class change on any request.
- Tests: **100 passed** across 10 files (+14), `npm run build` clean, and the result checked by eye in the live app.
<!--
## Sticky request boxes revised: pill on top, and no floating

Owner feedback after using the first version: the "+N earlier" pill belongs **above** the rows, and the stack should
not float — it should take space in the message area. Both applied, and the consequence of the second one had to be
handled at the source.

- The `+N earlier` / `− hide earlier` control is now the strip's **topmost line**, above the request rows.
- The stack is an **in-flow header strip** at the top of the message area (`position: static`, `shrink-0`,
  `bg-[var(--secondary)]`, a hairline `border-b`, `--radius-block` corners). Measured: hidden → scroller 24→825
  (801px); shown → strip 24→133.5 and scroller 133.5→825 (692px) — the transcript is **pushed down**, with
  `strip.bottom − scroller.top = 0.0`. With nothing pinned there is no strip and **no reserved space**.
- The **gradient fade was removed**: its only job was masking messages sliding under a floating stack, and in flow
  there is nothing to mask. No fade node remains in the DOM.
- **The hazard this created was fixed at the measurement, not papered over.** Showing the strip shrinks the scroller,
  so a viewport-relative pin decision oscillates: strip appears → a request unpins → strip hides → content shifts
  back. Pinning now measures in the **scroller's content coordinates**
  (`origin = scroller.getBoundingClientRect().top − scrollTop`; pinned when `bottom < scrollTop`), so the decision
  cannot depend on the strip's own height. Verified live: a 21-step sweep across the boundary reads
  `0,1,1,1,1,1,2,2,3,3…3` — monotonic — and 10 samples × 4 probe offsets gave one distinct state each.
- Clicking a row scrolls to the message's own cached content offset minus an 8px gap (`scrollTop` 5144 → 1752, the
  target's top 87.2 against the scroller's 79.5 — fully visible, **no highlight**, no class change). That replaces the
  old "stack height + 8px" offset, which only made sense while the stack floated.
- Tests **102 passed** (10 files), `npm run build` clean, console clean across a full scroll and a click, and the
  result checked by eye in the live app.
-->
## Composer modes: Agent / Plan / Ask

Owner: replace the plan-command idea with three modes in the composer — **Agent** (works normally), **Plan** (proposes
an editable plan and waits for approval), **Ask** (answers without calling any tool). Two premises were probed before
any UI existed, and both earned their keep: a middleware can strip tools, and a frontend `setState` reaches it.

**A mode is agent state plus a middleware, never message rewriting.** `mode` is a key in the graph state; the frontend
writes it with a spread `setState` (it *replaces*), the hook mirrors the preference from
`localStorage["smart-cyto:agent-mode"]` on mount and on every change, and `agent/src/mode_middleware.py` turns it into
behaviour: Plan appends its instruction and keeps every tool, Ask appends the refusal *and* hands the handler
`request.override(tools=[], tool_choice="none")`, anything else passes through. These graphs run the **async** path, so
the override must go to an awaited handler — the first probe delegated to the sync method and the run died at the model
step with `AttributeError: 'coroutine' object has no attribute 'result'`. One source per mode: the two instructions
live in `agent/src/prompts/mode_plan.md` / `mode_ask.md`, are read once at import, and are referenced by the new
`## Modes` section of `main_sys.md` rather than duplicated in it.

**The control is an icon button joined to send.** The first pass shipped a native `<select>` and the owner rejected its
look: icon-only, seated inside the composer card immediately left of the send button, sharing an edge, `Bot` /
`ListTodo` / `MessageCircleQuestion` from lucide, round on the outer corners and square on the shared one. The send
button is CopilotKit's element, so this is a scoped override on `[data-testid="copilot-chat-input"]` — its last grid
cell reserves one button width and its own left corners are squared — commented where the next reader meets it, because
it tracks someone else's DOM. Proven by rect arithmetic rather than by eye (the seam is deliberately low-contrast):
mode `1106-1142`, send `1142-1178`, both 36×36, 22px from the card's edge. Picking a mode collapses the list and swaps
the glyph. The owner picked the icon stance from a sketch mocked on the composer's measured values and rendered with
the repo's own lucide install.

**Plan mode's protocol needed the card its original plan never built.** `propose_plan` is a frontend HITL tool
(`useHumanInTheLoop`, mirroring `use-ask-user-question.tsx`) that renders an editable plan card; the earlier
plan-mode plan specified it, was superseded before implementation, and its successor listed the card as "untouched" —
so the mode's instruction named a tool that existed nowhere. Grepping the tree for every symbol a plan names is what
caught it, and the superseded plan's own blocks supplied the code. The args schema is
`{goal, steps[2..12], assumptions, open_questions}`, the tool result is JSON `{status, plan, notes}`, and the read-only
record left after a decision lists the *returned* plan and says "Approved — <notes>" (the block specified
`Decision: {String(result)}`, which dumped the raw JSON into the transcript).

**The live gate, scored from the thread's own records instead of the transcript's prose** — the page text of the
session the app happened to have open also contained the tool names, so a naive text search reported "tools ran before
the card" while it was reading an older session. In mode `plan`, with the real request "Run the full pipeline on the
staged samples: discover, QC, cluster, annotate, then report the cluster-to-cell-type table":

- **`propose_plan` was the first tool call of the turn** — nothing ran before it — and it arrived with 7 steps;
- after editing step 1, adding an 8th step and typing a note, the result the agent received carried
  `"status":"approved"`, both edited steps and the note: the user's edits are what the agent agreed to;
- `write_todos` fired immediately after approval, then `check_mcp`, `get_seurat_object_status`, a discovery subagent
  and a clarifying question, with statuses advancing.

Two gaps measured in that run were fixed as instruction text rather than code: the result's status vocabulary is now
named (it was inferable only from raw JSON), and the approved steps are now the todos "one per step, in the user's
wording" — the agent had re-worded them, dropping the edits' own text.

Tests: agent **124 passed** — the four mode tests included, with two defects in the plan's own test block repaired (a
stub whose `override()` returned `self` cannot observe the middleware, and `str(message.content)` escapes the newlines
of a multi-line instruction, so the assertion could never match) — and the frontend suite **136 passed** across 16
files, `tsc --noEmit` clean, `npm run build` clean.

### Acceptance: the real pipeline, both modes

Two end-to-end runs of the 12-sample PBMC workflow, driven through the composer on fresh threads, one per mode.
**Plan mode forced the plan** (`propose_plan` first, before any other call) and finished in ~11 minutes with
**16 R calls, all `done`, zero errors** and no nudges. **Agent mode planned voluntarily** (`propose_plan` third,
on the tool description's own advice), did more work — 22 artifacts including the sample-table figures — and
finished in ~19 minutes with **33 R calls done and one error**: `smartcyto_run_code`, a function name the model
invented, rejected by the daemon as `Unknown function`. Both produced `seurat_object.qs2`,
`cluster_markers.csv`, `cell_types.json` and the QC report, with a clean console.

The Agent run stalled three times on the known async-subagent reconciliation wart and was nudged each time; the
planning run never stalled, which is an observation rather than a proven effect. The reaper also kept three
daemons (~4 GB) whose recorded pid no longer matched the live process — its "pid mismatch" path errs on the side
of keeping them, so cleanup after a run may need `--all` twice.

### Three stages, three subagents — and the strand, reproduced

The owner's ruling: "I need the clustering to be out of the prep, in a separate subagent and cell type annotation to
be separated in another." Clustering is iterative (a resolution sweep is re-clustered, then its labels are
re-derived) while normalize/scale/PCA are one-shot — and `run_seurat_prep` did the whole workflow in a single call,
so a clustering subagent holding that tool would have redone the prep on every re-cluster. The split therefore
needed the R side, not just prompts: `smartcyto_seurat_prep()` now ends at PCA (returning `{npcs, reductions}`) and
a new `smartcyto_seurat_cluster()` runs FindNeighbors → FindClusters per resolution → UMAP over a prepped object,
keeping the old `cluster_summary` shape and safely re-runnable. `run_seurat_clustering` is a new MCP tool (the args
doc documents both), `clustering_agent` is a new subagent, `seurat_prep_agent` is prep only, and the server's five
tools partition across the three subagents with no leakage — the only shared tool is the read-only args doc.

**Verified live**, one full pipeline in Agent mode with the tissue named in the request ("human PBMC (whole blood),
10X Genomics CellRanger"): every stage went to its own subagent — `discover_dataset_agent`, `seurat_qc_agent`,
`seurat_prep_agent`, `clustering_agent`, `celltype_annotation` — with the tissue carried into the QC, clustering and
annotation task descriptions. The annotation completed and `cell_types.json` recorded `tissue: "human PBMC / whole
blood"` and 32 labelled clusters (CD4/CD8 subsets, γδ T, MAIT, NK, classical monocytes, Tfh, Treg, plasma, naive B,
proliferating, mito-high low-quality, and honest `Unknown` for two contamination clusters) across 43,194 cells.
Suite 126 passed; the split's own tests included.

**The unfinished-looking pipeline is now a clean, isolated reproduction.** With nothing blocking, the run's records
end with three tasks `success` and the last one — `celltype_annotation` — `pending`, while that subagent's own
thread is `idle` with its work finished. The mechanism: reconciliation lives in `auto_check_async_tasks.py` and runs
"before each model call"; the parent run ends by design right after dispatching ("After launching, ALWAYS return
control"), so if the user never sends another message, nothing ever revisits the task and the UI shows a pipeline
that never finishes. An end-of-run hook cannot fix it — at run end the task is legitimately pending. The honest
fixes are a periodic server-side reconciliation, or the UI cross-checking the subagent thread before rendering
"pending". This supersedes the earlier guess that the tissue gap caused the unfinishing: that gap was real and
separate (it stalled annotation inside `get_cluster_markers`), and the missing tissue is now a prompt rule — include
tissue/organism when delegating annotation, asking the user first when it is not known.
