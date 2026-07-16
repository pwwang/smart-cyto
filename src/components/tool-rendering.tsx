"use client";

import { useEffect, useRef } from "react";
import { Wrench, Check, ChevronDown, Key } from "lucide-react";
import { Spinner } from "@/components/ui/spinner";
import { Streamdown } from "streamdown";

interface ToolReasoningProps {
  name: string;
  args?: object | unknown;
  status: string;
  result?: string;
  anchorId?: string;
}

function formatValue(value: unknown): string {
  if (Array.isArray(value)) return `[${value.length} items]`;
  if (typeof value === "object" && value !== null)
    return `{${Object.keys(value).length} keys}`;
  if (typeof value === "string") return `"${value}"`;
  return String(value);
}

export function ToolReasoning({ name, args, status, result, anchorId }: ToolReasoningProps) {
  const entries = args ? Object.entries(args) : [];
  const detailsRef = useRef<HTMLDetailsElement>(null);
  const isRunning = status === "executing" || status === "inProgress";
  const hasContent = entries.length > 0 || (result && result.length > 0);

  // Auto-open while executing, or when there's a result to show.
  // Keep open when result arrives so the user can read subagent output.
  useEffect(() => {
    if (!detailsRef.current) return;
    if (isRunning || result) {
      detailsRef.current.open = true;
    }
  }, [isRunning, result]);

  const statusIcon = isRunning ? (
    <Spinner size="sm" className="h-3 w-3" />
  ) : (
    <Check className="h-3 w-3 text-emerald-500" />
  );

  return (
    <div className="my-1.5" id={anchorId}>
      {hasContent ? (
        <details ref={detailsRef} open className="group">
          <summary className="flex items-center gap-2 cursor-pointer list-none text-sm text-[var(--muted-foreground)] hover:text-[var(--foreground)] transition-colors">
            {statusIcon}
            <Wrench className="h-3 w-3" />
            <span
              className="font-medium"
              style={{ fontFamily: "var(--font-code)" }}
            >
              {entries.map(([key]) => key).includes("subagent_type") ? `${name} (${entries.find(([key]) => key === "subagent_type")?.[1]})` : name}
            </span>
            <ChevronDown className="h-3 w-3 ml-auto transition-transform group-open:rotate-180" />
          </summary>
          <div className="ml-5 mt-1.5 rounded-md bg-[var(--secondary)] px-3 py-2 space-y-1">
            {entries.length > 0 && (
              <>
                {entries.map(([key, value]) => (
                  <div
                    key={key}
                    className="flex gap-2 min-w-0 text-xs"
                    style={{ fontFamily: "var(--font-code)" }}
                  >
                    <span className="text-[var(--muted-foreground)] shrink-0">
                      {key}:
                    </span>
                    <span className="text-[var(--foreground)] truncate">
                      {formatValue(value)}
                    </span>
                  </div>
                ))}
              </>
            )}
            {result && result.length > 0 && (
              name === "task" ? (
                <div className="mt-4 text-xs text-[var(--foreground)] max-h-48 overflow-y-auto prose dark:prose-invert max-w-none [&_h1]:text-sm [&_h2]:text-xs [&_h3]:text-xs [&_h4]:text-xs [&_p]:text-xs [&_li]:text-xs [&_th]:text-xs [&_td]:text-xs [&_pre]:text-xs [&_code]:text-xs [&_blockquote]:text-xs">
                  <Streamdown>{result}</Streamdown>
                </div>
              ) : (
                <div className="mt-1 text-xs text-[var(--foreground)] whitespace-pre-wrap break-words max-h-48 overflow-y-auto">
                  {result}
                </div>
              )
            )}
          </div>
        </details>
      ) : (
        <div className="flex items-center gap-2 text-sm text-[var(--muted-foreground)]">
          {statusIcon}
          <Wrench className="h-3 w-3" />
          <span
            className="font-medium"
            style={{ fontFamily: "var(--font-code)" }}
          >
            {name}
          </span>
        </div>
      )}
    </div>
  );
}
