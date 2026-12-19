import { describe, expect, it, vi, afterEach } from "vitest";
import { render, screen, cleanup, fireEvent } from "@testing-library/react";
import type { ComponentType } from "react";
import {
  AssistantMarkdown,
  AssistantMessageShell,
  UserMarkdown,
  UserMessageShell,
} from "./message-content";

// Streamdown is a third-party markdown renderer; render just the image/link
// construct each test looks for, so the assertions are about the markdown this
// app produces, not about Streamdown's formatting. Images go through the
// `components` override the app passes, as they do in Streamdown.
vi.mock("streamdown", () => ({
  Streamdown: ({
    children,
    components,
  }: {
    children: string;
    components?: Record<string, ComponentType<Record<string, unknown>>>;
  }) => {
    const text = String(children ?? "");
    const image = /!\[([^\]]*)\]\(([^)]+)\)/.exec(text);
    if (image) {
      const Img = components?.img ?? "img";
      return <Img alt={image[1]} src={image[2]} />;
    }
    const link = /\[([^\]]+)\]\(([^)]+)\)/.exec(text);
    if (link) return <a href={link[2]}>{link[1]}</a>;
    return <span data-testid="streamdown">{text}</span>;
  },
}));

const UID = "00000000000000000000000000000000";
const SID = "7c768219-4382-4171-aa5c-d8306148b7d8";
const SESSION = `/home/user/github/smart-cyto/workdir/users/${UID}/.smart-cyto/${SID}`;
const IMG = `http://localhost:3000/resource${SESSION}/seurat_analysis-output/276.png`;

afterEach(cleanup);

describe("AssistantMarkdown", () => {
  it("renders an @url: image directive as an <img> with the exact src", () => {
    render(<AssistantMarkdown content={`This image did not display: @url:\`${IMG}\``} />);

    const img = screen.getByRole("img") as HTMLImageElement;
    expect(img.getAttribute("src")).toBe(IMG);
  });

  it("renders an @url: non-image directive as a markdown link", () => {
    render(<AssistantMarkdown content={"@url:http://localhost:3000/qc_report.html"} />);

    const link = screen.getByRole("link") as HTMLAnchorElement;
    expect(link.getAttribute("href")).toBe("http://localhost:3000/qc_report.html");
  });

  it("shows a 4:3 placeholder until the image loads", () => {
    render(<AssistantMarkdown content={`Figure: @url:\`${IMG}\``} />);

    expect(screen.getByTestId("markdown-image-skeleton")).toBeTruthy();
    const img = screen.getByRole("img");
    expect(img.className).toContain("opacity-0");

    fireEvent.load(img);

    expect(screen.queryByTestId("markdown-image-skeleton")).toBeNull();
    expect(img.className).toContain("opacity-100");
  });

  it("replaces the placeholder with a fallback when the image fails", () => {
    render(<AssistantMarkdown content={`Figure: @url:\`${IMG}\``} />);

    fireEvent.error(screen.getByRole("img"));

    expect(screen.queryByTestId("markdown-image-skeleton")).toBeNull();
    expect(screen.getByText(/Figure unavailable/)).toBeTruthy();
  });
});

describe("UserMarkdown", () => {
  it("renders absolute session paths relative", () => {
    render(<UserMarkdown content={`samples.tsv: ${SESSION}/samples.tsv`} />);

    expect(screen.getByTestId("streamdown").textContent).toBe(
      "samples.tsv: samples.tsv"
    );
  });

  it("keeps the default user bubble around the text", () => {
    render(<UserMarkdown content="hello" />);

    expect(screen.getByText("hello").closest(".cpk\\:rounded-\\[18px\\]")).toBeTruthy();
  });
});

describe("UserMessageShell", () => {
  it("preserves the sticky-request markers and classes", () => {
    render(
      <UserMessageShell
        messageRenderer={<p>prompt</p>}
        toolbar={null}
        message={{ id: "u1" }}
      />
    );

    const wrapper = screen.getByTestId("copilot-user-message");
    expect(wrapper.getAttribute("data-request-id")).toBe("u1");
    expect(wrapper.getAttribute("data-message-id")).toBe("u1");
    expect(wrapper.className).toContain("copilotKitUserMessage");
    expect(wrapper.className).toContain("cpk:items-end");
  });
});

describe("AssistantMessageShell", () => {
  it("puts the toolbar inside a right-aligning wrapper", () => {
    render(
      <AssistantMessageShell
        markdownRenderer={<p>prose</p>}
        toolbar={<button type="button">copy</button>}
        toolCallsView={<div data-testid="tool-calls" />}
        toolbarVisible
        message={{ id: "a1" }}
      />
    );

    const toolbar = screen.getByRole("button", { name: "copy" });
    const wrapper = toolbar.closest('[class*="cpk:justify-end"]');
    expect(wrapper).toBeTruthy();
    expect(wrapper!.className).toContain("cpk:flex");
    expect(screen.getByTestId("copilot-assistant-message").getAttribute("data-message-id")).toBe(
      "a1"
    );
  });

  it("hides the toolbar when the slot says it is not visible", () => {
    render(
      <AssistantMessageShell
        markdownRenderer={<p>prose</p>}
        toolbar={<button type="button">copy</button>}
        toolCallsView={null}
        toolbarVisible={false}
        message={{ id: "a1" }}
      />
    );

    expect(screen.queryByRole("button", { name: "copy" })).toBeNull();
  });
});
