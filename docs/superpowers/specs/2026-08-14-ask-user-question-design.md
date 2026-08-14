# AskUserQuestion Feature — Design Spec

**Date:** 2026-08-14 · **Status:** design approved by user · **Branch:** copilotkit

## Goal

Give the agent an `ask_user_question` tool (à la Claude Code's AskUserQuestion):
when it is unsure about something, it calls the tool and the UI pops up options
for the user to choose. The chosen answer is returned to the agent as the tool
result and the run continues. User-selected UI: **inline card in the chat**
(not a modal).

## Mechanism

CopilotKit v2 `useHumanInTheLoop` — the documented tool-based human-in-the-loop
pattern:

1. The frontend registers a tool named `ask_user_question` via
   `useHumanInTheLoop` (from `@copilotkit/react-core/v2`, already installed).
2. Tool definitions are forwarded to the agent through the AG-UI protocol.
   Verified: `CopilotKitMiddleware.wrap_model_call`
   (`agent/.venv/.../copilotkit/copilotkit_lg_middleware.py:452-468`) merges
   frontend tools from `request.state["copilotkit"]["actions"]` into the
   model's tool list.
3. When the LLM calls the tool, execution is routed to the browser (not the
   LangGraph server): the `render` function shows the inline question card.
4. The user clicks an option → `respond(answer)` → the answer goes back to the
   agent as the tool result → the ReAct loop continues.

This path is already proven in this app: the A2UI `render_a2ui` tool is itself a
frontend-registered tool the deepagents agent calls through the same mechanism.

**Rejected alternative — `useInterrupt` (graph-paused):** requires a Python
tool calling `langgraph.interrupt()` inside the deepagents wrapper (undocumented
interplay), plus resume via `command.resume` through this app's three
`runAgentStream`/`dispatchEvent` monkey-patches in route.ts. More moving parts,
same UX.

**Rejected alternative — server tool + result marker:** the agent wouldn't
actually wait for the answer; it would have to arrive as a new user message,
breaking the flow.

## Tool contract

```
ask_user_question(question: string, options: string[2..4])
```

- One question per call; single-select.
- `options` limited to 2–4 (zod `.min(2).max(4)` + description guidance).
- **Skip** button responds with `"User skipped this question."` so the run is
  never left hanging.
- **Other** button: toggles a free-text input in the card; submitting responds
  with the typed text verbatim, so the user can describe an option not listed.
  Submit is disabled while the text is empty/whitespace.

Deliberate cuts (v1):

- No `multiSelect` — the user can type "both" as a follow-up chat message.
- Main agent only. Async subagents (`seurat_qc_agent`, `seurat_prep_agent`)
  run in the background with no UI; a HITL call there would hang forever.
  Known limitation; revisit only if subagents ever become interactive.

## Components

### Frontend

- **New:** `src/hooks/use-ask-user-question.tsx` — the `useHumanInTheLoop`
  registration plus the inline question card render:
  - `render({ args, respond, status })` → `null` unless `status === "executing"`
    and `respond` is defined (docs pattern).
  - Card shows `args.question`, one button per `args.options`, an **Other**
    button (toggles a text input + submit, responds with the typed text), and
    **Skip** (responds with the skip string).
  - Styled with the app's Tailwind + theme vars (`--border`, `--secondary`…),
    matching existing components.
- **Edit:** `src/app/page.tsx` — one line: call `useAskUserQuestion()` next to
  the existing `useGenerativeUIExamples()` call.

### Agent

- **Edit:** `agent/src/prompts/main_sys.md` — new short section:
  - When unsure about something the user hasn't specified (dataset choice,
    plot type, QC parameters, cluster resolutions, …), call
    `ask_user_question` with 2–4 concise, distinct options instead of guessing.
  - Never ask about things the user already stated; never ask trivial
    questions; prefer sensible defaults when the stakes are low.

No Python code changes.

## Error handling

- `respond` undefined or `inProgress` → render nothing (brief pre-execution
  state).
- `complete` → render a compact Q&A record (question + the answer string) so
  the exchange stays visible in the transcript. Returning null here would make
  both the question and the answer vanish, since the named HITL renderer
  shadows the default tool card.
- User sends a chat message while a question is pending → the app's
  `AutoStopAgentRunner` stops the in-flight run, aborting the pending question
  (the new message starts a fresh run instead of queueing). No custom handling
  in v1.
- Skip always available so a question never deadlocks the run.

## Testing

- **Unit:** one new vitest test next to the existing frontend suite — renders
  the card, asserts question + options + Other + Skip appear, clicking an
  option calls `respond` with that option, Skip calls `respond` with the skip
  string, and Other reveals a text input whose submit calls `respond` with the
  typed text.
- **Manual e2e:** dev servers up, ask something ambiguous in chat → card
  appears inline → click option → agent continues using the answer.

## Docs

- Progress recorded in `PROCESS-Sept.md` (per user instruction).
- CLAUDE.md synced after implementation (tool registration note in frontend
  layout section + agent table).
