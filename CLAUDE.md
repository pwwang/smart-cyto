# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

```bash
# Development (starts Next.js on :3000 + LangGraph agent on :8123)
npm run dev

# Individual servers
npm run dev:ui          # Next.js frontend only
npm run dev:agent       # LangGraph agent only (langgraph-cli dev)

# Install Python agent deps
npm run install:agent   # runs `uv sync` in agent/

# Build for production
npm run build           # Next.js build (standalone output)

# Docker
docker build -t smart-cyto .
docker compose -f docker-compose.test.yml up
```

No test suite exists yet. No linting is configured.

## Architecture

This is a **CopilotKit v2 + LangGraph** agent application. The frontend is Next.js 16 (React 19, TailwindCSS 4). The backend is a Python LangGraph agent built with `deepagents.create_deep_agent`.

### How it runs

Two servers run concurrently:
1. **Next.js** (port 3000) — serves the UI and the `/api/copilotkit` endpoint
2. **LangGraph agent** (port 8123) — `langgraph-cli dev` serves the agent graph

The CopilotKit API route (`src/app/api/copilotkit/[[...slug]]/route.ts`) creates a `CopilotRuntime` with a `LangGraphAgent` pointing at the agent server. Requests flow: **browser → /api/copilotkit → LangGraph agent → LLM**.

### Agent entry point (`agent/main.py`)

Uses `deepagents.create_deep_agent` (not `langchain.agents.create_agent`). Registers three tools and one subagent:

| Tool | Purpose |
|------|---------|
| `query_data` | Reads a CSV file (`agent/src/db.csv`) and returns rows for chart rendering |
| `generate_a2ui` | Dynamic A2UI — a secondary LLM (gpt-4.1) generates UI components at runtime |
| `search_flights` | Fixed-schema A2UI — returns pre-structured flight cards with data |

### Model configuration (`agent/src/config.py`)

The model is configured entirely via `SC_*` environment variables (not `OPENAI_*`):

- `SC_LLM_MODEL` — model name (required, e.g. `deepseek-v4-pro`)
- `SC_LLM_PROVIDER` — provider for `init_chat_model` (optional: `openai`, `deepseek`, `groq`, or custom)
- `SC_LLM_BASE_URL` — custom API base URL (optional)
- `SC_LLM_API_KEY` — API key (optional, falls back to provider default)
- `SC_LLM_TEMPERATURE` — temperature (optional)
- `SC_TESTING=true` — uses `MockModel` (keyword-based fake responses) instead of a real LLM

### DeepSeek reasoning_content patch (`agent/src/patch.py`)

DeepSeek thinking-mode models require `reasoning_content` to be round-tripped on every assistant message in multi-turn tool calls. LangChain's `_convert_message_to_dict` silently drops it from `additional_kwargs`. This patch monkey-patches `ChatDeepSeek._get_request_payload` to re-inject `reasoning_content` from the message objects back into the API request dict. Imported as a side effect in `config.py`. See LangChain issue #34166 and PR #34516.

### A2UI (Agent-to-User Interface)

Two patterns for agent-generated UI:

- **Fixed schema** (`a2ui_fixed_schema.py`): Pre-defined component tree loaded from `agent/src/a2ui/schemas/flight_schema.json`. Only data varies per invocation.
- **Dynamic schema** (`a2ui_dynamic_schema.py`): A secondary LLM (gpt-4.1 via `ChatOpenAI`) generates the component tree at runtime based on conversation context and catalog capabilities.

The frontend catalog is registered in `layout.tsx` and defined across two files:
- `src/app/declarative-generative-ui/definitions.ts` — Zod schemas for each component
- `src/app/declarative-generative-ui/renderers.tsx` — React renderers (type-checked against schemas)

### Subagents (`agent/src/subagents/demo.py`)

Uses `deepagents.AsyncSubAgent` to define a demo subagent with a `utc_now` tool. The subagent has its own graph (`demo_subagent`) registered in `langgraph.json` alongside the main `sample_agent`. The main agent references it via `subagents=[demo_subagent]` in `create_deep_agent`.

### Frontend layout

- `layout.tsx`: Wraps the app in `CopilotKit` provider with A2UI catalog and theme
- `page.tsx`: Renders `ExampleLayout` (chat + canvas side-by-side) with `CopilotChat` and `ExampleCanvas`
- `ExampleLayout`: Two modes (chat/app) toggled by frontend tools (`enableAppMode`, `enableChatMode`)
- `ExampleCanvas`: Reads/writes agent state via `useAgent()` hook — todo list with columns

Call stack:

<html>                                       // src/app/layout.tsx
  <body>
    <ThemeProvider>                          // src/hooks/use-theme.tsx — light/dark/system theme context
      <CopilotKit>                           // @copilotkit/react-core/v2 — connects to /api/copilotkit runtime
        <HomePage>                           // src/app/page.tsx
          ├─ useGenerativeUIExamples()       //   registers useComponent (charts), useHumanInTheLoop,
          │                                  //   useDefaultRenderTool (ToolReasoning), useFrontendTool (theme)
          └─ useExampleSuggestions()         //   registers chat suggestion pills

          └─ <ExampleLayout>                 // src/components/example-layout/index.tsx
               ├─ useFrontendTool("enableChatMode")  // switches mode → "chat"

               │  ┌── LEFT SIDEBAR (<aside> w-64)
               │  ├─ Logo (img + "Smart-Cyto")
               │  └─ {sidebarContent}
               │       └─ <SubAgentMonitor>  // src/components/subagent-monitor/index.tsx
               │            ├─ useAgent({ updates: [OnStateChanged] })
               │            ├─ reads agent.state.async_tasks
               │            └─ polls /api/subagent-status every 3s for running tasks

               │  ┌── CHAT AREA (flex-1)
               │  └─ {chatContent}
               │       └─ <CopilotChat>      // @copilotkit/react-core/v2 — chat UI
               │            ├─ attachments enabled
               │            ├─ input disclaimer hidden
               │            └─ internally uses useCopilotChat, renders messages,
               │               suggestions, generative UI components, tool calls

               │  ┌── STATE PANEL (commented out)
               │  └─ {appContent}
               │       └─ <ExampleCanvas>    // src/components/example-canvas/index.tsx
               │            ├─ useAgent() → agent.state?.todos
               │            └─ <TodoList>
               │                 ├─ <TodoColumn> (pending)
               │                 │    └─ <TodoCard> × N
               │                 └─ <TodoColumn> (completed)
               │                      └─ <TodoCard> × N

### State flow

Agent state lives in the LangGraph backend. The frontend reads via `agent.state` and writes via `agent.setState()`. The agent can also modify state via tools. CopilotKit syncs bidirectionally.

### Docker / production

In Docker, `langgraph-cli dev` is unavailable (requires Docker-in-Docker). Instead:
1. **`serve.py`** wraps the graph in FastAPI + `LangGraphAGUIAgent` (AG-UI protocol), adding a `MemorySaver` checkpointer
2. **`docker-route-override.ts`** replaces the API route to use `HttpAgent` (AG-UI client) instead of `LangGraphAgent`
3. **`entrypoint.sh`** starts both `serve.py` (port 8123) and the Next.js standalone server (port 3000)

The Dockerfile uses a two-stage build: Node.js builds the frontend, then a Python 3.12 slim image runs both.

## Environment variables

| Variable | Purpose |
|----------|---------|
| `SC_LLM_MODEL` | **Required.** Model name (e.g. `deepseek-v4-pro`) |
| `SC_LLM_PROVIDER` | Provider for `init_chat_model` |
| `SC_LLM_BASE_URL` | Custom API base URL |
| `SC_LLM_API_KEY` | API key |
| `SC_LLM_TEMPERATURE` | Model temperature |
| `SC_TESTING` | Set to `true` to use MockModel |
| `AGENT_URL` / `LANGGRAPH_DEPLOYMENT_URL` | Agent server URL (default: `http://localhost:8123`) |
| `LANGSMITH_API_KEY` | LangSmith tracing (optional) |
| `WORKING_DIRECTORY` | Agent working directory (default: `~/.smart-cyto`) |
| `COPILOTKIT_TELEMETRY_DISABLED` | Set to `true` to disable telemetry |
