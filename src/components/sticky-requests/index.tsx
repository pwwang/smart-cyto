"use client";

import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type FocusEvent,
  type KeyboardEvent,
  type RefObject,
} from "react";
import {
  computeRailMarkers,
  type RailMarker,
  type RailPrompt,
} from "@/lib/sticky-requests";
import { Spinner } from "@/components/ui/spinner";

const HIT_HEIGHT = 24;
const HALF_HIT = HIT_HEIGHT / 2;
const TOOLTIP_HIDE_DELAY_MS = 180;

function oneLine(text: string): string {
  return text.replace(/\s+/g, " ").trim();
}

function getRailHeight(el: HTMLElement | null): number {
  if (!el) return 0;
  return el.clientHeight || el.getBoundingClientRect().height || 0;
}

/**
 * Partition overlapping 24px hit targets at the midpoints between neighboring
 * ticks so tightly packed markers (e.g. the earlier/unloaded segment) stay
 * individually hoverable and clickable while isolated markers keep a full 24px
 * hit box.
 */
function markerClipPath(markers: RailMarker[], index: number): string | undefined {
  const y = markers[index].y;
  const prev = index > 0 ? markers[index - 1].y : -Infinity;
  const next = index < markers.length - 1 ? markers[index + 1].y : Infinity;

  const topEdge = y - HALF_HIT;
  const bottomEdge = y + HALF_HIT;
  const topBound = Math.max(topEdge, (prev + y) / 2);
  const bottomBound = Math.min(bottomEdge, (y + next) / 2);

  const topClip = Math.min(HALF_HIT - 1, Math.max(0, topBound - topEdge));
  const bottomClip = Math.min(HALF_HIT - 1, Math.max(0, bottomEdge - bottomBound));

  if (topClip <= 0 && bottomClip <= 0) return undefined;
  return `inset(${topClip.toFixed(2)}px 0 ${bottomClip.toFixed(2)}px 0)`;
}

export interface StickyRequestsProps {
  /** The scrollable message area this marker rail sits beside. */
  scrollRef: RefObject<HTMLElement | null>;
  /** Session-wide prompt index (oldest first). When omitted/empty, falls back to DOM prompts. */
  requests?: Array<{ id: string; text: string }>;
  /** When false, renders nothing (used until the session's first page has loaded). */
  enabled?: boolean;
  /** Prompt id whose older page is currently being fetched. */
  loadingTargetId?: string | null;
  /** Called before a marker click scrolls, to suppress scroll-triggered loads. */
  onBeforeScroll?: () => void;
  /** Called when the user clicks a marker or its tooltip prompt (loaded or unloaded). */
  onJumpToRequest?: (id: string) => void;
}

/**
 * Narrow vertical prompt marker rail positioned immediately beside the
 * transcript's native scrollbar. Each session prompt gets one centered tick:
 * unloaded earlier prompts pack evenly into the top segment in muted gray, and
 * loaded prompts track their actual scroll-content positions with the active
 * turn highlighted. Hover or keyboard focus reveals the full prompt in an
 * interactive tooltip opening to the left of the rail.
 */
export function StickyRequests({
  scrollRef,
  requests,
  enabled = true,
  loadingTargetId = null,
  onBeforeScroll,
  onJumpToRequest,
}: StickyRequestsProps) {
  const railRef = useRef<HTMLElement | null>(null);
  const [markers, setMarkers] = useState<RailMarker[]>([]);
  const [openId, setOpenId] = useState<string | null>(null);
  const [railHeight, setRailHeight] = useState(0);
  const domTexts = useRef(new Map<string, string>());
  const signature = useRef("");
  const measuredRailHeight = useRef(-1);
  const hideTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const indexedTexts = useMemo(
    () => new Map((requests ?? []).map((r) => [r.id, r.text.trim()])),
    [requests],
  );

  const textFor = useCallback(
    (id: string) => indexedTexts.get(id) ?? domTexts.current.get(id) ?? "",
    [indexedTexts],
  );

  const cancelClose = useCallback(() => {
    if (hideTimer.current !== null) {
      clearTimeout(hideTimer.current);
      hideTimer.current = null;
    }
  }, []);

  const openTooltip = useCallback(
    (id: string) => {
      cancelClose();
      setOpenId(id);
    },
    [cancelClose],
  );

  const scheduleClose = useCallback(() => {
    cancelClose();
    hideTimer.current = setTimeout(() => {
      hideTimer.current = null;
      setOpenId(null);
    }, TOOLTIP_HIDE_DELAY_MS);
  }, [cancelClose]);

  useEffect(() => () => cancelClose(), [cancelClose]);

  const measure = useCallback(() => {
    if (!enabled) return;
    const scroller = scrollRef.current;
    if (!scroller) return;

    const scrollTop = scroller.scrollTop;
    const scrollerRect = scroller.getBoundingClientRect();
    const viewportHeight = scroller.clientHeight || scrollerRect.height || 0;
    const scrollHeight = scroller.scrollHeight || viewportHeight;
    const origin = scrollerRect.top - scrollTop;
    const currentRailHeight = getRailHeight(railRef.current);
    measuredRailHeight.current = currentRailHeight;

    const domRequests = Array.from(
      scroller.querySelectorAll<HTMLElement>("[data-request-id]"),
    );
    const geometry = new Map<string, { top: number; bottom: number }>();
    const nextDomTexts = new Map<string, string>();
    const domOrder: string[] = [];

    for (const element of domRequests) {
      const id = element.dataset.requestId;
      if (!id) continue;
      const rect = element.getBoundingClientRect();
      geometry.set(id, { top: rect.top - origin, bottom: rect.bottom - origin });
      nextDomTexts.set(id, (element.textContent ?? "").trim());
      domOrder.push(id);
    }
    domTexts.current = nextDomTexts;

    // Union the synced session index with any newer DOM prompts not yet in it.
    let prompts: RailPrompt[];
    if (requests && requests.length > 0) {
      const indexedIds = new Set(requests.map((r) => r.id));
      prompts = [
        ...requests.map((r) => {
          const box = geometry.get(r.id);
          return box ? { id: r.id, top: box.top, bottom: box.bottom } : { id: r.id };
        }),
        ...domOrder
          .filter((id) => !indexedIds.has(id))
          .map((id) => {
            const box = geometry.get(id)!;
            return { id, top: box.top, bottom: box.bottom };
          }),
      ];
    } else {
      prompts = domOrder.map((id) => {
        const box = geometry.get(id)!;
        return { id, top: box.top, bottom: box.bottom };
      });
    }

    const next = computeRailMarkers({
      prompts,
      scrollTop,
      viewportHeight,
      scrollHeight,
      railHeight: currentRailHeight,
    });

    const nextSignature =
      `${currentRailHeight.toFixed(1)}|` +
      next
        .map(
          (m) =>
            `${m.id}:${m.loaded ? 1 : 0}:${m.active ? 1 : 0}:${m.y.toFixed(2)}:${textFor(m.id).length}`,
        )
        .join(",");
    if (nextSignature === signature.current) return;

    signature.current = nextSignature;
    setRailHeight(currentRailHeight);
    setMarkers(next);
  }, [enabled, requests, scrollRef, textFor]);

  useLayoutEffect(() => {
    if (!enabled) {
      signature.current = "";
      measuredRailHeight.current = -1;
      return;
    }
    measure();
  }, [enabled, measure]);

  // If the rail mounted on a second commit (DOM-only prompts), re-measure once
  // its height becomes available.
  useLayoutEffect(() => {
    if (!enabled || !railRef.current) return;
    const h = getRailHeight(railRef.current);
    if (h !== measuredRailHeight.current) {
      measure();
    }
  });

  useEffect(() => {
    if (!enabled) return;
    const scroller = scrollRef.current;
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
    window.addEventListener("resize", schedule);

    const mutations = new MutationObserver(schedule);
    mutations.observe(scroller, {
      childList: true,
      subtree: true,
      characterData: true,
    });

    let resizeObserver: ResizeObserver | null = null;
    if (typeof ResizeObserver !== "undefined") {
      resizeObserver = new ResizeObserver(schedule);
      resizeObserver.observe(scroller);
      if (railRef.current) resizeObserver.observe(railRef.current);
    }

    return () => {
      scroller.removeEventListener("scroll", schedule);
      window.removeEventListener("resize", schedule);
      mutations.disconnect();
      resizeObserver?.disconnect();
      if (frame) cancelAnimationFrame(frame);
    };
  }, [enabled, measure, scrollRef, markers.length]);

  const handleMarkerClick = (id: string) => {
    if (loadingTargetId === id) return;
    onBeforeScroll?.();
    cancelClose();
    setOpenId(null);
    onJumpToRequest?.(id);
  };

  const handleRailBlur = (e: FocusEvent<HTMLElement>) => {
    if (railRef.current?.contains(e.relatedTarget as Node | null)) return;
    scheduleClose();
  };

  const handleRailKeyDown = (e: KeyboardEvent<HTMLElement>) => {
    if (e.key === "Escape") {
      cancelClose();
      setOpenId(null);
    }
  };

  const hasPrompts = (requests && requests.length > 0) || markers.length > 0;
  if (!enabled || !hasPrompts) return null;

  const openMarker = openId ? markers.find((m) => m.id === openId) ?? null : null;
  const openNearBottom =
    openMarker !== null && railHeight > 100 && openMarker.y > railHeight * 0.75;
  const tooltipPosStyle = openMarker
    ? openNearBottom
      ? { bottom: `${Math.max(4, railHeight - openMarker.y - HALF_HIT)}px` }
      : { top: `${Math.max(4, openMarker.y - HALF_HIT)}px` }
    : undefined;

  return (
    <nav
      ref={railRef}
      data-testid="sticky-requests"
      aria-label="Prompt markers"
      onBlur={handleRailBlur}
      onKeyDown={handleRailKeyDown}
      className="relative z-10 h-full w-[14px] shrink-0 select-none bg-[var(--muted)]/30"
    >
      {loadingTargetId && (
        <div
          role="status"
          aria-live="polite"
          className="absolute top-2 right-full z-20 mr-1.5 flex items-center gap-1.5 whitespace-nowrap rounded-[var(--radius-block)] border border-[var(--border)] bg-[var(--card)] px-2.5 py-1 text-[11px] text-[var(--muted-foreground)] shadow-sm"
          style={{ fontFamily: "var(--font-code)" }}
        >
          <Spinner size="sm" />
          <span>Loading earlier messages…</span>
        </div>
      )}

      {markers.map((marker, idx) => {
        const isLoading = loadingTargetId === marker.id;
        const promptText = textFor(marker.id);
        const preview = oneLine(promptText).slice(0, 80);
        const label = `Jump to prompt ${marker.index + 1} of ${markers.length}${
          !marker.loaded ? " (earlier)" : ""
        }${preview ? `: ${preview}` : ""}`;
        const clipPath = markerClipPath(markers, idx);

        return (
          <button
            key={marker.id}
            type="button"
            data-testid="prompt-rail-marker"
            data-request-id={marker.id}
            data-loaded={marker.loaded ? "true" : "false"}
            data-active={marker.active ? "true" : "false"}
            aria-label={label}
            aria-current={marker.active ? "true" : undefined}
            aria-busy={isLoading || undefined}
            disabled={isLoading}
            onClick={() => handleMarkerClick(marker.id)}
            onMouseEnter={() => openTooltip(marker.id)}
            onMouseLeave={scheduleClose}
            onFocus={() => openTooltip(marker.id)}
            style={{
              top: `${marker.y}px`,
              ...(clipPath ? { clipPath } : {}),
            }}
            className="group absolute inset-x-0 flex h-6 -translate-y-1/2 cursor-pointer items-center justify-center focus-visible:outline-none disabled:cursor-wait"
          >
            {isLoading ? (
              <Spinner
                size="sm"
                className="h-2.5 w-2.5 text-[var(--muted-foreground)]"
              />
            ) : (
              <span
                aria-hidden="true"
                className={
                  !marker.loaded
                    ? "block h-[3px] w-[7px] rounded-full bg-[var(--muted-foreground)]/35 transition-all group-hover:w-[9px] group-hover:bg-[var(--muted-foreground)]/80 group-focus-visible:w-[9px] group-focus-visible:bg-[var(--foreground)] group-focus-visible:ring-2 group-focus-visible:ring-[var(--ring)]"
                    : marker.active
                      ? "block h-[3px] w-[10px] rounded-full bg-[var(--primary)] ring-2 ring-[var(--ring)] transition-all"
                      : "block h-[2px] w-[8px] rounded-full bg-[var(--muted-foreground)]/75 transition-all group-hover:w-[10px] group-hover:bg-[var(--foreground)] group-focus-visible:w-[10px] group-focus-visible:bg-[var(--foreground)] group-focus-visible:ring-2 group-focus-visible:ring-[var(--ring)]"
                }
              />
            )}
          </button>
        );
      })}

      {openMarker && (
        <div
          role="tooltip"
          data-testid="prompt-rail-tooltip"
          onMouseEnter={cancelClose}
          onMouseLeave={scheduleClose}
          style={tooltipPosStyle}
          className="absolute right-full z-30 pr-1.5"
        >
          <button
            type="button"
            data-testid="prompt-rail-tooltip-action"
            disabled={loadingTargetId === openMarker.id}
            aria-busy={loadingTargetId === openMarker.id || undefined}
            onClick={() => handleMarkerClick(openMarker.id)}
            className="block max-h-48 w-max max-w-[320px] cursor-pointer overflow-y-auto rounded-[var(--radius-block)] border border-[var(--border)] bg-[var(--card)] px-2.5 py-1.5 text-left text-[12px] leading-snug text-[var(--card-foreground)] shadow-md transition-colors hover:bg-[var(--secondary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)] disabled:cursor-wait"
          >
            <span
              className="mb-0.5 block text-[10px] tabular-nums text-[var(--muted-foreground)]"
              style={{ fontFamily: "var(--font-code)" }}
            >
              {openMarker.index + 1} of {markers.length}
              {!openMarker.loaded ? " · earlier" : ""}
            </span>
            <span className="block whitespace-pre-wrap break-words">
              {textFor(openMarker.id)}
            </span>
          </button>
        </div>
      )}
    </nav>
  );
}
