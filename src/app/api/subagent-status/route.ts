import { NextResponse } from "next/server";

const AGENT_URL =
  process.env.AGENT_URL ||
  process.env.LANGGRAPH_DEPLOYMENT_URL ||
  "http://localhost:8123";

export async function POST(req: Request) {
  try {
    const { tasks } = (await req.json()) as {
      tasks: { task_id: string; thread_id: string; run_id: string }[];
    };

    if (!tasks?.length) return NextResponse.json({ statuses: {} });

    const statuses: Record<string, string> = {};

    await Promise.all(
      tasks.map(async ({ task_id, thread_id, run_id }) => {
        try {
          const res = await fetch(
            `${AGENT_URL}/threads/${thread_id}/runs/${run_id}`,
          );
          if (res.ok) {
            const run = await res.json();
            statuses[task_id] = run.status ?? run["status"];
          }
        } catch {
          // keep stale status on network error
        }
      }),
    );

    return NextResponse.json({ statuses });
  } catch {
    return NextResponse.json({ statuses: {} }, { status: 500 });
  }
}
