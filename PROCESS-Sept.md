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
