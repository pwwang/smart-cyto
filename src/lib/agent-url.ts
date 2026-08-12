/**
 * Resolve the agent server URL at request time.
 *
 * Order: SC_AGENT_URL (the agent-side env var, also honored here so a single
 * `.env` setting works for both servers) → AGENT_URL →
 * LANGGRAPH_DEPLOYMENT_URL → localhost:8123 default.
 *
 * Read at request time (not module scope) so the Docker image — which bakes
 * the build without agent env vars — picks up runtime environment.
 */
export function getAgentUrl(): string {
  return (
    process.env.SC_AGENT_URL ||
    process.env.AGENT_URL ||
    process.env.LANGGRAPH_DEPLOYMENT_URL ||
    "http://localhost:8123"
  );
}
