# AskUserQuestion Feature — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give the agent an `ask_user_question` tool (like Claude Code's AskUserQuestion) that renders an inline question card with options in the chat; the user's choice flows back to the agent as the tool result.

**Architecture:** CopilotKit v2 `useHumanInTheLoop` registers the tool on the frontend; the agent's `CopilotKitMiddleware` injects frontend tool definitions into the model's tool list (verified in `copilotkit_lg_middleware.py:452-468`), so no Python code changes are needed. When the LLM calls the tool, execution routes to the browser, the render function shows the card, and `respond(answer)` returns the answer to the agent.

**Tech Stack:** Next.js 16 + React 19 + TailwindCSS 4, `@copilotkit/react-core/v2` (`useHumanInTheLoop`), zod, vitest + @testing-library/react, lucide-react.

**Spec:** `docs/superpowers/specs/2026-08-14-ask-user-question-design.md`

**Status:** implemented + e2e verified (commits `822e62c`, `553af9f`, `9dc20c4`, `15ec17d`, docs `562a8c5`); docs synced 2026-09-09. One deviation from Task 2's snippet: the shipped `render` keeps a compact Q&A record in the `complete` state (`9dc20c4`) — returning `null` made the answered question vanish from the transcript.

---

## File map

| File | Action | Responsibility |
|------|--------|----------------|
| `src/hooks/use-ask-user-question.tsx` | Create | `AskUserQuestionCard` (pure UI card) + `useAskUserQuestion` hook (HITL registration) |
| `src/hooks/use-ask-user-question.test.tsx` | Create | vitest tests for the card |
| `src/app/page.tsx` | Modify | call `useAskUserQuestion()` |
| `agent/src/prompts/main_sys.md` | Modify | teach the agent when/how to ask |
| `PROCESS-Sept.md`, `CLAUDE.md` | Modify | progress log + docs sync |

---

### Task 1: AskUserQuestionCard component (TDD)

**Files:**
- Create: `src/hooks/use-ask-user-question.test.tsx`
- Create: `src/hooks/use-ask-user-question.tsx`

- [x] **Step 1: Write the failing test**

Create `src/hooks/use-ask-user-question.test.tsx`:

```tsx
import { describe, it, expect, vi } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import { AskUserQuestionCard } from "./use-ask-user-question";

const options = ["Seurat object", "Sample table"];

function renderCard(onAnswer = vi.fn()) {
  render(
    <AskUserQuestionCard
      question="Which dataset should I analyze?"
      options={options}
      onAnswer={onAnswer}
    />
  );
  return onAnswer;
}

describe("AskUserQuestionCard", () => {
  it("renders the question, options, Other, and Skip", () => {
    renderCard();

    expect(screen.getByText("Which dataset should I analyze?")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Seurat object" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Sample table" })).toBeTruthy();
    expect(screen.getByRole("button", { name: /Other/ })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Skip" })).toBeTruthy();
  });

  it("calls onAnswer with the clicked option", () => {
    const onAnswer = renderCard();

    fireEvent.click(screen.getByRole("button", { name: "Sample table" }));

    expect(onAnswer).toHaveBeenCalledWith("Sample table");
  });

  it("calls onAnswer with the skip string on Skip", () => {
    const onAnswer = renderCard();

    fireEvent.click(screen.getByRole("button", { name: "Skip" }));

    expect(onAnswer).toHaveBeenCalledWith("User skipped this question.");
  });

  it("Other reveals a text input and submits the trimmed text", () => {
    const onAnswer = renderCard();

    fireEvent.click(screen.getByRole("button", { name: /Other/ }));
    const input = screen.getByPlaceholderText(/Describe your own option/);
    fireEvent.change(input, { target: { value: "  a third dataset  " } });
    fireEvent.click(screen.getByRole("button", { name: "Submit" }));

    expect(onAnswer).toHaveBeenCalledWith("a third dataset");
  });

  it("Submit is disabled while the Other text is empty", () => {
    renderCard();

    fireEvent.click(screen.getByRole("button", { name: /Other/ }));

    const submit = screen.getByRole("button", { name: "Submit" }) as HTMLButtonElement;
    expect(submit.disabled).toBe(true);
  });
});
```

- [x] **Step 2: Run the test to verify it fails**

Run: `npx vitest run src/hooks/use-ask-user-question.test.tsx`
Expected: FAIL — `Cannot find module './use-ask-user-question'`

- [x] **Step 3: Implement the card component**

Create `src/hooks/use-ask-user-question.tsx` with just the card for now (the hook is added in Task 2):

```tsx
"use client";

import { useState } from "react";
import { HelpCircle } from "lucide-react";

export interface AskUserQuestionCardProps {
  question: string;
  options: string[];
  onAnswer: (answer: string) => void;
}

/**
 * Inline question card rendered when the agent calls the
 * `ask_user_question` frontend tool. The chosen option (or typed "Other"
 * text) is passed back to the agent via onAnswer → respond().
 */
export function AskUserQuestionCard({
  question,
  options,
  onAnswer,
}: AskUserQuestionCardProps) {
  const [otherOpen, setOtherOpen] = useState(false);
  const [otherText, setOtherText] = useState("");

  const submitOther = () => {
    if (!otherText.trim()) return;
    onAnswer(otherText.trim());
  };

  return (
    <div className="my-2 rounded-lg border border-[var(--border)] bg-[var(--secondary)] p-3">
      <div className="flex items-start gap-2 text-sm font-medium text-[var(--foreground)]">
        <HelpCircle className="mt-0.5 h-4 w-4 shrink-0" />
        <span>{question}</span>
      </div>
      <div className="mt-2 flex flex-wrap gap-2">
        {options.map((opt) => (
          <button
            key={opt}
            type="button"
            onClick={() => onAnswer(opt)}
            className="rounded-md border border-[var(--border)] bg-[var(--background)] px-3 py-1 text-sm text-[var(--foreground)] transition-colors hover:border-[var(--foreground)]"
          >
            {opt}
          </button>
        ))}
        <button
          type="button"
          onClick={() => setOtherOpen(!otherOpen)}
          className="rounded-md border border-dashed border-[var(--border)] bg-transparent px-3 py-1 text-sm text-[var(--muted-foreground)] transition-colors hover:text-[var(--foreground)]"
        >
          Other…
        </button>
        <button
          type="button"
          onClick={() => onAnswer("User skipped this question.")}
          className="rounded-md px-3 py-1 text-sm text-[var(--muted-foreground)] transition-colors hover:text-[var(--foreground)]"
        >
          Skip
        </button>
      </div>
      {otherOpen && (
        <div className="mt-2 flex gap-2">
          <input
            autoFocus
            type="text"
            value={otherText}
            onChange={(e) => setOtherText(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && submitOther()}
            placeholder="Describe your own option…"
            className="min-w-0 flex-1 rounded-md border border-[var(--border)] bg-[var(--background)] px-2 py-1 text-sm text-[var(--foreground)] placeholder:text-[var(--muted-foreground)] focus:border-[var(--foreground)] focus:outline-none"
          />
          <button
            type="button"
            onClick={submitOther}
            disabled={!otherText.trim()}
            className="rounded-md border border-[var(--border)] bg-[var(--background)] px-3 py-1 text-sm text-[var(--foreground)] disabled:opacity-50"
          >
            Submit
          </button>
        </div>
      )}
    </div>
  );
}
```

- [x] **Step 4: Run the test to verify it passes**

Run: `npx vitest run src/hooks/use-ask-user-question.test.tsx`
Expected: 5 tests PASS

- [x] **Step 5: Commit**

```bash
git add src/hooks/use-ask-user-question.tsx src/hooks/use-ask-user-question.test.tsx
git commit -m "$(cat <<'EOF'
feat: add AskUserQuestionCard component with tests

Co-Authored-By: Claude <noreply@anthropic.com>
EOF
)"
```

---

### Task 2: useAskUserQuestion hook + page.tsx wiring

**Files:**
- Modify: `src/hooks/use-ask-user-question.tsx` (append hook below the card)
- Modify: `src/app/page.tsx` (import + one call)

- [x] **Step 1: Add the hook to `src/hooks/use-ask-user-question.tsx`**

Append below the `AskUserQuestionCard` (and add the imports to the top of the file):

```tsx
import { z } from "zod";
import { useHumanInTheLoop } from "@copilotkit/react-core/v2";

/**
 * Registers the `ask_user_question` frontend tool. CopilotKit forwards the
 * tool schema to the LangGraph agent (via CopilotKitMiddleware); when the
 * agent calls it, the call is executed in the browser: the card renders and
 * respond() returns the user's answer to the agent as the tool result.
 */
export function useAskUserQuestion() {
  useHumanInTheLoop<{ question: string; options: string[] }>({
    name: "ask_user_question",
    description:
      "Ask the user a multiple-choice question when you are unsure about " +
      "something and the user's answer determines what to do next.",
    parameters: z.object({
      question: z.string().describe("The question to ask the user"),
      options: z
        .array(z.string())
        .min(2)
        .max(4)
        .describe("2-4 short, distinct options for the user to choose from"),
    }),
    render: ({ args, respond, status }) => {
      if (status !== "executing" || !respond) return null;
      return (
        <AskUserQuestionCard
          question={args.question}
          options={args.options}
          onAnswer={respond}
        />
      );
    },
  });
}
```

- [x] **Step 2: Call the hook in `src/app/page.tsx`**

In [page.tsx](src/app/page.tsx), next to the other hook calls in `HomePage`:

```tsx
import { useAskUserQuestion } from "@/hooks/use-ask-user-question";
```

and inside `HomePage`, right after `useSuggestions();` (line 15):

```tsx
  useAskUserQuestion();
```

- [x] **Step 3: Type-check the build**

Run: `npx tsc --noEmit`
Expected: no errors

- [x] **Step 4: Run the full frontend test suite**

Run: `npm test`
Expected: all suites PASS (existing + the 5 new tests)

- [x] **Step 5: Commit**

```bash
git add src/hooks/use-ask-user-question.tsx src/app/page.tsx
git commit -m "$(cat <<'EOF'
feat: wire ask_user_question HITL tool into the frontend

Co-Authored-By: Claude <noreply@anthropic.com>
EOF
)"
```

---

### Task 3: Agent prompt guidance

**Files:**
- Modify: `agent/src/prompts/main_sys.md`

- [x] **Step 1: Add an "Asking the user" bullet under `### General`**

In [main_sys.md](agent/src/prompts/main_sys.md), after the `- Check if the MCP server is configured` bullet (line 44), add:

```markdown
- **Ask the user** — when you are unsure about something the user hasn't
  specified and the answer changes what you do (dataset choice, plot type,
  QC parameters, clustering resolution, grouping column, …), call the
  `ask_user_question` tool with 2-4 short, distinct options instead of
  guessing. The user picks one in the chat UI; the choice comes back to you
  as the tool result, and you proceed with it.
```

- [x] **Step 2: Add a constraint**

In the `## Constraints` list (after the "Never claim a tool exists" bullet, line 146), add:

```markdown
- **Ask only when it matters.** Never ask about things the user already
  stated, never ask trivial questions, and prefer sensible defaults when the
  stakes are low (mention the default you chose).
```

- [x] **Step 3: Sanity-check the file**

Run: `git diff agent/src/prompts/main_sys.md`
Expected: only the two additions above

- [x] **Step 4: Commit**

```bash
git add agent/src/prompts/main_sys.md
git commit -m "$(cat <<'EOF'
feat: teach main agent to ask the user via ask_user_question

Co-Authored-By: Claude <noreply@anthropic.com>
EOF
)"
```

---

### Task 4: Manual e2e verification + docs sync

**Files:**
- Modify: `PROCESS-Sept.md`, `CLAUDE.md`

- [x] **Step 1: Restart both dev servers** (the agent reads `main_sys.md` at startup)

Run: `npm run dev` (in a terminal/background; kills any existing `langgraph dev` and Next.js dev on :3000/:8123 first)
Expected: Next.js on :3000 and LangGraph agent on :8123 healthy

- [x] **Step 2: Manual chat test**

In the UI, create a new session and send a deliberately ambiguous request, e.g.
"I want to visualize my data" (with a dataset already discovered). Expected:

1. The agent eventually calls `ask_user_question` — an inline card appears in the chat with the question + option buttons + Other + Skip.
2. Click an option → the card closes and the agent continues, using that option in its response.
3. Repeat with Other → text input appears; submit → agent continues with the typed text.
4. Repeat with Skip → agent acknowledges and proceeds without an answer.

- [x] **Step 3: Record progress in `PROCESS-Sept.md`**

Append under the AskUserQuestion section: implementation summary (commits, files), e2e verification results, and the skip/other behaviors observed.

- [x] **Step 4: Sync CLAUDE.md**

Two short edits:
1. In the agent tools table (`agent/main.py` section): add a row —
   `| ask_user_question (frontend HITL tool) | Pops up an inline question card with options in the chat; the user's choice returns as the tool result |`
2. In the Frontend layout section, after the `SubAgentMonitor` bullet: add —
   `- useAskUserQuestion (src/hooks/use-ask-user-question.tsx): registers the ask_user_question HITL tool via useHumanInTheLoop; renders the inline AskUserQuestionCard`

- [x] **Step 5: Commit**

```bash
git add PROCESS-Sept.md CLAUDE.md
git commit -m "$(cat <<'EOF'
docs: record ask_user_question e2e verification and sync CLAUDE.md

Co-Authored-By: Claude <noreply@anthropic.com>
EOF
)"
```

---

## Self-review notes (checked by plan author)

- **Spec coverage:** card+Other+Skip (Task 1), hook registration (Task 2), prompt guidance (Task 3), manual e2e + docs (Task 4) — all spec requirements covered. `useHumanInTheLoop` render props verified against installed types (`ExecutingStateWait`: `args`, `respond`, `status`; `respond: undefined` outside "executing" — the `status !== "executing" || !respond` guard matches).
- **Type consistency:** `AskUserQuestionCardProps` used identically in Task 1 tests and Task 2 hook; `useAskUserQuestion` name consistent across files.
- **No placeholders:** all code shown in full; test expectations concrete.
