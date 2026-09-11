"use client";

import { useCallback, useEffect, useRef, useState, type RefObject } from "react";
import {
  computePinned,
  type PinnedResult,
  type RequestGeometry,
} from "@/lib/sticky-requests";

/** Breathing room between the scroller's top edge and the message scrolled to. */
const GAP = 8;

const NOTHING_PINNED: PinnedResult = { pinned: [], visible: [], hiddenCount: 0 };

/** The row shows one line, so any newline/run of spaces in the request collapses. */
function oneLine(text: string): string {
  return text.replace(/\s+/g, " ").trim();
}

export interface StickyRequestsProps {
  /** The scrollable message area this strip sits above. */
  scrollRef: RefObject<HTMLElement | null>;
}

/**
 * The requests scrolled out of view, as a header strip **in flow** at the top
 * of the message area: the transcript starts below it and is pushed down, not
 * covered. Nothing pinned → nothing rendered, so it reserves no space.
 *
 * Geometry is read on every scroll frame *and* on every DOM change inside the
 * scroller (a MutationObserver): a message growing while the agent streams
 * moves everything below it, and nothing else would tell us to re-measure.
 * IntersectionObserver would report the crossings too, but only crossings —
 * the strip also has to know each request's position to label it, and its
 * targets would have to be re-registered every time the message list changes.
 *
 * Positions are taken in the scroller's *content* coordinates (see `measure`),
 * so the strip's own height can never feed back into the pin decision — that
 * feedback is the oscillation the in-flow layout would otherwise invite.
 *
 * A signature guard drops re-renders when a frame changes nothing.
 */
export function StickyRequests({ scrollRef }: StickyRequestsProps) {
  const [pinned, setPinned] = useState<PinnedResult>(NOTHING_PINNED);
  const [expanded, setExpanded] = useState(false);
  const tops = useRef(new Map<string, number>());
  const texts = useRef(new Map<string, string>());
  const signature = useRef("");

  const measure = useCallback(() => {
    const scroller = scrollRef.current;
    if (!scroller) return;

    // Measured in the scroller's content coordinates — the space `scrollTop`
    // counts in — so "scrolled past" is `bottom < scrollTop` (see
    // computePinned). Measuring against the scroller's box on the *page*
    // instead would make the decision depend on where the box sits, and this
    // strip sits in flow above it: showing the strip pushes the box down by
    // the strip's height, which would move requests past the line, which would
    // hide the strip again — a flicker at the pin boundary. In content
    // coordinates the strip's height cannot enter the decision at all.
    const scrollTop = scroller.scrollTop;
    const origin = scroller.getBoundingClientRect().top - scrollTop;
    const requests = Array.from(
      scroller.querySelectorAll<HTMLElement>("[data-request-id]")
    );
    const geometry: RequestGeometry[] = requests.map((element) => {
      const rect = element.getBoundingClientRect();
      return {
        id: element.dataset.requestId as string,
        top: rect.top - origin,
        bottom: rect.bottom - origin,
      };
    });

    tops.current = new Map(geometry.map((request) => [request.id, request.top]));
    texts.current = new Map(
      requests.map((element) => [
        element.dataset.requestId as string,
        oneLine(element.textContent ?? ""),
      ])
    );

    const next = computePinned(geometry, scrollTop);
    const nextSignature = [
      next.visible.map((request) => `${request.id}${request.label}`).join(),
      next.hiddenCount,
      next.pinned.length,
      // The rows render text, so a re-measure that keeps the same ids but a
      // different text must still re-render (an edited request, a reload).
      next.visible.map((request) => texts.current.get(request.id)?.length).join(),
    ].join("#");
    if (nextSignature === signature.current) return;

    signature.current = nextSignature;
    setPinned(next);
  }, [scrollRef]);

  useEffect(() => {
    const scroller = scrollRef.current;
    measure();
    if (!scroller) return;

    let frame = 0;
    const schedule = () => {
      if (frame) return;
      frame = requestAnimationFrame(() => {
        frame = 0;
        measure();
      });
    };

    scroller.addEventListener("scroll", schedule, { passive: true });
    const mutations = new MutationObserver(schedule);
    mutations.observe(scroller, {
      childList: true,
      subtree: true,
      characterData: true,
    });

    return () => {
      scroller.removeEventListener("scroll", schedule);
      mutations.disconnect();
      if (frame) cancelAnimationFrame(frame);
    };
  }, [measure, scrollRef]);

  // Scroll the real message to the top of the scroller. Nothing is over the
  // transcript any more, so the only offset left is a little air. No highlight
  // on arrival — the position label already says which request it is.
  const scrollToRequest = (id: string) => {
    const scroller = scrollRef.current;
    const top = tops.current.get(id);
    if (!scroller || top === undefined) return;

    scroller.scrollTo({ top: Math.max(0, top - GAP), behavior: "smooth" });
  };

  if (pinned.visible.length === 0) return null;

  const rows = expanded ? pinned.pinned : pinned.visible;

  return (
    <div
      data-testid="sticky-requests"
      className="shrink-0 rounded-[var(--radius-block)] border-b border-[var(--border)] pb-2"
    >
      <div className="mx-auto w-full max-w-3xl px-1">
        {pinned.hiddenCount > 0 && (
          <button
            type="button"
            data-testid="sticky-request-pill"
            aria-expanded={expanded}
            onClick={() => setExpanded((open) => !open)}
            className="cursor-pointer w-full border-b border-[var(--border)] px-3 py-[3px] text-left text-[10.5px] text-[var(--muted-foreground)] transition-colors hover:text-[var(--foreground)]"
            style={{ fontFamily: "var(--font-code)" }}
          >
            {expanded ? "− hide earlier" : `+${pinned.hiddenCount} earlier`}
          </button>
        )}
        <div
          data-testid="sticky-request-list"
          className={expanded ? "max-h-[40vh] overflow-y-auto" : ""}
        >
          {rows.map((request) => (
            <button
              key={request.id}
              type="button"
              data-testid="sticky-request-row"
              onClick={() => scrollToRequest(request.id)}
              title={texts.current.get(request.id)}
              className="cursor-pointer bg-[var(--secondary)] mb-1 border-l flex w-full items-center gap-2.5 px-3 py-[5px] text-left transition-colors hover:bg-[var(--background)]"
            >
              <span
                data-testid="sticky-request-text"
                className="min-w-0 flex-1 truncate text-[11.5px] text-[var(--foreground)]"
                style={{ fontFamily: "var(--font-code)" }}
              >
                {texts.current.get(request.id) ?? ""}
              </span>
              <span
                data-testid="sticky-request-label"
                className="shrink-0 text-[11px] tabular-nums text-[var(--muted-foreground)]"
                style={{ fontFamily: "var(--font-code)" }}
              >
                {request.label}
              </span>
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}
