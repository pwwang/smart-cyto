"use client";

import { useState } from "react";
import { HelpCircle } from "lucide-react";
import { z } from "zod";
import { useHumanInTheLoop } from "@copilotkit/react-core/v2";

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
    render: ({ args, respond, status, result }) => {
      if (status === "complete") {
        // Keep the question and the user's answer visible in the transcript
        // after the run — returning null here would make both vanish.
        return (
          <div className="my-2 rounded-lg border border-[var(--border)] bg-[var(--secondary)] p-3 text-sm">
            <div className="flex items-start gap-2 font-medium text-[var(--foreground)]">
              <HelpCircle className="mt-0.5 h-4 w-4 shrink-0" />
              <span>{args.question}</span>
            </div>
            <div className="mt-1 text-[var(--muted-foreground)]">
              Answer: {String(result)}
            </div>
          </div>
        );
      }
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
