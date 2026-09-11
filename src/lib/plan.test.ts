import { describe, expect, it } from "vitest";
import { MAX_PLAN_STEPS, decisionFrom, normalizePlan, planResult } from "./plan";

const draft = {
  goal: "Annotate the 12-sample PBMC dataset",
  steps: [
    { title: "Load and QC the samples", detail: "delegate to the QC subagent" },
    { title: "Cluster and annotate", detail: "prep subagent, resolution 0.5" },
    { title: "Report the composition", detail: "per Group, Control vs CT vs NC" },
  ],
  assumptions: ["the 12 CellRanger dirs are already staged"],
  open_questions: ["exclude the high-mitochondrial cluster?"],
};

describe("normalizePlan", () => {
  it("keeps goal, steps and notes, numbering the steps 1-based", () => {
    const plan = normalizePlan(draft);
    expect(plan.goal).toBe(draft.goal);
    expect(plan.steps.map((s) => s.title)).toEqual([
      "Load and QC the samples",
      "Cluster and annotate",
      "Report the composition",
    ]);
    expect(plan.assumptions).toHaveLength(1);
    expect(plan.openQuestions).toHaveLength(1);
  });

  it("drops empty steps and trims", () => {
    const plan = normalizePlan({ goal: "  g  ", steps: [{ title: " a " }, { title: "   " }] });
    expect(plan.goal).toBe("g");
    expect(plan.steps).toEqual([{ title: "a", detail: "" }]);
  });

  it("caps the number of steps", () => {
    const many = { goal: "g", steps: Array.from({ length: MAX_PLAN_STEPS + 5 }, (_, i) => ({ title: `s${i}` })) };
    expect(normalizePlan(many).steps).toHaveLength(MAX_PLAN_STEPS);
  });

  it("tolerates a malformed draft instead of throwing", () => {
    expect(normalizePlan(null as unknown).steps).toEqual([]);
    expect(normalizePlan({} as unknown).goal).toBe("");
  });
});

describe("planResult", () => {
  it("serialises the approved plan as JSON the agent can parse", () => {
    const payload = JSON.parse(planResult("approved", normalizePlan(draft)));
    expect(payload.status).toBe("approved");
    expect(payload.plan.steps).toHaveLength(3);
  });

  it("carries a cancellation reason", () => {
    const payload = JSON.parse(planResult("cancelled", normalizePlan(draft), "do it as one step"));
    expect(payload.status).toBe("cancelled");
    expect(payload.notes).toBe("do it as one step");
  });
});

describe("decisionFrom", () => {
  it("reads the returned plan, not the draft the model wrote", () => {
    const edited = planResult("approved", { goal: "g", steps: [{ title: "as approved", detail: "" }], assumptions: [], openQuestions: [] }, "go");
    const d = decisionFrom(edited);
    expect(d.status).toBe("approved");
    expect(d.plan.steps.map((s) => s.title)).toEqual(["as approved"]);
    expect(d.notes).toBe("go");
  });

  it("carries a cancellation", () => {
    const d = decisionFrom(planResult("cancelled", { goal: "g", steps: [], assumptions: [], openQuestions: [] }));
    expect(d.status).toBe("cancelled");
    expect(d.plan.steps).toEqual([]);
  });

  it("survives a result that is not ours", () => {
    const d = decisionFrom("not json at all");
    expect(d.status).toBe("unknown");
    expect(d.notes).toBe("not json at all");
  });
});
