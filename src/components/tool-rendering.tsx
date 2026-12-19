"use client";

import { useEffect, useRef, useState } from "react";
import { Check, ChevronDown, Copy } from "lucide-react";
import { Streamdown } from "streamdown";
import { displayPaths, formatMessageText } from "@/lib/message-display";
import { MarkdownImage } from "@/components/markdown-image";

/** How long the copy button wears its "Copied" tick. */
const COPIED_MS = 1500;

interface ToolReasoningProps {
  name: string;
  args?: object | unknown;
  status: string;
  result?: string;
  anchorId?: string;
}

/**
 * The statuses CopilotKit v2 hands a default tool renderer (`DefaultRenderProps`
 * in @copilotkit/react-core). There is no failure status — a call that errored
 * still arrives as `complete` — so a failed row is recognised from its result
 * payload instead, see `isErrorResult`.
 *
 * No timestamp or duration is passed down either, which is why these rows carry
 * no elapsed time: see docs/design/message-blocks.md.
 */
const RUNNING_STATUSES = new Set(["inProgress", "executing"]);

/**
 * A failed call is only ever inferred from the result payload. Nothing else in
 * the render props says so: AG-UI's `ToolMessage.error` and LangChain's
 * `ToolMessage.status` are both dropped before the renderer runs. Every MCP
 * tool in this app answers with JSON that carries `"status": "error"`, so
 * requiring that exact shape keeps ordinary results from being mislabelled.
 */
function isErrorResult(result?: string): boolean {
  const text = result?.trim();
  if (!text?.startsWith("{")) return false;
  try {
    const parsed: unknown = JSON.parse(text);
    if (typeof parsed !== "object" || parsed === null) return false;
    const { status, error } = parsed as { status?: unknown; error?: unknown };
    return status === "error" || typeof error === "string";
  } catch {
    return false;
  }
}

/**
 * The arguments worth showing or copying. `session_id` is injected per call by
 * the framework and says nothing about the call.
 */
function callArguments(entries: [string, unknown][]): [string, unknown][] {
  return entries.filter(([key, value]) => key !== "session_id" && value != null);
}

/** A dim single line of the arguments — "npcs 30 · 3 resolutions". */
function summarizeArgs(entries: [string, unknown][]): string {
  return entries
    .map(([key, value]) => {
      if (Array.isArray(value)) return `${value.length} ${key}`;
      // `value != null` is filtered above, but TypeScript can't carry that
      // narrowing through the callback — the explicit check is for the compiler.
      if (typeof value === "object" && value !== null) {
        return `${Object.keys(value).length} ${key}`;
      }
      const text = displayPaths(String(value));
      return `${key} ${text.length > 48 ? `${text.slice(0, 47)}…` : text}`;
    })
    .join(" · ");
}

/**
 * The one-line peek at a finished result shown on the collapsed row, so most
 * calls need no click. Results here are JSON more often than not (that is what
 * the MCP tools return), and their first raw line is just "{", so the payload's
 * own human-readable field wins when there is one.
 */
function summarizeResult(result?: string): string {
  const text = result?.trim();
  if (!text) return "";
  if (text.startsWith("{")) {
    try {
      const parsed = JSON.parse(text) as Record<string, unknown>;
      for (const key of ["content", "message", "status"]) {
        const value = parsed[key];
        if (typeof value === "string") return displayPaths(value);
      }
    } catch {
      // Not JSON — fall through to the raw first line.
    }
  }
  return displayPaths(
    text.split("\n").find((line) => line.trim() !== "") ?? ""
  );
}

/**
 * The result as plain text. It is JSON far more often than not — that is what
 * the MCP tools return — and it arrives as a single escaped line, so indenting
 * it is what makes a paste readable. Anything that is not JSON is passed
 * through as it came.
 */
function printableResult(result?: string): string {
  const text = result?.trim();
  if (!text) return "";
  if (text.startsWith("{")) {
    try {
      return JSON.stringify(JSON.parse(text), null, 2);
    } catch {
      // Not JSON — fall through to the raw text.
    }
  }
  return text;
}

/**
 * What the row's copy button writes: the call, its arguments, its result — the
 * three things a reader pastes into an issue. JSON arguments are inlined
 * rather than escaped, so `[0.4,0.5,0.8]` reads as one.
 */
function buildCopyText(
  label: string,
  entries: [string, unknown][],
  result?: string
): string {
  const lines = [label];
  for (const [key, value] of entries) {
    lines.push(`${key}: ${typeof value === "string" ? value : JSON.stringify(value)}`);
  }
  const body = printableResult(result);
  return body ? `${lines.join("\n")}\n\n${body}` : lines.join("\n");
}

export function ToolReasoning({ name, args, status, result, anchorId }: ToolReasoningProps) {
  const entries = args ? Object.entries(args) : [];
  const running = RUNNING_STATUSES.has(status);
  const failed = !running && isErrorResult(result);

  // Running calls open themselves, a failure stays open so the error is visible
  // without a click, and a finished call stays collapsed on its one-line peek
  // until the user opens it.
  const [opened, setOpened] = useState<boolean | null>(null);
  const expanded = failed || (opened ?? running);

  const subagentType = entries.find(([key]) => key === "subagent_type")?.[1];
  const isSubagent =
    name === "task" || name === "start_async_task" || subagentType !== undefined;
  const label = subagentType === undefined ? name : `${name} (${subagentType})`;

  const callArgs = callArguments(entries);
  const resultLine = summarizeResult(result);
  const summary = !running && resultLine ? resultLine : summarizeArgs(callArgs);

  // The row's own copy control. CopilotKit's per-message one is rendered above
  // the tool rows by the assistant-message slot (see src/app/page.tsx) — its
  // position here would otherwise sit between two rails and read as a control
  // on the tool block rather than on the prose it copies.
  const [copied, setCopied] = useState(false);
  const copiedTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(
    () => () => {
      if (copiedTimer.current !== null) clearTimeout(copiedTimer.current);
    },
    []
  );

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(buildCopyText(label, callArgs, result));
    } catch {
      // Clipboard refused (insecure context, denied permission): leave the row
      // showing the copy icon rather than a tick that copied nothing.
      return;
    }
    setCopied(true);
    if (copiedTimer.current !== null) clearTimeout(copiedTimer.current);
    copiedTimer.current = setTimeout(() => {
      copiedTimer.current = null;
      setCopied(false);
    }, COPIED_MS);
  };

  const dot = failed
    ? "bg-rose-600 dark:bg-rose-400"
    : running
      ? "bg-amber-600 animate-pulse dark:bg-amber-400"
      : "bg-emerald-600/85 dark:bg-emerald-400/85";

  const hasDetail = entries.length > 0 || (result?.length ?? 0) > 0;

  return (
    <div
      // `my-0.5` keeps two consecutive rows from touching — the rails of a run
      // of calls otherwise join into one unbroken line.
      className="relative my-0.5 pl-[18px]"
      id={anchorId}
      data-state={failed ? "failed" : running ? "running" : "done"}
    >
      {/* The rail this row hangs off — one hairline per call, so a run of calls
          reads as a line down the transcript. */}
      <span
        aria-hidden
        className="absolute top-0 bottom-0 left-[5px] w-px bg-[var(--border)]"
      />
      <div className="group/tool-row relative flex min-w-0 items-center gap-2.5 py-[5px] text-xs">
        <span
          aria-hidden
          className={`absolute top-1/2 -left-[17px] size-[7px] -translate-y-1/2 rounded-full ring-[1.5px] ring-[var(--background)] ${dot}`}
          data-testid="tool-status-dot"
        />
        <button
          type="button"
          data-testid="tool-row-toggle"
          onClick={() => setOpened(!expanded)}
          disabled={failed || !hasDetail}
          aria-expanded={expanded}
          className="flex min-w-0 flex-1 items-center gap-2.5 text-left disabled:cursor-default"
        >
          <span
            className="shrink-0 font-semibold text-[var(--foreground)]"
            style={{ fontFamily: "var(--font-code)" }}
          >
            {label}
          </span>
          {isSubagent && (
            <span className="shrink-0 rounded-[var(--radius-block)] border border-[var(--border)] px-1.5 py-px text-[10px] text-[var(--muted-foreground)]">
              subagent
            </span>
          )}
          {summary && (
            <span
              className={`truncate text-[11.5px] whitespace-nowrap ${
                failed
                  ? "text-rose-600 dark:text-rose-400"
                  : "text-[var(--muted-foreground)]"
              }`}
              style={{ fontFamily: "var(--font-code)" }}
            >
              {summary}
            </span>
          )}
        </button>
        {hasDetail && (
          <button
            type="button"
            data-testid="tool-copy-button"
            aria-label={copied ? "Copied" : "Copy tool call"}
            onClick={handleCopy}
            className="shrink-0 cursor-pointer rounded-[var(--radius-block)] p-0.5 text-[var(--muted-foreground)] opacity-0 transition-opacity group-hover/tool-row:opacity-100 group-focus-within/tool-row:opacity-100 focus-visible:opacity-100 hover:text-[var(--foreground)]"
          >
            {copied ? (
              <Check aria-hidden className="h-3 w-3" />
            ) : (
              <Copy aria-hidden className="h-3 w-3" />
            )}
          </button>
        )}
        {!failed && hasDetail && (
          <ChevronDown
            aria-hidden
            className={`h-3 w-3 shrink-0 text-[var(--muted-foreground)] transition-transform ${
              expanded ? "rotate-180" : ""
            }`}
          />
        )}
      </div>

      {expanded && hasDetail && (
        <div className="mt-1.5 mb-2 space-y-1 rounded-[var(--radius-block)] bg-[var(--secondary)] px-3 py-2.5">
          {entries.map(([key, value]) => (
            <div
              key={key}
              className="flex min-w-0 gap-2 text-xs"
              style={{ fontFamily: "var(--font-code)" }}
            >
              <span className="shrink-0 text-[var(--muted-foreground)]">{key}:</span>
              <span className="truncate text-[var(--foreground)]">
                {Array.isArray(value)
                  ? `[${value.length} items]`
                  : typeof value === "object" && value !== null
                    ? `{${Object.keys(value).length} keys}`
                    : typeof value === "string"
                      ? `"${displayPaths(value)}"`
                      : String(value)}
              </span>
            </div>
          ))}
          {/* A subagent's output is markdown and reads better rendered; it gets
              its own branched group below instead. */}
          {!isSubagent && result && <ToolResult result={result} />}
        </div>
      )}

      {isSubagent && expanded && result && (
        <div className="mb-2 ml-[3px] border-l border-dashed border-[var(--border)] pl-[14px]">
          <ToolResult result={result} markdown />
        </div>
      )}
    </div>
  );
}

function ToolResult({ result, markdown }: { result: string; markdown?: boolean }) {
  if (result.length === 0) return null;
  if (markdown) {
    return (
      <div className="prose dark:prose-invert max-h-48 max-w-none overflow-y-auto text-xs [&_blockquote]:text-xs [&_code]:text-xs [&_h1]:text-sm [&_h2]:text-xs [&_h3]:text-xs [&_h4]:text-xs [&_li]:text-xs [&_p]:text-xs [&_pre]:text-xs [&_td]:text-xs [&_th]:text-xs">
        <Streamdown components={{ img: MarkdownImage }}>
          {formatMessageText(result)}
        </Streamdown>
      </div>
    );
  }
  return (
    <div className="max-h-48 overflow-y-auto text-xs break-words whitespace-pre-wrap text-[var(--foreground)]">
      {displayPaths(result)}
    </div>
  );
}
