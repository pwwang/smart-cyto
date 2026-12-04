"use client";

/** A session has nothing to show until its first message arrives. */
export function shouldShowEmptyState(
  messages: ReadonlyArray<unknown> | null | undefined
): boolean {
  return !messages || messages.length === 0;
}

/**
 * The blank-conversation placeholder: logo plus one tip. Rendered as a
 * pointer-events-none overlay inside ChatLayout's messages region, so it
 * never covers the composer.
 */
export function EmptyChatState() {
  return (
    <div
      data-testid="empty-chat-state"
      className="flex select-none flex-col items-center gap-5 px-6 text-center"
    >
      <img
        src="/smart-cyto.png"
        alt="Smart-Cyto"
        className="h-24 w-24 object-contain opacity-80"
      />
      <p className="max-w-md text-sm leading-relaxed text-stone-400 dark:text-stone-500">
        Tip: describe your dataset or question — for example, &apos;Load the
        samples in prepared-data and run QC.&apos;
      </p>
    </div>
  );
}
