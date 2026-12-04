/**
 * The empty state must key off the list the transcript actually renders.
 *
 * Reported twice: a session with 119 rendered messages showed the logo and tip
 * on top of the conversation.
 *
 * The pure helper (`shouldShowEmptyState`) was never wrong. The wiring was: it
 * was fed `agent.state.messages`, which is `undefined` on a restored thread
 * even though `agent.messages` holds the history and the transcript renders it.
 * A helper test cannot catch that — it asserts the helper, not which list
 * reaches it. This file pins the wiring.
 *
 * Measured on the live app against a loaded session:
 *   - rendered message elements: 119
 *   - `agent.state.messages`: undefined
 *   - render-prop keys: messageView, input, scrollView, suggestionView
 *   - `agent.messages`: the populated list
 */

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

/**
 * Read the page source once. The wiring is a one-line choice of property, and
 * the failure mode is choosing the wrong one — which only a source-level
 * assertion catches without standing up CopilotKit's whole runtime.
 */
const page = readFileSync(join(__dirname, "..", "..", "app", "page.tsx"), "utf8");

/** The `emptyState={...}` expression passed to ChatLayout. */
function emptyStateExpression(): string {
  const start = page.indexOf("emptyState={");
  expect(start, "ChatLayout is no longer given an emptyState").toBeGreaterThan(-1);
  return page.slice(start, page.indexOf("mode={mode}", start));
}

/** The lines that compute the transcript the empty decision is based on. */
function transcriptSource(): string {
  const start = page.lastIndexOf("\n", page.indexOf("const transcript"));
  return page.slice(start, page.indexOf("emptyState={"));
}

describe("empty-state wiring", () => {
  it("decides from agent.messages", () => {
    expect(transcriptSource()).toMatch(/agent[^.\n]*\.messages/);
  });

  it("never decides from agent.state.messages", () => {
    // `state.messages` is undefined on a restored thread while the transcript is
    // populated, so basing the decision on it shows the tip over real history.
    expect(transcriptSource()).not.toMatch(/state\??\.messages/);
  });

  it("does not rely on the render props carrying messages", () => {
    // Measured: the props are messageView/input/scrollView/suggestionView only.
    expect(transcriptSource()).not.toMatch(/props\b[^)]*\.messages/);
  });

  it("gates the empty state on the shared helper", () => {
    expect(emptyStateExpression()).toMatch(/shouldShowEmptyState\(/);
  });

  it("renders nothing, not an empty node, when there are messages", () => {
    expect(emptyStateExpression()).toMatch(/:\s*null/);
  });
});
