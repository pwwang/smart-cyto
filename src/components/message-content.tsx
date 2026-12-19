"use client";

import type { ComponentProps, ReactNode } from "react";
import { Streamdown } from "streamdown";
import { formatMessageText } from "@/lib/message-display";
import { MarkdownImage } from "@/components/markdown-image";

/**
 * The assistant message's default markdown renderer is a bare `Streamdown`
 * fed the stored message text. This slot override feeds it the display form
 * instead — repo paths relative and `@url:` image directives rendered — while
 * forwarding the props CopilotKit passes through (`content` is the only one
 * today, `className` etc. if that changes).
 */
type AssistantMarkdownProps = Omit<
  ComponentProps<typeof Streamdown>,
  "children"
> & { content: string };

export function AssistantMarkdown({
  content,
  ...props
}: AssistantMarkdownProps) {
  return (
    <Streamdown
      {...props}
      components={{ img: MarkdownImage, ...props.components }}
    >
      {formatMessageText(content)}
    </Streamdown>
  );
}

// The default user MessageRenderer's bubble classes. Overriding the renderer
// to reach the text should not restyle the bubble around it.
const USER_BUBBLE =
  "cpk:prose cpk:dark:prose-invert cpk:bg-muted cpk:relative cpk:max-w-[80%] cpk:rounded-[18px] cpk:px-4 cpk:py-1.5 cpk:inline-block cpk:whitespace-pre-wrap";

export function UserMarkdown({
  content,
  className,
}: {
  content: string;
  className?: string;
}) {
  return (
    <div className={USER_BUBBLE}>
      <Streamdown className={className}>{formatMessageText(content)}</Streamdown>
    </div>
  );
}

interface UserMessageShellProps {
  messageRenderer: ReactNode;
  toolbar: ReactNode;
  message: { id: string };
}

/**
 * The user message's `children` override replaces CopilotKit's wrapper (it
 * renders the branch inside a `display: contents` div), so the wrapper is
 * reproduced here. `data-request-id` is what the sticky-request stack measures
 * from the DOM order of these elements — see src/components/sticky-requests.
 */
export function UserMessageShell({
  messageRenderer,
  toolbar,
  message,
}: UserMessageShellProps) {
  return (
    <div
      className="copilotKitMessage copilotKitUserMessage cpk:flex cpk:flex-col cpk:items-end cpk:group cpk:pt-10"
      data-testid="copilot-user-message"
      data-message-id={message.id}
      data-request-id={message.id}
    >
      {messageRenderer}
      {toolbar}
    </div>
  );
}

interface AssistantMessageShellProps {
  markdownRenderer: ReactNode;
  toolbar: ReactNode;
  toolCallsView: ReactNode;
  /** The slot's own gate: false for a message with no text (or a running one). */
  toolbarVisible?: boolean;
  message: { id: string };
}

/**
 * CopilotKit renders the toolbar *after* the tool calls, which strands the copy
 * button between two rails in this tool-heavy transcript. Re-render the
 * message's slots with the toolbar above the tool-call view, and right-align it
 * the way the user message's toolbar already is. The default toolbar fills its
 * wrapper (`cpk:w-full`), so its direct child is narrowed to content width —
 * `justify-end` alone would have nothing to move.
 */
export function AssistantMessageShell({
  markdownRenderer,
  toolbar,
  toolCallsView,
  toolbarVisible,
  message,
}: AssistantMessageShellProps) {
  return (
    <div
      className="copilotKitMessage copilotKitAssistantMessage"
      data-testid="copilot-assistant-message"
      data-message-id={message.id}
    >
      {markdownRenderer}
      {toolbarVisible && (
        <div className="cpk:flex cpk:justify-end [&>div]:w-auto">{toolbar}</div>
      )}
      {toolCallsView}
    </div>
  );
}
