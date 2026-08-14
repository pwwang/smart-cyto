# Smart-Cyto — Process Log (from Aug 14, 2026)

Per user instruction: all progress from Aug 14, 2026 onward is recorded here
(instead of PROGRESS.md).

## AskUserQuestion feature (Aug 14, 2026)

**Request:** Add a tool like Claude Code's AskUserQuestion — when the agent is
unsure, it pops up options in the UI for the user to choose.

- Explored CopilotKit v2 HITL options: `useHumanInTheLoop` (tool-based) vs
  `useInterrupt` (graph-paused).
- Verified the mechanism in the installed stack: `CopilotKitMiddleware.wrap_model_call`
  (`agent/.venv/.../copilotkit/copilotkit_lg_middleware.py:452-468`) injects
  frontend tool definitions into the model's tool list — so a frontend-only
  `useHumanInTheLoop` tool reaches the deepagents main agent with **zero Python
  changes**.
- User chose **inline card in chat** over Claude-Code-style modal.
- Design: `ask_user_question(question, options[2..4])` + Skip button; main agent
  only (async subagents have no UI); no multiSelect in v1.
- Spec revision (user feedback): added an **Other** button — toggles a free-text
  input so the user can describe an option not listed; typed text is returned
  to the agent verbatim.
- Design spec written and committed: `docs/superpowers/specs/2026-08-14-ask-user-question-design.md`
- Implementation plan written: `docs/superpowers/plans/2026-08-14-ask-user-question.md`
  (4 tasks: card TDD → hook wiring → prompt guidance → e2e + docs).
- Task 1 done: `AskUserQuestionCard` component with 5 passing vitest tests.
- Task 2 done: `useAskUserQuestion` hook wired into `HomePage`; type-check clean.
- Task 3 done: main_sys.md teaches the agent when/how to use `ask_user_question`.
- Task 4 done — **e2e verified in the browser** (fresh session, real DeepSeek LLM):
  1. Agent called `ask_user_question` ("Which visualization would you like to
     see?") → inline card with 3 options + Other… + Skip rendered in chat.
  2. Clicking "Sample table bar chart" returned the choice to the agent; it
     continued ("You chose the sample table bar chart…") and ran the workflow.
  3. Q&A record stays in the transcript after answering (complete-state render).
  4. Other flow: free-typed "grayscale for publication" reached the agent
     ("The user selected grayscale for publication. I'll update the bar chart
     task to use a grayscale palette."). Submit enabled with text, disabled
     when empty (also unit-tested).
  5. Skip button: covered by unit test (not e2e'd — no extra LLM round trip).
- **E2E finding (pre-existing, unrelated to this feature):** chat rendering
  stalls when an assistant message carries multiple parallel tool calls
  (e.g. DeepSeek emitting `check_mcp` + `get_seurat_object_status` +
  `get_current_time` in one message) — live stream and restore both stop after
  the first tool result; old single-tool-call threads render fully. Root cause
  not yet investigated; needs its own ticket.

## UI consistency fixes (Aug 14, 2026)

User reported timing inconsistencies: title not renamed timely, selected
session's conversation not loading after reload. Systematic investigation
(browser repro + source tracing) found three root causes:

1. **Conversation truncated after reload** — root cause chain: the CopilotKit
   runner's `connect` replays compacted historic run events to the client
   (`InMemoryAgentRunner.connect`), and the client replaces its whole message
   list on `MESSAGES_SNAPSHOT`. The @ag-ui/langgraph adapter's snapshot
   conversion (`h()`) includes system messages and mangles/truncates
   multi-tool-call + subagent messages — so the replay clobbered the correct
   list that `loadHistory`'s `setMessages` had just set (race). Fixed at the
   source: route.ts patches `getStateAndMessagesSnapshots` to re-convert
   checkpoint messages with the app's own `langChainToAGUIMessage` (system
   messages filtered, fallback to adapter on failure) — commit `418ac08`.
   Defense in depth: loadHistory re-asserts its correct list 1.5s later when
   the client list shrank (covers stale pre-fix run histories in the current
   server process) — commit `6d5b312`.
2. **Title not renamed timely** — the auto-title middleware runs a background
   LLM call after the first exchange (can land 30-60s+ after the run starts),
   but the sidebar only refreshed at one-shot +3s/+6s timers, so the title
   usually never appeared until a manual reload. Fixed: poll sessions every
   5s until the title appears (max 60s) — verified e2e: title landed ~21s
   after the message, no manual refresh.
3. **Selected session lost on reload** — the selection lived only in React
   state; a reload always jumped to the most-recently-updated session. Fixed:
   persist the selection to localStorage (`smart-cyto:current-session`) and
   restore it on mount (fallback to most recent when gone). 3 new hook tests.

Verified in browser: session persists across reload; stale and fresh threads
render their full history; live runs render completely; auto-title lands
without manual refresh. Suite 27/27 green, `tsc --noEmit` clean.

## UI QA pass (Aug 14, 2026, afternoon)

Systematic browser QA of the whole UI after the consistency fixes
(report: `.gstack/qa-reports/qa-report-localhost-2026-08-14.md`). Three new
bugs found and fixed:

- **ISSUE-001 (high)** — agent hallucinated absolute hosts on report links
  (`http://localhost:8080/resource/...`) which bypassed the popup and opened a
  dead tab. Fixed in ChatLayout (normalize any `/resource/*.html` href to the
  frontend origin, popup always) + prompts now forbid adding host/port.
  Commits `190f647`, `c66cbba`.
- **ISSUE-002 (medium)** — attachments invisible: CopilotKit only renders its
  attachment queue in the default layout; the custom ChatLayout got no
  attachment props, so files silently attached with no queue/remove UI.
  Disabled attachments until CopilotKit exposes the queue to custom layouts.
  Commit `1986cae`.
- **ISSUE-003 (medium)** — the fixed w-96 sidebar (384px) squeezed the chat to
  zero width on mobile viewports. Sidebar hidden below `lg` breakpoint
  (proper drawer deferred). Commit `cedaaf6`.
- **Deferred (low):** no user-facing theme toggle (`toggleTheme` is agent-only).

Verified working across the board: session CRUD + empty reuse + popup
(search/select/Escape), suggestions, streaming, tool cards, report popup,
SubAgentMonitor scroll-to-chat, mobile chat usable, zero console errors.
Suite 29/29 green, `tsc --noEmit` clean.
