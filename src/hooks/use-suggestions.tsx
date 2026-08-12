/**
 * Suggestion pills shown in the chat UI. Each suggestion triggers a specific
 * feature when clicked.
 */
import { useConfigureSuggestions } from "@copilotkit/react-core/v2";
import showcaseConfig from "../../showcase.json";

const showcase = showcaseConfig.showcase;

export const useSuggestions = () => {
  useConfigureSuggestions({
    suggestions: [
      { title: "Get started", message: "Introduce this agent" },
      { title: "Discover dataset", message: "Discover dataset in current working directory" },
      { title: "List subagents", message: "List builtin subagents" },
      { title: "List tools", message: "List builtin tools" }
    ],
    available: "before-first-message",
  });
};
