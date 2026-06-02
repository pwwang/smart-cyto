"use client";

import { SmartCytoLayout } from "@/components/smart-cyto-layout";
import { SubAgentMonitor } from "@/components/subagent-monitor";
import { useGenerativeUIExamples, useExampleSuggestions } from "@/hooks";

import { CopilotChat } from "@copilotkit/react-core/v2";

export default function HomePage() {
  useGenerativeUIExamples();
  useExampleSuggestions();

  return (
    <SmartCytoLayout
      chatContent={
        <CopilotChat
          attachments={{ enabled: true }}
          input={{ disclaimer: () => null, className: "pb-6" }}
        />
      }
      sidebarContent={<SubAgentMonitor />}
    />
  );
}
