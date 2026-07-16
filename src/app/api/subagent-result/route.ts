import { NextRequest, NextResponse } from "next/server";

const AGENT_SERVER =
  process.env.AGENT_URL ||
  process.env.LANGGRAPH_DEPLOYMENT_URL ||
  "http://localhost:8123";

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

    if (!threadId) {
      return NextResponse.json(
        { error: "thread_id is required" },
        { status: 400 }
      );
    }

    // Fetch the subagent thread's state from the LangGraph server
    const stateUrl = `${AGENT_SERVER}/threads/${encodeURIComponent(threadId)}/state`;
    const stateRes = await fetch(stateUrl);

    if (!stateRes.ok) {
      return NextResponse.json(
        { error: `Failed to fetch subagent thread state (${stateRes.status})` },
        { status: 502 }
      );
    }

    const state = await stateRes.json();
    const rawMessages = (state?.values?.messages ?? []) as Array<Record<string, unknown>>;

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
