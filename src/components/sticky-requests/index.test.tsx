import { describe, it, expect, vi, afterEach } from "vitest";
import { render, screen, fireEvent, cleanup, waitFor, act } from "@testing-library/react";
import { StickyRequests } from "./index";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

interface Request {
  id: string;
  text: string;
  /** Viewport rect, as `getBoundingClientRect()` returns it. */
  top: number;
  bottom: number;
}

function rect(top: number, bottom: number) {
  return {
    top,
    bottom,
    height: bottom - top,
    left: 0,
    right: 600,
    width: 600,
    x: 0,
    y: top,
    toJSON: () => ({}),
  } as DOMRect;
}

/**
 * jsdom has no layout, so scroller + message geometry are stubbed explicitly.
 * The scroller sits at y=24..524 (500px tall viewport) with configurable
 * `scrollTop` and `scrollHeight`, and each user message exposes its viewport
 * rect relative to the current `scrollTop`.
 */
function scrollerOf(
  requests: Request[],
  {
    scrollTop = 0,
    scrollHeight = 2000,
    viewportTop = 24,
    viewportHeight = 500,
  }: {
    scrollTop?: number;
    scrollHeight?: number;
    viewportTop?: number;
    viewportHeight?: number;
  } = {},
) {
  const scroller = document.createElement("div");
  scroller.getBoundingClientRect = () => rect(viewportTop, viewportTop + viewportHeight);
  Object.defineProperty(scroller, "scrollTop", { value: scrollTop, writable: true, configurable: true });
  Object.defineProperty(scroller, "scrollHeight", { value: scrollHeight, writable: true, configurable: true });
  Object.defineProperty(scroller, "clientHeight", { value: viewportHeight, writable: true, configurable: true });

  for (const request of requests) {
    const element = document.createElement("div");
    element.dataset.requestId = request.id;
    element.className = "copilotKitUserMessage";
    element.textContent = request.text;
    element.getBoundingClientRect = () => rect(request.top, request.bottom);
    scroller.appendChild(element);
  }
  return scroller;
}

/** Stub `clientHeight` on the rendered rail and notify it via window resize. */
function stubRailHeight(rail: HTMLElement, height: number) {
  Object.defineProperty(rail, "clientHeight", { value: height, configurable: true });
  rail.getBoundingClientRect = () =>
    ({
      top: 24,
      bottom: 24 + height,
      height,
      left: 600,
      right: 614,
      width: 14,
      x: 600,
      y: 24,
      toJSON: () => ({}),
    }) as DOMRect;
  fireEvent(window, new Event("resize"));
}

const fullIndex = [
  { id: "r1", text: "Scan the directory for single-cell datasets" },
  { id: "r2", text: "Load the dataset and run the QC report" },
  { id: "r3", text: "Check on the loading task" },
  { id: "r4", text: "Now prepare the object for analysis" },
  { id: "r5", text: "Check on the preparation task" },
  { id: "r6", text: "Report the clusters" },
  { id: "r7", text: "Plot the cell types" },
];

describe("StickyRequests marker rail", () => {
  it("renders a rail with one button marker per session-wide prompt, including DOM-unloaded prompts, and no old pill/strip rows", () => {
    // Only r5..r7 are in the DOM; r1..r4 are unloaded earlier prompts.
    const scroller = scrollerOf(
      [
        { id: "r5", text: "Check on the preparation task", top: -100, bottom: -40 },
        { id: "r6", text: "Report the clusters", top: 100, bottom: 160 },
        { id: "r7", text: "Plot the cell types", top: 300, bottom: 360 },
      ],
      { scrollTop: 500, scrollHeight: 2000 },
    );

    render(<StickyRequests scrollRef={{ current: scroller }} requests={fullIndex} />);

    expect(screen.getByTestId("sticky-requests")).toBeTruthy();
    expect(screen.queryByTestId("sticky-request-pill")).toBeNull();
    expect(screen.queryByTestId("sticky-request-row")).toBeNull();

    const markers = screen.getAllByTestId("prompt-rail-marker");
    expect(markers).toHaveLength(7);
    for (const marker of markers) {
      expect(marker.tagName).toBe("BUTTON");
    }
    expect(markers.map((m) => m.dataset.requestId)).toEqual([
      "r1",
      "r2",
      "r3",
      "r4",
      "r5",
      "r6",
      "r7",
    ]);
  });

  it("marks unloaded prompts as unloaded (gray) and loaded prompts as loaded, even when 0 prompts are in the DOM", async () => {
    const scroller = scrollerOf([], { scrollTop: 0, scrollHeight: 1500 });

    render(<StickyRequests scrollRef={{ current: scroller }} requests={fullIndex} />);
    const rail = screen.getByTestId("sticky-requests");
    stubRailHeight(rail, 400);

    const markers = screen.getAllByTestId("prompt-rail-marker");
    expect(markers).toHaveLength(7);
    for (const marker of markers) {
      expect(marker.dataset.loaded).toBe("false");
      expect(marker.dataset.active).toBe("false");
      expect(marker.getAttribute("aria-current")).toBeNull();
    }

    // All 7 unloaded ticks sit in a compact top segment, at least 6px apart.
    await waitFor(() => {
      const ys = markers.map((m) => parseFloat(m.style.top));
      expect(ys.every((y) => !Number.isNaN(y) && y > 0)).toBe(true);
      for (let i = 1; i < ys.length; i++) {
        expect(ys[i] - ys[i - 1]).toBeGreaterThanOrEqual(6);
      }
    });
  });

  it("distinguishes unloaded vs loaded markers when a partial page is loaded", () => {
    const scroller = scrollerOf(
      [
        { id: "r5", text: "Check on the preparation task", top: 60, bottom: 120 },
        { id: "r6", text: "Report the clusters", top: 260, bottom: 320 },
        { id: "r7", text: "Plot the cell types", top: 460, bottom: 520 },
      ],
      { scrollTop: 400, scrollHeight: 2000 },
    );

    render(<StickyRequests scrollRef={{ current: scroller }} requests={fullIndex} />);

    const markers = screen.getAllByTestId("prompt-rail-marker");
    expect(markers.slice(0, 4).every((m) => m.dataset.loaded === "false")).toBe(true);
    expect(markers.slice(4).every((m) => m.dataset.loaded === "true")).toBe(true);
  });

  it("marks exactly one loaded marker active for the current/visible prompt and updates on scroll", async () => {
    // Content coordinates of prompts: r1=200..260, r2=800..860, r3=1600..1660.
    // Viewport height = 500, scroller top = 24.
    const prompts = [
      { id: "r1", text: "First prompt", contentTop: 200, contentBottom: 260 },
      { id: "r2", text: "Second prompt", contentTop: 800, contentBottom: 860 },
      { id: "r3", text: "Third prompt", contentTop: 1600, contentBottom: 1660 },
    ];
    let currentScrollTop = 100;
    const scroller = document.createElement("div");
    scroller.getBoundingClientRect = () => rect(24, 524);
    Object.defineProperty(scroller, "scrollTop", {
      get: () => currentScrollTop,
      set: (v: number) => {
        currentScrollTop = v;
      },
      configurable: true,
    });
    Object.defineProperty(scroller, "scrollHeight", { value: 2000, configurable: true });
    Object.defineProperty(scroller, "clientHeight", { value: 500, configurable: true });

    for (const p of prompts) {
      const el = document.createElement("div");
      el.dataset.requestId = p.id;
      el.textContent = p.text;
      el.getBoundingClientRect = () =>
        rect(24 + p.contentTop - currentScrollTop, 24 + p.contentBottom - currentScrollTop);
      scroller.appendChild(el);
    }

    render(
      <StickyRequests
        scrollRef={{ current: scroller }}
        requests={prompts.map(({ id, text }) => ({ id, text }))}
      />,
    );

    // At scrollTop=100 (viewport 100..600): r1 (200..260) intersects -> r1 active.
    const activeIds = () =>
      screen
        .getAllByTestId("prompt-rail-marker")
        .filter((m) => m.dataset.active === "true")
        .map((m) => m.dataset.requestId);

    expect(activeIds()).toEqual(["r1"]);
    expect(
      screen.getAllByTestId("prompt-rail-marker")[0].getAttribute("aria-current"),
    ).toBe("true");

    // Scroll to scrollTop=400 (viewport 400..900): r1 is above, r2 (800..860) intersects -> r2 active.
    currentScrollTop = 400;
    fireEvent.scroll(scroller);
    await waitFor(() => expect(activeIds()).toEqual(["r2"]));

    // Scroll to scrollTop=1000 (viewport 1000..1500): NO prompt intersects; latest above is r2 -> r2 stays active.
    currentScrollTop = 1000;
    fireEvent.scroll(scroller);
    await waitFor(() => expect(activeIds()).toEqual(["r2"]));

    // Scroll to scrollTop=1300 (viewport 1300..1800): r3 (1600..1660) intersects -> r3 active.
    currentScrollTop = 1300;
    fireEvent.scroll(scroller);
    await waitFor(() => expect(activeIds()).toEqual(["r3"]));
  });

  it("positions loaded markers proportionally from their DOM content positions scaled to rail height", async () => {
    // scrollTop = 0, viewportTop = 24, scrollHeight = 2000, railHeight = 400.
    // Content tops: r1 = 200 (y = 40), r2 = 1000 (y = 200), r3 = 1600 (y = 320).
    const scroller = scrollerOf(
      [
        { id: "r1", text: "First", top: 224, bottom: 284 },
        { id: "r2", text: "Second", top: 1024, bottom: 1084 },
        { id: "r3", text: "Third", top: 1624, bottom: 1684 },
      ],
      { scrollTop: 0, scrollHeight: 2000 },
    );

    render(
      <StickyRequests
        scrollRef={{ current: scroller }}
        requests={[
          { id: "r1", text: "First" },
          { id: "r2", text: "Second" },
          { id: "r3", text: "Third" },
        ]}
      />,
    );

    const rail = screen.getByTestId("sticky-requests");
    stubRailHeight(rail, 400);

    await waitFor(() => {
      const markers = screen.getAllByTestId("prompt-rail-marker");
      expect(parseFloat(markers[0].style.top)).toBeCloseTo(40, 1);
      expect(parseFloat(markers[1].style.top)).toBeCloseTo(200, 1);
      expect(parseFloat(markers[2].style.top)).toBeCloseTo(320, 1);
    });
  });

  it("includes DOM prompts that are newer than the synced session index", () => {
    const scroller = scrollerOf(
      [
        { id: "r1", text: "Scan the directory", top: 60, bottom: 120 },
        { id: "r2", text: "A brand-new prompt", top: 260, bottom: 320 },
      ],
      { scrollTop: 0, scrollHeight: 1000 },
    );

    render(
      <StickyRequests
        scrollRef={{ current: scroller }}
        requests={[{ id: "r1", text: "Scan the directory" }]}
      />,
    );

    const markers = screen.getAllByTestId("prompt-rail-marker");
    expect(markers.map((m) => m.dataset.requestId)).toEqual(["r1", "r2"]);
  });

  it("reveals full prompt on hover and keyboard focus, and keeps tooltip open while moving pointer to it", () => {
    vi.useFakeTimers();
    const scroller = scrollerOf(
      [{ id: "r5", text: "Check on the preparation task", top: 100, bottom: 160 }],
      { scrollTop: 400, scrollHeight: 2000 },
    );

    render(<StickyRequests scrollRef={{ current: scroller }} requests={fullIndex} />);

    const markers = screen.getAllByTestId("prompt-rail-marker");
    expect(screen.queryByRole("tooltip")).toBeNull();

    // Hover unloaded marker r1 -> reveals full prompt text
    fireEvent.mouseEnter(markers[0]);
    const tooltip = screen.getByRole("tooltip");
    expect(tooltip.textContent).toContain("Scan the directory for single-cell datasets");

    // Leave marker, then enter tooltip before the hide delay expires -> stays open
    fireEvent.mouseLeave(markers[0]);
    act(() => {
      vi.advanceTimersByTime(50);
    });
    expect(screen.getByRole("tooltip")).toBeTruthy();

    fireEvent.mouseEnter(screen.getByRole("tooltip"));
    act(() => {
      vi.advanceTimersByTime(500);
    });
    expect(screen.getByRole("tooltip")).toBeTruthy();

    // Leave tooltip -> closes after short delay
    fireEvent.mouseLeave(screen.getByRole("tooltip"));
    act(() => {
      vi.advanceTimersByTime(300);
    });
    expect(screen.queryByRole("tooltip")).toBeNull();

    // Keyboard focus on loaded marker r5 -> reveals its full prompt
    fireEvent.focus(markers[4]);
    expect(screen.getByRole("tooltip").textContent).toContain(
      "Check on the preparation task",
    );
  });

  it("calls onJumpToRequest with the same target id when clicking either a marker or its tooltip button (for both unloaded and loaded prompts)", () => {
    const onJumpToRequest = vi.fn();
    const scroller = scrollerOf(
      [
        { id: "r5", text: "Check on the preparation task", top: 100, bottom: 160 },
        { id: "r6", text: "Report the clusters", top: 300, bottom: 360 },
      ],
      { scrollTop: 400, scrollHeight: 2000 },
    );

    render(
      <StickyRequests
        scrollRef={{ current: scroller }}
        requests={fullIndex}
        onJumpToRequest={onJumpToRequest}
      />,
    );

    const markers = screen.getAllByTestId("prompt-rail-marker");

    // Click unloaded marker r3 directly
    fireEvent.click(markers[2]);
    expect(onJumpToRequest).toHaveBeenLastCalledWith("r3");

    // Hover r3 and click tooltip prompt button
    fireEvent.mouseEnter(markers[2]);
    fireEvent.click(screen.getByTestId("prompt-rail-tooltip-action"));
    expect(onJumpToRequest).toHaveBeenLastCalledWith("r3");

    // Click loaded marker r6 directly -> still routes through onJumpToRequest
    fireEvent.click(markers[5]);
    expect(onJumpToRequest).toHaveBeenLastCalledWith("r6");

    // Hover r6 and click tooltip prompt button
    fireEvent.mouseEnter(markers[5]);
    fireEvent.click(screen.getByTestId("prompt-rail-tooltip-action"));
    expect(onJumpToRequest).toHaveBeenLastCalledWith("r6");

    expect(onJumpToRequest).toHaveBeenCalledTimes(4);
  });

  it("calls onBeforeScroll exactly once, before onJumpToRequest, when a marker is clicked", () => {
    const order: string[] = [];
    const onBeforeScroll = vi.fn(() => order.push("before"));
    const onJumpToRequest = vi.fn(() => order.push("jump"));
    const scroller = scrollerOf(
      [{ id: "r6", text: "Report the clusters", top: 100, bottom: 160 }],
      { scrollTop: 400, scrollHeight: 2000 },
    );

    render(
      <StickyRequests
        scrollRef={{ current: scroller }}
        requests={fullIndex}
        onBeforeScroll={onBeforeScroll}
        onJumpToRequest={onJumpToRequest}
      />,
    );

    fireEvent.click(screen.getAllByTestId("prompt-rail-marker")[2]);

    expect(onBeforeScroll).toHaveBeenCalledTimes(1);
    expect(onJumpToRequest).toHaveBeenCalledTimes(1);
    expect(order).toEqual(["before", "jump"]);
  });

  it("preserves loading status and marks loadingTargetId marker aria-busy with a spinner and disables double-click", () => {
    const onJumpToRequest = vi.fn();
    const scroller = scrollerOf(
      [{ id: "r6", text: "Report the clusters", top: 100, bottom: 160 }],
      { scrollTop: 400, scrollHeight: 2000 },
    );

    render(
      <StickyRequests
        scrollRef={{ current: scroller }}
        requests={fullIndex}
        loadingTargetId="r4"
        onJumpToRequest={onJumpToRequest}
      />,
    );

    const status = screen.getByRole("status");
    expect(status.getAttribute("aria-live")).toBe("polite");
    expect(status.textContent).toMatch(/Loading earlier messages/i);
    expect(status.querySelector(".animate-spin")).toBeTruthy();

    const markers = screen.getAllByTestId("prompt-rail-marker");
    const loadingMarker = markers[3]; // r4
    expect(loadingMarker.getAttribute("aria-busy")).toBe("true");
    expect(loadingMarker.querySelector(".animate-spin")).toBeTruthy();

    // Clicking the busy marker must not double-fire
    fireEvent.click(loadingMarker);
    expect(onJumpToRequest).not.toHaveBeenCalled();
  });

  it("renders no rail when enabled is false", () => {
    const scroller = scrollerOf(
      [{ id: "r6", text: "Report the clusters", top: 100, bottom: 160 }],
      { scrollTop: 0, scrollHeight: 2000 },
    );

    render(
      <StickyRequests
        scrollRef={{ current: scroller }}
        requests={fullIndex}
        enabled={false}
      />,
    );

    expect(screen.queryByTestId("sticky-requests")).toBeNull();
    expect(screen.queryAllByTestId("prompt-rail-marker")).toHaveLength(0);
  });
});
