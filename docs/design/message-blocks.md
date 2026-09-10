# Transcript message blocks — the rail

## Intent

The owner asked for cleaner session-message styling, "especially the blocks (e.g. tool call, subagent spawn)",
with the Hermes desktop app as the reference. Three stances were sketched (bare / carded / rail); the rail was
chosen, with the amendment "less rounded corners". This file records what shipped and — more importantly — the two
things the design *cannot* know and therefore does not pretend to.

## Row anatomy

`src/components/tool-rendering.tsx` renders every tool call in the transcript: it is registered as the default tool
renderer by `useDefaultRenderTool({ render })` in `src/hooks/use-generative-ui-examples.tsx`. One call is one row:

- a hairline rail down the left (`var(--border)`, 1px) so a run of calls reads as a single line;
- a 7px status dot sitting on the rail;
- the tool name in the app's monospace face, semibold;
- a dim one-line summary — never wrapped, always ellipsised;
- a chevron when the row has detail to open.

A finished row's summary is the **first line of its result** rather than its arguments, so most calls need no click;
a running row summarises its arguments instead (`npcs 30 · 3 resolutions` — scalars inline, arrays and objects
counted, `session_id` dropped because the framework injects it and it says nothing about the call).

## States

| State | Dot | Expanded? |
|---|---|---|
| running | amber, slow pulse | yes, automatically |
| done | emerald | no — the row carries the result's first line |
| failed | rose | **yes, always** — an error must be visible without a click |

Subagent spawns (`task`, `start_async_task`, or anything carrying `subagent_type`) branch off the rail: the label
keeps its `name (subagent_type)` form, a near-square `subagent` chip marks it, and the result opens in an indented
dashed group. The `anchorId` scraped from the result (`subagent-<task_id>`) is preserved — the SubAgentMonitor
scrolls to it.

## Corners

`--radius-block: 0.125rem` (2px), defined in both the light and dark token blocks of `src/app/globals.css`, applied
to every chip and detail surface in these blocks. The app's own `--radius` is 0.75rem; the rail is deliberately much
squarer, borrowing the Hermes desktop's geometry (`--radius-scalar: 0.2`). Status dots stay circular. Retuning the
whole treatment is a one-value change to this token.

## What the data cannot tell us (verified, not assumed)

Two things the Hermes blocks show are **not available here**, and both were left out rather than faked:

1. **No elapsed time.** CopilotKit v2's render props are
   `{ parameters: unknown; status: "inProgress" | "executing" | "complete"; result?: string }`
   (`@copilotkit/react-core` typings) — no timestamp, no duration, nothing to difference. The row therefore has no
   timer. Adding one would mean inventing a start time.
2. **No failure status.** There is no `failed`/`error` value in that union: a call that errored still arrives as
   `complete`. A failed row is recognised *only* from its result payload — JSON carrying `"status": "error"` or a
   string `error` field, which is the shape every MCP tool in this app returns. Requiring that exact shape is what
   keeps ordinary results from being mislabelled; a tool that reports failure some other way will render as done.

If CopilotKit later exposes a real failure status or timing, both belong here rather than in a heuristic.

## Deliberately left alone

Message bubbles, the artifact panel, the report modal and the session list keep their existing radii and styling —
this change is scoped to the transcript's tool blocks, and `--radius-block` is what a future wider sweep would reuse.
