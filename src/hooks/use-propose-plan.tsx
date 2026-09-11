"use client";

import { z } from "zod";
import { useHumanInTheLoop } from "@copilotkit/react-core/v2";
import { ListChecks } from "lucide-react";
import { PlanCard } from "@/components/plan-card";
import { decisionFrom, normalizePlan } from "@/lib/plan";

/** The args the agent must send. Kept tight: the card cannot render a vague plan. */
export const proposePlanParameters = z.object({
  goal: z.string().min(10).max(300).describe("One sentence: what the user is asking for, in the agent's words"),
  steps: z
    .array(z.object({ title: z.string().min(3).max(160), detail: z.string().max(400).optional() }))
    .min(2)
    .max(12)
    .describe("Ordered steps, each a single action the agent can carry out"),
  assumptions: z.array(z.string().max(200)).max(5).optional(),
  open_questions: z.array(z.string().max(200)).max(5).optional(),
});

/**
 * Registers the `propose_plan` frontend tool. The agent calls it before doing
 * multi-step work; the card renders in the transcript, and respond() hands the
 * edited plan back as the tool result (JSON: {status, plan, notes}).
 */
export function useProposePlan() {
  useHumanInTheLoop<z.infer<typeof proposePlanParameters>>({
    name: "propose_plan",
    description:
      "Show an editable plan to the user and wait for approval before starting multi-step work. " +
      "Call this once, early, for any request that needs more than a couple of steps. The tool result " +
      "is the plan the user approved (possibly edited) — follow THAT, not your original draft.",
    parameters: proposePlanParameters,
    render: ({ args, respond, status, result }) => {
      const plan = normalizePlan(args);
      if (status === "complete") {
        // Show what the user agreed to: the *returned* plan, and the decision in words.
        const decided = decisionFrom(result);
        const shown = decided.plan.steps.length > 0 ? decided.plan : plan;
        return (
          <div className="my-2 rounded-[var(--radius-block)] border border-[var(--border)] bg-[var(--secondary)] p-3 text-sm">
            <div className="flex items-start gap-2 font-medium text-[var(--foreground)]">
              <ListChecks className="mt-0.5 h-4 w-4 shrink-0" />
              <span>{shown.goal}</span>
            </div>
            <ol className="mt-1 list-decimal pl-5 text-xs text-[var(--muted-foreground)]">
              {shown.steps.map((s, i) => (
                <li key={i}>{s.title}</li>
              ))}
            </ol>
            <p className="mt-1 text-xs text-[var(--muted-foreground)]">
              {decided.status === "cancelled" ? "Cancelled" : "Approved"}
              {decided.notes ? ` — “${decided.notes}”` : ""}
            </p>
          </div>
        );
      }
      if (status !== "executing" || !respond) return null;
      return <PlanCard plan={plan} onDecide={respond} />;
    },
  });
}
