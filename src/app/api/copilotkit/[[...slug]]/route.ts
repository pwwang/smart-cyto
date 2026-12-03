import {
  CopilotRuntime,
  createCopilotEndpoint,
} from "@copilotkit/runtime/v2";
import { LangGraphAgent } from "@copilotkit/runtime/langgraph";
import { handle } from "hono/vercel";
import { AutoStopAgentRunner } from "@/lib/auto-stop-runner";
import { getAgentUrl } from "@/lib/agent-url";
import {
  cookieBearerToken,
  currentUser,
  type AuthUser,
} from "@/lib/auth";

/**
 * Convert a LangChain-format message (from LangGraph checkpoint state) to
 * AG-UI format so it can be included in the RunAgentInput messages array.
 * This prevents the @ag-ui/langgraph regeneration-path "Message not found"
 * error when the frontend sends only a new message to an existing thread.
 */
function langChainToAGUIMessage(msg: Record<string, unknown>): Record<string, unknown> {
  let content = "";
  if (typeof msg.content === "string") {
    content = msg.content;
  } else if (Array.isArray(msg.content)) {
    content = (msg.content as Array<Record<string, unknown>>)
      .filter((c) => c.type === "text")
      .map((c) => String(c.text ?? ""))
      .join("");
  }

  const base = { id: msg.id as string, content };

  switch (msg.type) {
    case "human":
      return { ...base, role: "user" };
    case "ai":
      return {
        ...base,
        role: "assistant",
        toolCalls: ((msg.tool_calls as Array<Record<string, unknown>>) || []).map(
          (tc) => ({
            id: tc.id,
            type: "function",
            function: {
              name: tc.name,
              arguments:
                typeof tc.args === "string"
                  ? tc.args
                  : JSON.stringify(tc.args),
            },
          })
        ),
      };
    case "system":
      return { ...base, role: "system" };
    case "tool":
      return {
        ...base,
        role: "tool",
        toolCallId: msg.tool_call_id as string,
      };
    default:
      return { ...base, role: "user" };
  }
}

const defaultAgent = new LangGraphAgent({
  deploymentUrl: getAgentUrl(),
  graphId: "main_agent",
  langsmithApiKey: process.env.LANGSMITH_API_KEY || "",
  assistantConfig: {
    recursion_limit: 10000,
  },
});

// Patch runAgentStream on the PROTOTYPE (not the instance) because the
// CopilotKit runtime calls cloneAgentForRequest() which calls agent.clone()
// for every request. clone() uses Object.create(Object.getPrototypeOf(this)),
// so changes to the prototype affect all clones.
//
// The error: when the frontend sends only a new message (without full history)
// to an existing thread, @ag-ui/langgraph's prepareStream sees more messages
// in thread state than incoming, triggers the regeneration path, and
// getCheckpointByMessage fails because the new message ID doesn't exist in
// any checkpoint.
//
// The fix: catch the error, fetch the thread's existing state messages, merge
// them into the incoming messages so the count passes the regeneration check,
// and retry. langGraphDefaultMergeState deduplicates by ID, so only the
// genuinely new message is added to the thread.

// Get the AG-UI LangGraphAgent prototype (where runAgentStream is defined)
// Prototype chain: defaultAgent → LangGraphAgent$1 → LangGraphAgent → AbstractAgent
const aguiLangGraphProto = Object.getPrototypeOf(
  Object.getPrototypeOf(defaultAgent)
);
const origRunAgentStream = aguiLangGraphProto.runAgentStream as (
  e: unknown,
  t: unknown
) => Promise<void>;

// Patch dispatchEvent to suppress MESSAGES_SNAPSHOT while a message or
// tool call is in progress. Without this, the @ag-ui/langgraph adapter
// sends MESSAGES_SNAPSHOT on every subgraph switch (e.g. entering a
// subagent node). The client-side @ag-ui/client pipeline replaces its
// entire in-memory message list when it receives MESSAGES_SNAPSHOT,
// evicting any TEXT_MESSAGE_START / TOOL_CALL_START messages that were
// not yet persisted. When the corresponding TEXT_MESSAGE_END /
// TOOL_CALL_END events arrive, the client cannot find the message and
// skips the onNewMessage / onNewToolCall callbacks — so CopilotKit React
// never learns about the completed message, and the UI appears to hang.
//
// IMPORTANT: The CopilotKit runtime wraps LangGraphAgent in a
// LangGraphAgent$1 subclass (see node_modules/@copilotkit/runtime/dist/
// lib/runtime/agent-integrations/langgraph/agent.mjs) that has its OWN
// dispatchEvent override. We must patch THAT dispatchEvent, not the one
// on AbstractAgent.prototype — otherwise our patch is shadowed.
//
// Prototype chain:
//   defaultAgent → LangGraphAgent$1.prototype → LangGraphAgent.prototype
//   → HttpAgent.prototype → AbstractAgent.prototype
const copilotKitAgentProto = Object.getPrototypeOf(defaultAgent);
// LangGraphAgent$1.prototype.dispatchEvent — the one that actually runs
const origCopilotKitDispatchEvent: (e: { type: string }) => boolean =
  (copilotKitAgentProto as Record<string, unknown>).dispatchEvent as (
    e: { type: string }
  ) => boolean;
// eslint-disable-next-line @typescript-eslint/no-explicit-any
// Patch getStateAndMessagesSnapshots (the source of every MESSAGES_SNAPSHOT —
// thread connect, subgraph switches, run end) to convert checkpoint messages
// with OUR conversion instead of the adapter's. The adapter's conversion
// (h() in @ag-ui/langgraph) includes system messages and mangles/truncates
// multi-tool-call and subagent messages; the @ag-ui client REPLACES its
// entire in-memory list on MESSAGES_SNAPSHOT, so one bad snapshot wipes the
// chat — this is why restored conversations stopped rendering mid-thread.
const origGetStateAndMessagesSnapshots = (aguiLangGraphProto as Record<string, unknown>)
  .getStateAndMessagesSnapshots as (threadId: string) => Promise<void>;
// eslint-disable-next-line @typescript-eslint/no-explicit-any
(aguiLangGraphProto as any).getStateAndMessagesSnapshots = async function (
  this: any,
  threadId: string
): Promise<void> {
  try {
    const state = await this.client.threads.getState(threadId);
    const rawMessages = (state?.values?.messages ?? []) as Array<Record<string, unknown>>;
    const messages = rawMessages
      .filter((m) => m.type !== "system")
      .map(langChainToAGUIMessage);
    // Order matches the original: STATE_SNAPSHOT first, then MESSAGES_SNAPSHOT.
    // Both flow through the (patched) dispatchEvent, so the MESSAGES_SNAPSHOT
    // suppression during streaming still applies.
    this.dispatchEvent({
      type: "STATE_SNAPSHOT",
      snapshot: this.getStateSnapshot(state),
    });
    this.dispatchEvent({ type: "MESSAGES_SNAPSHOT", messages });
  } catch (err) {
    console.warn("[SmartCyto] snapshot re-conversion failed; using adapter's:", err);
    return origGetStateAndMessagesSnapshots.call(this, threadId);
  }
};

(copilotKitAgentProto as any).dispatchEvent = function (
  this: any,
  e: { type: string }
): boolean {
  if (
    e.type === "MESSAGES_SNAPSHOT" &&
    this.getMessageInProgress?.(this.activeRun?.id)
  ) {
    // MESSAGES_SNAPSHOT while a message (text or tool call) is still
    // being streamed — suppress to avoid corrupting the client-side
    // message list. The final snapshot at run-end will still deliver
    // the complete state (by then messagesInProcess is cleared).
    return true;
  }
  return origCopilotKitDispatchEvent.call(this, e);
};

// eslint-disable-next-line @typescript-eslint/no-explicit-any
aguiLangGraphProto.runAgentStream = async function (
  this: any,
  e: any,
  t: any
): Promise<void> {
  try {
    return await origRunAgentStream.call(this, e, t);
  } catch (err: unknown) {
    const message = err instanceof Error ? err.message : String(err);
    if (message === "Message not found") {
      console.warn(
        "[SmartCyto] 'Message not found' in checkpoint — " +
          "frontend sent messages without full history. " +
          "Falling back to fresh run by merging state messages."
      );
      const threadId = e?.threadId as string | undefined;
      if (threadId) {
        try {
          const state = await this.client.threads.getState(threadId);
          const stateMsgs = state?.values?.messages ?? [];

          // Convert LangChain-format state messages to AG-UI format
          const aguiMsgs = stateMsgs
            .filter((m: Record<string, unknown>) => m.type !== "system")
            .map(langChainToAGUIMessage);

          // Only add messages that aren't already in the input
          const incomingMsgs: Array<{ id: string }> = e?.messages || [];
          const existingIds = new Set(incomingMsgs.map((m: { id: string }) => m.id));
          const newMsgs = aguiMsgs.filter(
            (m: Record<string, unknown>) => !existingIds.has(m.id as string)
          );

          if (newMsgs.length > 0) {
            console.warn(
              `[SmartCyto] Adding ${newMsgs.length} state messages to input to prevent regeneration path`
            );
            return await origRunAgentStream.call(
              this,
              {
                ...e,
                messages: [...incomingMsgs, ...newMsgs],
              },
              t
            );
          }
        } catch (stateErr) {
          console.warn(
            "[SmartCyto] Failed to fetch thread state for fallback:",
            stateErr
          );
        }
      }
    }
    // Handle JSON.parse failures — the CopilotKit frontend may send
    // messages with malformed JSON in tool call arguments. Log details
    // and sanitize them before retrying.
    if (
      err instanceof SyntaxError &&
      message.includes("JSON") &&
      Array.isArray(e?.messages)
    ) {
      console.warn(
        "[SmartCyto] JSON parse error — inspecting messages for malformed tool call arguments..."
      );
      for (let i = 0; i < e.messages.length; i++) {
        const m = e.messages[i];
        if (m.role === "assistant" && Array.isArray(m.toolCalls)) {
          for (let j = 0; j < m.toolCalls.length; j++) {
            const tc = m.toolCalls[j];
            const args = tc?.function?.arguments;
            if (typeof args === "string") {
              try {
                JSON.parse(args);
              } catch {
                console.warn(
                  `[SmartCyto] Malformed tool call arguments at msg[${i}].toolCalls[${j}]:`,
                  `name=${tc?.function?.name}`,
                  `args (first 200 chars)=${args.substring(0, 200)}`
                );
              }
            }
          }
        }
      }
      // Re-serialize all tool call arguments: if already a valid JSON
      // string, use as-is; if an object, stringify; if a malformed
      // string, stringify it as a plain string value (fallback).
      const fixed = e.messages.map((m: Record<string, unknown>) => {
        if (m.role !== "assistant" || !Array.isArray(m.toolCalls)) return m;
        return {
          ...m,
          toolCalls: (m.toolCalls as Array<Record<string, unknown>>).map(
            (tc: Record<string, unknown>) => {
              const fn = (tc.function || {}) as Record<string, unknown>;
              const args = fn.arguments;
              let safeArgs: string;
              if (typeof args === "string") {
                try {
                  JSON.parse(args); // already valid
                  safeArgs = args;
                } catch {
                  // Malformed — wrap as a string value so it round-trips
                  safeArgs = JSON.stringify(String(args));
                }
              } else if (args !== null && typeof args === "object") {
                safeArgs = JSON.stringify(args);
              } else {
                safeArgs = JSON.stringify(String(args ?? ""));
              }
              return {
                ...tc,
                function: { ...fn, arguments: safeArgs },
              };
            }
          ),
        };
      });
      console.warn("[SmartCyto] Retrying with sanitized tool call arguments.");
      return await origRunAgentStream.call(
        this,
        { ...e, messages: fixed },
        t
      );
    }
    throw err;
  }
};

const requestUserCache = new WeakMap<Request, Promise<AuthUser | null>>();

function resolveRequestUser(request: Request): Promise<AuthUser | null> {
  let pending = requestUserCache.get(request);
  if (!pending) {
    pending = currentUser(request);
    requestUserCache.set(request, pending);
  }
  return pending;
}

const runtime = new CopilotRuntime({
  agents: async ({ request }) => {
    const bearer = cookieBearerToken(request);
    const user = await resolveRequestUser(request);
    const propertyHeaders: Record<string, string> = {};
    if (bearer) {
      propertyHeaders.authorization = bearer;
    }
    const configurable: Record<string, unknown> = {};
    if (user?.id) {
      configurable.user_id = user.id;
    }
    const shared = {
      deploymentUrl: getAgentUrl(),
      langsmithApiKey: process.env.LANGSMITH_API_KEY || "",
      ...(Object.keys(propertyHeaders).length ? { propertyHeaders } : {}),
    };
    const configurableOpt = Object.keys(configurable).length
      ? { configurable }
      : {};
    return {
      default: new LangGraphAgent({
        ...shared,
        graphId: "main_agent",
        assistantConfig: {
          recursion_limit: 10000,
          ...configurableOpt,
        },
      }),
      suggest: new LangGraphAgent({
        ...shared,
        graphId: "suggest_agent",
        assistantConfig: {
          recursion_limit: 5,
          ...configurableOpt,
        },
      }),
    };
  },
  runner: new AutoStopAgentRunner(),
  openGenerativeUI: true,
  a2ui: {
    injectA2UITool: false,
  },
});

const app = createCopilotEndpoint({
  runtime,
  basePath: "/api/copilotkit",
});

export const GET = handle(app);
export const POST = handle(app);
