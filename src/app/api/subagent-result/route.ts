import { NextRequest, NextResponse } from "next/server";
import { getAgentUrl } from "@/lib/agent-url";
import { forwardAuthHeaders } from "@/lib/auth";

/**
 * Convert a LangChain-format message (from LangGraph checkpoint state) to
 * AG-UI format suitable for display. Duplicated from the sessions route
 * to keep this endpoint self-contained.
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

export async function POST(req: NextRequest) {
  try {
    const body = await req.json().catch(() => ({}));
    const threadId = body.thread_id as string | undefined;
    const graphId =
      typeof body.graph_id === "string" ? body.graph_id : undefined;

    if (!threadId) {
      return NextResponse.json(
        { error: "thread_id is required" },
        { status: 400 }
      );
    }

    // Fetch the subagent thread's state from the LangGraph server
    const stateUrl = `${getAgentUrl()}/threads/${encodeURIComponent(threadId)}/state`;
    const authHeaders = forwardAuthHeaders(req);
    const fetchState = () =>
      Object.keys(authHeaders).length
        ? fetch(stateUrl, { headers: authHeaders })
        : fetch(stateUrl);

    const stateRes = await fetchState();
    let state: Record<string, unknown> | null = null;

    // The LangGraph dev server's thread registry is process-local: a thread
    // created by another server has checkpoints in the shared SQLite store but
    // no registry entry, so /state answers 404. Re-register it with its graph
    // binding (without one /state reads no checkpoint and returns 0 messages)
    // and retry once. Only 404 heals — auth and server errors pass through.
    if (!stateRes.ok && stateRes.status === 404 && graphId) {
      const registerRes = await fetch(`${getAgentUrl()}/threads`, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...authHeaders },
        body: JSON.stringify({
          thread_id: threadId,
          metadata: { graph_id: graphId },
        }),
      });

      if (registerRes.ok) {
        const retryRes = await fetchState();
        if (retryRes.ok) {
          state = (await retryRes.json()) as Record<string, unknown>;
          const retried = (state?.values as { messages?: unknown[] } | undefined)
            ?.messages;
          if (!retried || retried.length === 0) {
            return NextResponse.json(
              { error: "Subagent transcript unavailable" },
              { status: 502 }
            );
          }
        }
      }
    }

    if (!state) {
      if (!stateRes.ok) {
        return NextResponse.json(
          { error: `Failed to fetch subagent thread state (${stateRes.status})` },
          { status: 502 }
        );
      }
      state = (await stateRes.json()) as Record<string, unknown>;
    }

    const rawMessages = ((state?.values as { messages?: unknown } | undefined)
      ?.messages ?? []) as Array<Record<string, unknown>>;

    // Filter system messages and convert to AG-UI format
    const messages = rawMessages
      .filter((m) => m.type !== "system")
      .map(langChainToAGUIMessage);

    return NextResponse.json({ messages });
  } catch (error) {
    console.error("subagent-result API error:", error);
    return NextResponse.json(
      { error: "Failed to fetch subagent results" },
      { status: 500 }
    );
  }
}
