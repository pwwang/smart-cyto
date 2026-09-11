import { describe, expect, it } from "vitest";
import { AGENT_MODES, DEFAULT_MODE, MODE_LABELS, nextModeFromMessage } from "./agent-mode";

describe("the mode set", () => {
  it("is exactly Agent, Plan and Ask, with Agent as the default", () => {
    expect([...AGENT_MODES]).toEqual(["agent", "plan", "ask"]);
    expect(DEFAULT_MODE).toBe("agent");
    expect(Object.values(MODE_LABELS)).toEqual(["Agent", "Plan", "Ask"]);
  });
});

describe("nextModeFromMessage", () => {
  it("leaves the mode alone for ordinary messages", () => {
    for (const mode of AGENT_MODES) expect(nextModeFromMessage(mode, "QC the samples please")).toBe(mode);
  });

  it("drops out of Plan when the user explicitly says to run or execute", () => {
    for (const text of ["run it", "Run", "execute", "execute the plan", "go ahead", "do it", "start", "proceed"]) {
      expect(nextModeFromMessage("plan", text)).toBe("agent");
    }
  });

  it("only the first word counts, so a question is not an instruction", () => {
    expect(nextModeFromMessage("plan", "can you run it?")).toBe("plan");
    expect(nextModeFromMessage("plan", "what would running it do?")).toBe("plan");
  });

  it("never changes Ask mode on its own", () => {
    expect(nextModeFromMessage("ask", "run it")).toBe("ask");
  });
});
