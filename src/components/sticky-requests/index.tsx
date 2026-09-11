"use client";

import { useCallback, useEffect, useRef, useState, type RefObject } from "react";
import {
  computePinned,
  type PinnedResult,
  type RequestGeometry,
} from "@/lib/sticky-requests";

/** Clearance between the floating stack and the message scrolled to below it. */
const GAP = 8;

const NOTHING_PINNED: PinnedResult = { pinned: [], visible: [], hiddenCount: 0 };

/** The row shows one line, so any newline/run of spaces in the request collapses. */
function oneLine(text: string): string {
  return text.replace(/\s+/g, " ").trim();
}

export interface StickyRequestsProps {
  /** The scrollable message area this stack floats over. */
  scrollRef: RefObject<HTMLElement | null>;
}

/**
 * The requests scrolled out of view, pinned over the top of the transcript.
 *
 * Geometry is read on every scroll frame *and* on every DOM change inside the
 * scroller (a MutationObserver): a message growing while the agent streams
 * moves everything below it, and nothing else would tell us to re-measure.
 * IntersectionObserver would report the crossings too, but only crossings —
 * the stack also has to know each request's position to label it, and its
 * targets would have to be re-registered every time the message list changes.
 *
 * A signature guard drops re-renders when a frame changes nothing.
 */
export function StickyRequests({ scrollRef }: StickyRequestsProps) {
  const [pinned, setPinned] = useState<PinnedResult>(NOTHING_PINNED);
  const [expanded, setExpanded] = useState(false);
  const stackRef = useRef<HTMLDivElement>(null);
  const elements = useRef(new Map<string, HTMLElement>());
  const texts = useRef(new Map<string, string>());
  const signature = useRef("");

  const measure = useCallback(() => {
    const scroller = scrollRef.current;
    if (!scroller) return;

    // Measured against the container's own top edge, so "scrolled past" is
    // simply bottom < 0 — see computePinned.
    const scrollerTop = scroller.getBoundingClientRect().top;
    const requests = Array.from(
      scroller.querySelectorAll<HTMLElement>("[data-request-id]")
    );
    const geometry: RequestGeometry[] = requests.map((element) => {
      const rect = element.getBoundingClientRect();
      return {
        id: element.dataset.requestId as string,
        top: rect.top - scrollerTop,
        bottom: rect.bottom - scrollerTop,
      };
    });

    elements.current = new Map(
      requests.map((element) => [element.dataset.requestId as string, element])
    );
    texts.current = new Map(
      requests.map((element) => [
        element.dataset.requestId as string,
        oneLine(element.textContent ?? ""),
      ])
    );

    const next = computePinned(geometry);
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

  // Scroll the real message to just below the stack, so it is not scrolled to
  // *under* it. No highlight on arrival — the position label already says
  // which request it is.
  const scrollToRequest = (id: string) => {
    const scroller = scrollRef.current;
    const element = elements.current.get(id);
    if (!scroller || !element) return;

    const top =
      scroller.scrollTop +
      element.getBoundingClientRect().top -
      scroller.getBoundingClientRect().top -
      (stackRef.current?.offsetHeight ?? 0) -
      GAP;
    scroller.scrollTo({ top: Math.max(0, top), behavior: "smooth" });
  };

  if (pinned.visible.length === 0) return null;

  const rows = expanded ? pinned.pinned : pinned.visible;

  return (
    <div className="pointer-events-none absolute inset-x-0 top-0 z-20">
      <div className="mx-auto w-full max-w-3xl px-1">
        <div
          ref={stackRef}
          data-testid="sticky-requests"
          className="pointer-events-auto overflow-hidden rounded-[var(--radius-block)] border border-[var(--border)] bg-[var(--secondary)]"
        >
          <div
            data-testid="sticky-request-list"
            className={expanded ? "max-h-[40vh] overflow-y-auto" : undefined}
          >
            {rows.map((request) => (
              <button
                key={request.id}
                type="button"
                data-testid="sticky-request-row"
                onClick={() => scrollToRequest(request.id)}
                title={texts.current.get(request.id)}
                className="flex w-full items-center gap-2.5 px-3 py-[5px] text-left transition-colors hover:bg-[var(--background)]"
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
          {pinned.hiddenCount > 0 && (
            <button
              type="button"
              data-testid="sticky-request-pill"
              aria-expanded={expanded}
              onClick={() => setExpanded((open) => !open)}
              className="w-full border-t border-[var(--border)] px-3 py-[3px] text-left text-[10.5px] text-[var(--muted-foreground)] transition-colors hover:text-[var(--foreground)]"
              style={{ fontFamily: "var(--font-code)" }}
            >
              {expanded ? "− hide earlier" : `+${pinned.hiddenCount} earlier`}
            </button>
          )}
        </div>
      </div>
      {/* The transcript recedes under the stack rather than being cut off. */}
      <div
        aria-hidden
        data-testid="sticky-requests-fade"
        className="h-5 w-full bg-gradient-to-b from-[var(--background)] to-transparent dark:from-stone-950"
      />
    </div>
  );
}
