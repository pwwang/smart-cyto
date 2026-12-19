import { describe, it, expect, vi, beforeAll, afterEach } from "vitest";
import { useEffect, useState } from "react";
import { render, screen, fireEvent, cleanup, waitFor, act } from "@testing-library/react";
import { ChatLayout } from "./index";
import type { AgentMode } from "@/lib/agent-mode";

beforeAll(() => {
  // jsdom doesn't implement scrollIntoView; the layout's auto-scroll effect
  // calls it on every render.
  Element.prototype.scrollIntoView = vi.fn();
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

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

describe("ChatLayout earlier messages pagination & notice", () => {
  it("hides the Load earlier messages control when hasMore is false", () => {
    render(
      <ChatLayout
        messageView={<div>messages</div>}
        input={<div>input</div>}
        suggestionView={null}
        hasMore={false}
        mode="agent"
        onModeChange={() => {}}
      />,
    );
    expect(screen.queryByRole("button", { name: /Load earlier messages/i })).toBeNull();
  });

  it("disables the button while loadingEarlier is true", () => {
    render(
      <ChatLayout
        messageView={<div>messages</div>}
        input={<div>input</div>}
        suggestionView={null}
        hasMore={true}
        loadingEarlier={true}
        onLoadEarlier={() => {}}
        mode="agent"
        onModeChange={() => {}}
      />,
    );
    const btn = screen.getByRole("button", { name: /Loading earlier messages/i }) as HTMLButtonElement;
    expect(btn.disabled).toBe(true);
  });

  it("renders a muted compaction notice above the transcript when provided", () => {
    const note = "Earlier messages were compacted; showing the most recent saved transcript.";
    render(
      <ChatLayout
        messageView={<div>messages</div>}
        input={<div>input</div>}
        suggestionView={null}
        notice={note}
        mode="agent"
        onModeChange={() => {}}
      />,
    );
    expect(screen.getByText(note)).toBeTruthy();
  });

  it("clicks Load earlier messages, prepends older messages, and preserves scroll offset", () => {
    const onLoad = vi.fn();
    let simulatedScrollHeight = 500;

    function Harness() {
      const [items, setItems] = useState(["msg-3", "msg-4"]);
      return (
        <ChatLayout
          messageView={
            <div data-testid="msg-list">
              {items.map((id) => (
                <div key={id}>{id}</div>
              ))}
            </div>
          }
          input={<div>input</div>}
          suggestionView={null}
          hasMore={true}
          onLoadEarlier={() => {
            onLoad();
            simulatedScrollHeight = 900;
            setItems((prev) => ["msg-1", "msg-2", ...prev]);
          }}
          mode="agent"
          onModeChange={() => {}}
        />
      );
    }

    const { container } = render(<Harness />);
    const scroller = container.querySelector(".overflow-y-auto") as HTMLDivElement;
    expect(scroller).toBeTruthy();

    Object.defineProperty(scroller, "scrollHeight", {
      configurable: true,
      get: () => simulatedScrollHeight,
    });
    Object.defineProperty(scroller, "clientHeight", {
      configurable: true,
      get: () => 400,
    });
    scroller.scrollTop = 40;

    fireEvent.click(screen.getByRole("button", { name: "Load earlier messages" }));

    expect(onLoad).toHaveBeenCalledTimes(1);
    const listText = screen.getByTestId("msg-list").textContent;
    expect(listText).toBe("msg-1msg-2msg-3msg-4");
    // Scroll position preserved: original scrollTop (40) + height delta (900 - 500 = 400)
    expect(scroller.scrollTop).toBe(440);
  });

  it("triggers onLoadEarlier once when scrolled to scrollTop 0 with hasMore", () => {
    const onLoadEarlier = vi.fn();
    const { container } = render(
      <ChatLayout
        messageView={<div>messages</div>}
        input={<div>input</div>}
        suggestionView={null}
        hasMore={true}
        loadingEarlier={false}
        onLoadEarlier={onLoadEarlier}
        mode="agent"
        onModeChange={() => {}}
      />
    );
    const scroller = container.querySelector(".overflow-y-auto") as HTMLDivElement;
    scroller.scrollTop = 0;

    fireEvent.scroll(scroller);

    expect(onLoadEarlier).toHaveBeenCalledTimes(1);
  });

  it("does not trigger onLoadEarlier on scroll when hasMore is false, loadingEarlier is true, or scrollTop is 400", () => {
    const onLoadEarlier = vi.fn();
    const { container, rerender } = render(
      <ChatLayout
        messageView={<div>messages</div>}
        input={<div>input</div>}
        suggestionView={null}
        hasMore={false}
        loadingEarlier={false}
        onLoadEarlier={onLoadEarlier}
        mode="agent"
        onModeChange={() => {}}
      />
    );
    const scroller = container.querySelector(".overflow-y-auto") as HTMLDivElement;

    // hasMore = false
    scroller.scrollTop = 0;
    fireEvent.scroll(scroller);
    expect(onLoadEarlier).not.toHaveBeenCalled();

    // loadingEarlier = true
    rerender(
      <ChatLayout
        messageView={<div>messages</div>}
        input={<div>input</div>}
        suggestionView={null}
        hasMore={true}
        loadingEarlier={true}
        onLoadEarlier={onLoadEarlier}
        mode="agent"
        onModeChange={() => {}}
      />
    );
    scroller.scrollTop = 0;
    fireEvent.scroll(scroller);
    expect(onLoadEarlier).not.toHaveBeenCalled();

    // scrollTop = 400 (beyond 200px threshold)
    rerender(
      <ChatLayout
        messageView={<div>messages</div>}
        input={<div>input</div>}
        suggestionView={null}
        hasMore={true}
        loadingEarlier={false}
        onLoadEarlier={onLoadEarlier}
        mode="agent"
        onModeChange={() => {}}
      />
    );
    scroller.scrollTop = 400;
    fireEvent.scroll(scroller);
    expect(onLoadEarlier).not.toHaveBeenCalled();
  });

  it("ignores a second scroll event before the prepend settles", () => {
    const onLoadEarlier = vi.fn();
    const { container } = render(
      <ChatLayout
        messageView={<div>messages</div>}
        input={<div>input</div>}
        suggestionView={null}
        hasMore={true}
        loadingEarlier={false}
        onLoadEarlier={onLoadEarlier}
        mode="agent"
        onModeChange={() => {}}
      />
    );
    const scroller = container.querySelector(".overflow-y-auto") as HTMLDivElement;
    scroller.scrollTop = 0;

    fireEvent.scroll(scroller);
    fireEvent.scroll(scroller);

    expect(onLoadEarlier).toHaveBeenCalledTimes(1);
  });

  it("does not start a page load from the programmatic scroll that jumps to a clicked prompt", async () => {
    const onLoadEarlier = vi.fn();
    const onScrollToHandled = vi.fn();
    const messageView = (
      <div>
        <div data-request-id="req-1">first prompt</div>
        <div data-request-id="req-2">second prompt</div>
      </div>
    );

    const { container, rerender } = render(
      <ChatLayout
        messageView={messageView}
        input={<div>input</div>}
        suggestionView={null}
        hasMore={true}
        onLoadEarlier={onLoadEarlier}
        scrollToId={null}
        onScrollToHandled={onScrollToHandled}
        mode="agent"
        onModeChange={() => {}}
      />
    );
    const scroller = container.querySelector(".overflow-y-auto") as HTMLDivElement;
    const target = scroller.querySelector('[data-request-id="req-1"]') as HTMLElement;

    scroller.scrollTop = 300;
    scroller.getBoundingClientRect = () =>
      ({ top: 50, bottom: 550, height: 500, left: 0, right: 600, width: 600, x: 0, y: 50, toJSON: () => ({}) }) as DOMRect;
    target.getBoundingClientRect = () =>
      ({ top: -100, bottom: -40, height: 60, left: 0, right: 600, width: 600, x: 0, y: -100, toJSON: () => ({}) }) as DOMRect;

    rerender(
      <ChatLayout
        messageView={messageView}
        input={<div>input</div>}
        suggestionView={null}
        hasMore={true}
        onLoadEarlier={onLoadEarlier}
        scrollToId="req-1"
        onScrollToHandled={onScrollToHandled}
        mode="agent"
        onModeChange={() => {}}
      />
    );
    // The first pass scrolls but does not report completion; the next commit
    // verifies the target settled at its intended position.
    expect(scroller.scrollTop).toBe(142);
    expect(onScrollToHandled).not.toHaveBeenCalled();

    // The jump's own scroll event reaches the top of the scroller while the
    // jump is still settling — it must not be mistaken for the reader
    // scrolling up to the previous page.
    scroller.scrollTop = 0;
    fireEvent.scroll(scroller);
    expect(onLoadEarlier).not.toHaveBeenCalled();

    target.getBoundingClientRect = () =>
      ({ top: 58, bottom: 118, height: 60, left: 0, right: 600, width: 600, x: 0, y: 58, toJSON: () => ({}) }) as DOMRect;
    rerender(
      <ChatLayout
        messageView={messageView}
        input={<div>input</div>}
        suggestionView={null}
        hasMore={true}
        onLoadEarlier={onLoadEarlier}
        scrollToId="req-1"
        onScrollToHandled={onScrollToHandled}
        mode="agent"
        onModeChange={() => {}}
      />
    );
    await waitFor(() => expect(onScrollToHandled).toHaveBeenCalledTimes(1));
  });

  it("scrolls matching [data-request-id] node to offset - 8 when scrollToId is set and calls onScrollToHandled once", async () => {
    const onScrollToHandled = vi.fn();
    const messageView = (
      <div>
        <div data-request-id="req-1">first prompt</div>
        <div data-request-id="req-2">second prompt</div>
      </div>
    );

    const { container, rerender } = render(
      <ChatLayout
        messageView={messageView}
        input={<div>input</div>}
        suggestionView={null}
        scrollToId={null}
        onScrollToHandled={onScrollToHandled}
        mode="agent"
        onModeChange={() => {}}
      />
    );
    const scroller = container.querySelector(".overflow-y-auto") as HTMLDivElement;
    const target = scroller.querySelector('[data-request-id="req-1"]') as HTMLElement;

    scroller.scrollTop = 300;
    scroller.getBoundingClientRect = () =>
      ({ top: 50, bottom: 550, height: 500, left: 0, right: 600, width: 600, x: 0, y: 50, toJSON: () => ({}) }) as DOMRect;
    target.getBoundingClientRect = () =>
      ({ top: -100, bottom: -40, height: 60, left: 0, right: 600, width: 600, x: 0, y: -100, toJSON: () => ({}) }) as DOMRect;

    rerender(
      <ChatLayout
        messageView={messageView}
        input={<div>input</div>}
        suggestionView={null}
        scrollToId="req-1"
        onScrollToHandled={onScrollToHandled}
        mode="agent"
        onModeChange={() => {}}
      />
    );

    // offset = target.top (-100) - container.top (50) + container.scrollTop (300) = 150; minus 8 = 142
    expect(scroller.scrollTop).toBe(142);
    expect(onScrollToHandled).not.toHaveBeenCalled();

    // Content settled: target now sits JUMP_GAP below the container top.
    target.getBoundingClientRect = () =>
      ({ top: 58, bottom: 118, height: 60, left: 0, right: 600, width: 600, x: 0, y: 58, toJSON: () => ({}) }) as DOMRect;
    rerender(
      <ChatLayout
        messageView={messageView}
        input={<div>input</div>}
        suggestionView={null}
        scrollToId="req-1"
        onScrollToHandled={onScrollToHandled}
        mode="agent"
        onModeChange={() => {}}
      />
    );
    await waitFor(() => expect(onScrollToHandled).toHaveBeenCalledTimes(1));
  });

  it("renders the thinking indicator after the message view only while thinking", () => {
    const { rerender } = render(
      <ChatLayout
        messageView={<div data-testid="message-view">messages</div>}
        input={<div>input</div>}
        suggestionView={null}
        mode="agent"
        onModeChange={() => {}}
      />,
    );
    expect(screen.queryByTestId("thinking-indicator")).toBeNull();

    rerender(
      <ChatLayout
        messageView={<div data-testid="message-view">messages</div>}
        input={<div>input</div>}
        suggestionView={null}
        thinking={true}
        mode="agent"
        onModeChange={() => {}}
      />,
    );

    const indicator = screen.getByTestId("thinking-indicator");
    const messageView = screen.getByTestId("message-view");
    expect(indicator.getAttribute("role")).toBe("status");
    expect(indicator.getAttribute("aria-live")).toBe("polite");
    expect(indicator.textContent).toContain("Thinking");
    expect(
      messageView.compareDocumentPosition(indicator) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
  });

  it("converges on the jump target across animation frames without a re-render", async () => {
    // Frames run as macrotasks so the correction loop can be advanced by timers.
    vi.stubGlobal("requestAnimationFrame", (cb: FrameRequestCallback) =>
      setTimeout(() => cb(0), 0) as unknown as number,
    );
    vi.stubGlobal("cancelAnimationFrame", (id: number) => clearTimeout(id));

    const onScrollToHandled = vi.fn();
    const onLoadEarlier = vi.fn();
    let targetTop = 363;

    function Harness({ arm }: { arm: boolean }) {
      const [scrollToId, setScrollToId] = useState<string | null>(null);
      // Arm the jump only after the test has installed its layout stubs.
      useEffect(() => {
        if (arm) setScrollToId("target");
      }, [arm]);
      return (
        <ChatLayout
          messageView={
            <div>
              <div data-request-id="target">target prompt</div>
            </div>
          }
          input={<div>input</div>}
          suggestionView={null}
          hasMore={true}
          onLoadEarlier={onLoadEarlier}
          scrollToId={scrollToId}
          onScrollToHandled={onScrollToHandled}
          mode="agent"
          onModeChange={() => {}}
        />
      );
    }

    const { container, rerender } = render(<Harness arm={false} />);
    const scroller = container.querySelector(".overflow-y-auto") as HTMLDivElement;
    const target = scroller.querySelector('[data-request-id="target"]') as HTMLElement;

    Object.defineProperty(scroller, "scrollHeight", { configurable: true, get: () => 2000 });
    Object.defineProperty(scroller, "clientHeight", { configurable: true, get: () => 400 });
    scroller.getBoundingClientRect = () =>
      ({ top: 0, bottom: 400, height: 400, left: 0, right: 640, width: 640, x: 0, y: 0, toJSON: () => ({}) }) as DOMRect;
    // The target's viewport position tracks the scroller, like a real element at
    // content offset `targetTop`.
    target.getBoundingClientRect = () => {
      const top = targetTop - scroller.scrollTop;
      return { top, bottom: top + 40, height: 40, left: 0, right: 600, width: 600, x: 0, y: top, toJSON: () => ({}) } as DOMRect;
    };

    // First pass: the target still sits 363px below the viewport top.
    rerender(<Harness arm={true} />);
    expect(scroller.scrollTop).toBe(363 - 8);
    expect(onScrollToHandled).not.toHaveBeenCalled();

    // The last older page lands late, shifting the target up to content offset 8.
    // No re-render follows — only the animation frame can correct the position.
    targetTop = 8;
    await waitFor(() => expect(scroller.scrollTop).toBe(0));
    expect(onScrollToHandled).toHaveBeenCalledTimes(1);
  });

  it("renders the prompt marker rail as a following sibling to (not before or inside) the native overflow-y-auto scroller", () => {
    const { container } = render(
      <ChatLayout
        messageView={
          <div>
            <div data-request-id="req-1">first prompt</div>
          </div>
        }
        input={<div>input</div>}
        suggestionView={null}
        userMessages={[
          { id: "req-0", text: "earlier prompt" },
          { id: "req-1", text: "first prompt" },
        ]}
        stickyEnabled={true}
        mode="agent"
        onModeChange={() => {}}
      />,
    );

    const scroller = container.querySelector(".overflow-y-auto") as HTMLElement;
    const rail = screen.getByTestId("sticky-requests");

    expect(scroller).toBeTruthy();
    expect(rail.parentElement).toBe(scroller.parentElement);
    expect(scroller.contains(rail)).toBe(false);
    expect(rail.contains(scroller)).toBe(false);
    expect(
      scroller.compareDocumentPosition(rail) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
  });

  it("does not start a page load from the programmatic scroll that jumps to an already-loaded prompt, and clears the guard when the jump finishes", async () => {
    const onLoadEarlier = vi.fn();
    const onScrollToHandled = vi.fn();
    const messageView = (
      <div>
        <div data-request-id="target">already loaded prompt</div>
      </div>
    );

    // Frames are queued so the correction loop can be flushed by the test.
    const frames: FrameRequestCallback[] = [];
    vi.stubGlobal("requestAnimationFrame", (cb: FrameRequestCallback) => {
      frames.push(cb);
      return frames.length;
    });
    vi.stubGlobal("cancelAnimationFrame", () => {});

    const { container, rerender } = render(
      <ChatLayout
        messageView={messageView}
        input={<div>input</div>}
        suggestionView={null}
        hasMore={true}
        onLoadEarlier={onLoadEarlier}
        scrollToId={null}
        onScrollToHandled={onScrollToHandled}
        mode="agent"
        onModeChange={() => {}}
      />,
    );
    const scroller = container.querySelector(".overflow-y-auto") as HTMLDivElement;
    const target = scroller.querySelector('[data-request-id="target"]') as HTMLElement;

    let scrollTop = 3000;
    Object.defineProperty(scroller, "scrollTop", {
      configurable: true,
      get: () => scrollTop,
      set: (value: number) => {
        scrollTop = Math.max(0, value);
        // A scrollTop assignment fires the scroll event the load handler watches.
        scroller.dispatchEvent(new Event("scroll"));
      },
    });
    scroller.getBoundingClientRect = () =>
      ({ top: 0, bottom: 500, height: 500, left: 0, right: 600, width: 600, x: 0, y: 0, toJSON: () => ({}) }) as DOMRect;
    const targetRect = (top: number) =>
      ({ top, bottom: top + 60, height: 60, left: 0, right: 600, width: 600, x: 0, y: top, toJSON: () => ({}) }) as DOMRect;
    target.getBoundingClientRect = () => targetRect(-3000);

    // A loaded-marker click sets scrollToId while the target is far above.
    rerender(
      <ChatLayout
        messageView={messageView}
        input={<div>input</div>}
        suggestionView={null}
        hasMore={true}
        onLoadEarlier={onLoadEarlier}
        scrollToId="target"
        onScrollToHandled={onScrollToHandled}
        mode="agent"
        onModeChange={() => {}}
      />,
    );

    expect(scroller.scrollTop).toBe(0);
    expect(onLoadEarlier).not.toHaveBeenCalled();

    // The target has settled at JUMP_GAP; the queued frame finishes the jump.
    target.getBoundingClientRect = () => targetRect(8);
    await act(async () => {
      for (const cb of frames.splice(0)) cb(0);
    });
    expect(onScrollToHandled).toHaveBeenCalledTimes(1);

    // The guard is gone: scrolling to the top now genuinely loads older pages.
    fireEvent.scroll(scroller);
    expect(onLoadEarlier).toHaveBeenCalledTimes(1);
  });
});
