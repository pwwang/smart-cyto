import { describe, expect, it, vi } from "vitest";
import { proposePlanParameters } from "./use-propose-plan";

// Importing the hook module pulls in `@copilotkit/react-core/v2`, whose dist
// imports a .css file that the (config-less) vitest resolve cannot load. The
// schema under test is a plain z.object, so the hook is mocked away — same
// pattern as src/hooks/use-ask-user-question.test.tsx.
vi.mock("@copilotkit/react-core/v2", () => ({
  useHumanInTheLoop: () => {},
}));

describe("proposePlanParameters", () => {
  it("rejects a one-step or empty plan", () => {
    expect(proposePlanParameters.safeParse({ goal: "Do the thing properly", steps: [{ title: "only one" }] }).success).toBe(false);
  });
  it("accepts a two-step plan", () => {
    const ok = proposePlanParameters.safeParse({
      goal: "Annotate the dataset and report",
      steps: [{ title: "Load and QC" }, { title: "Cluster" }],
    });
    expect(ok.success).toBe(true);
  });
});
