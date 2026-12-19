"use client";

import { useState, type ComponentProps } from "react";

/**
 * Markdown figures render through this wrapper so a loading image shows a
 * 4:3 shimmer box (with its alt text) instead of blank space. The image stays
 * in the DOM at `opacity-0` until `onLoad`; a cached image fires `onLoad`
 * immediately. A failed image swaps to a short note rather than pulsing forever.
 */
export function MarkdownImage({
  src,
  alt,
  className,
  onLoad,
  onError,
  ...props
}: ComponentProps<"img">) {
  const [status, setStatus] = useState<"loading" | "loaded" | "error">("loading");
  const altText = typeof alt === "string" ? alt : "";

  return (
    <span className="my-3 grid">
      {status === "loading" && (
        <span
          data-testid="markdown-image-skeleton"
          role="status"
          aria-label="Loading figure"
          className="col-start-1 row-start-1 flex aspect-[4/3] w-full animate-pulse items-end justify-center rounded-lg bg-stone-100 p-2 text-xs text-stone-500 dark:bg-stone-800 dark:text-stone-400"
        >
          {altText}
        </span>
      )}
      {status === "error" ? (
        <span className="col-start-1 row-start-1 rounded-lg border border-[var(--border)] p-3 text-xs text-stone-500 dark:text-stone-400">
          {altText ? `${altText} — Figure unavailable` : "Figure unavailable"}
        </span>
      ) : (
        <img
          {...props}
          src={src}
          alt={alt}
          onLoad={(e) => {
            onLoad?.(e);
            setStatus("loaded");
          }}
          onError={(e) => {
            onError?.(e);
            setStatus("error");
          }}
          className={`col-start-1 row-start-1 h-auto max-w-full self-start ${
            status === "loaded"
              ? "opacity-100 transition-opacity"
              : "opacity-0"
          } ${className ?? ""}`}
        />
      )}
    </span>
  );
}
