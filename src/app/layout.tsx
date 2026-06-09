"use client";

import "./globals.css";
import "@copilotkit/react-core/v2/styles.css";

import { CopilotKit } from "@copilotkit/react-core/v2";
import { ThemeProvider } from "@/hooks/use-theme";
import { SessionProvider } from "@/hooks/use-session-context";
// A2UI catalog: definitions + renderers in ./declarative-generative-ui/
// import { demonstrationCatalog } from "./declarative-generative-ui/renderers";

export default function RootLayout({
  children,
}: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en" suppressHydrationWarning>
      <head>
        <title>Smart-Cyto</title>
        <link
          rel="icon"
          type="image/svg+xml"
          href="/copilotkit-logo-mark.svg"
        />
      </head>
      <body className={`antialiased`} suppressHydrationWarning>
        <ThemeProvider>
          <CopilotKit
            runtimeUrl="/api/copilotkit"
            enableInspector={false}
            inspectorDefaultAnchor={{ horizontal: "right", vertical: "top" }}
            // a2ui={{ catalog: demonstrationCatalog }}
            openGenerativeUI={{}}
            useSingleEndpoint={false}
          >
            <SessionProvider>
              {children}
            </SessionProvider>
          </CopilotKit>
        </ThemeProvider>
      </body>
    </html>
  );
}
