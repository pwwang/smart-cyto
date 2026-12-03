import { describe, it, expect, vi, beforeAll, afterEach } from "vitest";
import { render, screen, fireEvent, cleanup } from "@testing-library/react";
import { ChatLayout } from "./index";
import type { AgentMode } from "@/lib/agent-mode";

beforeAll(() => {
  // jsdom doesn't implement scrollIntoView; the layout's auto-scroll effect
  // calls it on every render.
  Element.prototype.scrollIntoView = vi.fn();
});

afterEach(cleanup);

function renderLayout(href: string, mode: AgentMode = "agent") {
  render(
    <ChatLayout
      messageView={
        <div>
          <a href={href}>{href}</a>
        </div>
      }
      input={<div>input</div>}
      suggestionView={null}
      mode={mode}
      onModeChange={() => {}}
    />
  );
}

describe("ChatLayout report popup", () => {
  it("opens /resource/*.html links in the modal instead of navigating", () => {
    const href = "/resource/wdir/qc_report.html";
    renderLayout(href);

    fireEvent.click(screen.getByText(href));

    const iframe = document.querySelector("iframe");
    expect(iframe?.getAttribute("src")).toBe(href);
    expect(screen.getByText("Report")).toBeTruthy();
  });

  it("lets non-HTML resource links (e.g. plot PNGs) pass through", () => {
    const href = "/resource/wdir/plot.png";
    renderLayout(href);

    fireEvent.click(screen.getByText(href));

    expect(document.querySelector("iframe")).toBeNull();
    expect(screen.queryByText("Report")).toBeNull();
  });

  it("lets non-resource links pass through", () => {
    const href = "https://example.com/report.html";
    renderLayout(href);

    fireEvent.click(screen.getByText(href));

    expect(document.querySelector("iframe")).toBeNull();
  });

  it("opens absolute resource URLs (agent-written host) in the popup, normalized", () => {
    const href = "http://localhost:8080/resource/wdir/qc_report.html";
    renderLayout(href);

    fireEvent.click(screen.getByText(href));

    const iframe = document.querySelector("iframe");
    expect(iframe?.getAttribute("src")).toBe("/resource/wdir/qc_report.html");
  });

  it("opens same-origin absolute resource URLs in the popup too", () => {
    const href = "http://localhost:3000/resource/wdir/qc_report.html";
    renderLayout(href);

    fireEvent.click(screen.getByText(href));

    const iframe = document.querySelector("iframe");
    expect(iframe?.getAttribute("src")).toBe("/resource/wdir/qc_report.html");
  });

  it("closes the popup on Escape", () => {
    const href = "/resource/wdir/qc_report.html";
    renderLayout(href);

    fireEvent.click(screen.getByText(href));
    expect(screen.getByText("Report")).toBeTruthy();

    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByText("Report")).toBeNull();
    expect(document.querySelector("iframe")).toBeNull();
  });

  it("closes the popup via the close button", () => {
    const href = "/resource/wdir/qc_report.html";
    renderLayout(href);

    fireEvent.click(screen.getByText(href));
    fireEvent.click(screen.getByLabelText("Close report"));

    expect(screen.queryByText("Report")).toBeNull();
    expect(document.querySelector("iframe")).toBeNull();
  });

  it("renders the mode selector next to the input", () => {
    render(
      <ChatLayout
        messageView={<div />}
        input={<input aria-label="composer" />}
        suggestionView={null}
        mode="agent"
        onModeChange={() => {}}
      />,
    );
    expect(screen.getByRole("button", { name: "Agent mode: Agent" })).toBeTruthy();
  });
});
