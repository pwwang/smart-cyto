import { describe, it, expect, vi, afterEach } from "vitest";
import { render, screen, fireEvent, cleanup } from "@testing-library/react";
import { StickyRequests } from "./index";

afterEach(cleanup);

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
    y: 0,
    toJSON: () => ({}),
  } as DOMRect;
}

/**
 * jsdom has no layout, so the geometry is stubbed element by element. What
 * each stub means is the pure module's contract (see sticky-requests.test.ts);
 * this side only checks what the component does with the result.
 *
 * The scroller is stubbed 24px down the page, as the live one is, so these
 * viewport rects are not already the content coordinates the component pins
 * in — it has to do the conversion itself.
 */
function scrollerOf(requests: Request[], scrollTop = 0) {
  const scroller = document.createElement("div");
  scroller.getBoundingClientRect = () => rect(24, 824);
  Object.defineProperty(scroller, "scrollTop", { value: scrollTop, writable: true });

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

/** Seven requests, the first five scrolled past and the last two on screen. */
function transcript() {
  return [
    { id: "r1", text: "Scan the directory", top: -500, bottom: -420 },
    { id: "r2", text: "Load the dataset and run the QC report", top: -400, bottom: -320 },
    { id: "r3", text: "Check on the loading task", top: -300, bottom: -220 },
    { id: "r4", text: "Now prepare the object for analysis", top: -200, bottom: -120 },
    { id: "r5", text: "Check on the preparation task", top: -100, bottom: -20 },
    { id: "r6", text: "Report the clusters", top: 100, bottom: 180 },
    { id: "r7", text: "Plot the cell types", top: 300, bottom: 380 },
  ];
}

function renderStack(requests: Request[], scrollTop = 0) {
  const scroller = scrollerOf(requests, scrollTop);
  const ref = { current: scroller };
  const view = render(<StickyRequests scrollRef={ref} />);
  return { scroller, ref, ...view };
}

describe("StickyRequests", () => {
  it("renders nothing while no request has been scrolled past", () => {
    renderStack([
      { id: "r1", text: "first", top: 0, bottom: 60 },
      { id: "r2", text: "second", top: 100, bottom: 160 },
    ]);

    expect(screen.queryByTestId("sticky-requests")).toBeNull();
  });

  it("shows the last three pinned requests, one line each with its position", () => {
    renderStack(transcript());

    const rows = screen.getAllByTestId("sticky-request-row");
    expect(rows).toHaveLength(3);
    expect(screen.getAllByTestId("sticky-request-text").map((el) => el.textContent)).toEqual([
      "Check on the loading task",
      "Now prepare the object for analysis",
      "Check on the preparation task",
    ]);
    expect(screen.getAllByTestId("sticky-request-label").map((el) => el.textContent)).toEqual([
      "3 of 7",
      "4 of 7",
      "5 of 7",
    ]);
    for (const text of screen.getAllByTestId("sticky-request-text")) {
      expect(text.className).toContain("truncate");
    }
  });

  it("collapses a multi-line request onto the one line the row shows", () => {
    renderStack([
      {
        id: "r1",
        text: "  Scan the directory\n  ./workdir/prepared-data\n and build the table  ",
        top: -400,
        bottom: -320,
      },
      { id: "r2", text: "load", top: 100, bottom: 180 },
    ]);

    expect(screen.getByTestId("sticky-request-text").textContent).toBe(
      "Scan the directory ./workdir/prepared-data and build the table"
    );
  });

  it("offers no pill while every pinned request fits in the stack", () => {
    renderStack([
      { id: "r1", text: "Scan the directory", top: -200, bottom: -120 },
      { id: "r2", text: "Load the dataset", top: -100, bottom: -40 },
    ]);

    expect(screen.getAllByTestId("sticky-request-row")).toHaveLength(2);
    expect(screen.queryByTestId("sticky-request-pill")).toBeNull();
  });

  it("counts the requests the stack does not show behind a pill", () => {
    renderStack(transcript());

    expect(screen.getByTestId("sticky-request-pill").textContent).toBe("+2 earlier");
  });

  it("puts the pill above the rows it stands for", () => {
    renderStack(transcript());

    const pill = screen.getByTestId("sticky-request-pill");
    const list = screen.getByTestId("sticky-request-list");

    expect(
      pill.compareDocumentPosition(list) & Node.DOCUMENT_POSITION_FOLLOWING
    ).toBeTruthy();
  });

  it("is an in-flow header strip — not positioned over the transcript, no fade", () => {
    renderStack(transcript());

    const strip = screen.getByTestId("sticky-requests");

    expect(strip.className).not.toContain("absolute");
    expect(strip.className).not.toContain("fixed");
    expect(strip.className).toContain("shrink-0");
    // The transcript starts below the strip, so there is nothing to mask.
    expect(strip.className).toContain("border-b");
    expect(screen.queryByTestId("sticky-requests-fade")).toBeNull();
  });

  it("expands the full pinned list from the pill and collapses again", () => {
    renderStack(transcript());

    fireEvent.click(screen.getByTestId("sticky-request-pill"));
    expect(screen.getAllByTestId("sticky-request-row")).toHaveLength(5);
    expect(screen.getByTestId("sticky-request-list").className).toContain("overflow-y-auto");

    fireEvent.click(screen.getByTestId("sticky-request-pill"));
    expect(screen.getAllByTestId("sticky-request-row")).toHaveLength(3);
  });

  it("scrolls the clicked message to the top of the scroller, without a highlight", () => {
    const scrollTo = vi.fn();
    Element.prototype.scrollTo = scrollTo;
    const { scroller } = renderStack(transcript(), 400);
    const target = scroller.querySelector<HTMLElement>('[data-request-id="r4"]')!;
    const before = target.className;

    fireEvent.click(screen.getAllByTestId("sticky-request-row")[1]);

    // r4 sits at -200 on the page, the scroller's box at 24: -200 − (24 − 400)
    // = 176 in the scroller's content, less 8 for a little air. Nothing floats
    // over the transcript, so no stack height is subtracted.
    expect(scrollTo).toHaveBeenCalledWith({ top: 168, behavior: "smooth" });
    expect(target.className).toBe(before);
    expect(target.className).not.toMatch(/highlight|flash|ring/);
  });
});
