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
- a copy control at the right edge, revealed on hover or keyboard focus;
- a chevron when the row has detail to open.

A finished row's summary is the **first line of its result** rather than its arguments, so most calls need no click;
a running row summarises its arguments instead (`npcs 30 · 3 resolutions` — scalars inline, arrays and objects
counted, `session_id` dropped because the framework injects it and it says nothing about the call).

## Density

The rail is meant to be read as a run, so it stays close to the text it belongs to. The values, and what they were:

| | before | now |
|---|---|---|
| row padding | `py-[3px]` | `py-[5px]` (row height 22px → 26px) |
| separation between rows | — | `my-0.5` (2px; consecutive rails no longer touch) |
| name / summary / chip gap | `gap-2` | `gap-2.5` |
| summary size | `text-[11px]` | `text-[11.5px]` |
| detail box | `px-2.5 py-2`, `mt-1 mb-1.5` | `px-3 py-2.5`, `mt-1.5 mb-2` |

The separation sits on the row (`my-0.5`) rather than on a wrapping group, because `CopilotChatToolCallsView`
renders a fragment — there is no group element to put `space-y` on.

Measured on the live transcript with the density reverted in place: the first message goes 104px → 118px, a row
22px → 26px, the gap between two rows 0 → 2px, and the whole transcript 5813px → 5887px for nine calls. The name
stays 12px. No borders or fills were added — the blocks stay on the rail.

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

## Copy affordance

CopilotKit renders one copy button per assistant message, in that message's toolbar, and it rendered that toolbar
**after** the tool calls — so in a tool-heavy transcript the icon landed between two rails, where it reads as a
control on the tool block next to it while actually copying the prose above it.

The fix is the assistant-message slot's `children` render prop (`MESSAGE_VIEW` in `src/app/page.tsx`): it re-renders
the message's own bound slots — prose, toolbar, tool calls — with the toolbar above the tool-call view. Nothing is
hidden or disabled, and the prose keeps the copy button it always had.

Why that and not a suppression rule: the `copyButton` slot receives only `{ onClick }`, no message, so it cannot be
scoped to tool parts; the remaining choice was between hiding CopilotKit's button with a CSS rule keyed on its
`aria-label` and reordering it with the slot's documented override. The override is the supported route, so the CSS
rule stays unused.

One caveat comes with it: a `children` override replaces the message's wrapper element as well, and CopilotKit
renders that branch inside a `display: contents` div. The message list is a flex column, so without the box the
message's children become flex items of it and silently re-space the whole transcript. The wrapper (its classes,
`data-testid`, `data-message-id`) is therefore reproduced inside the override. Measured on the live transcript with
the toolbars moved back to the old order: the scroller's height is identical (5887px), so the reorder itself moves
nothing — only the density change above does.

Each row carries its own control, at its right edge: `name`, then one `key: value` line per argument, then the
result on a blank line, pretty-printed when it is JSON — the shape a reader pastes into an issue, never the raw
escaped payload. It ticks for 1.5s, and stays on the copy icon when the clipboard refuses rather than ticking over
nothing. It is `opacity-0` until the row is hovered or keyboard focus is inside it; the space it takes is reserved,
so the summary ellipsises about two characters earlier than it otherwise would, and the row never reflows when the
cursor crosses it.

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

## Type

The faces, sizes and metric rules these blocks sit in — body 15px, JetBrains Mono throughout, and
why inline code is sized relative to its paragraph — are in
[typography.md](typography.md).

## Deliberately left alone

Message bubbles, the artifact panel, the report modal and the session list keep their existing radii and styling —
this change is scoped to the transcript's tool blocks, and `--radius-block` is what a future wider sweep would reuse.
The assistant-message override in `src/app/page.tsx` only moves the toolbar within the message; the prose and the
message blocks themselves are unchanged.
