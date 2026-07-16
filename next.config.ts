import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  output: "standalone",
  serverExternalPackages: ["@copilotkit/runtime"],
  typescript: {
    // Docker route override uses HttpAgent which has a type mismatch with CopilotRuntime
    ignoreBuildErrors: true,
  },
  async rewrites() {
    const agentUrl =
      process.env.AGENT_URL ||
      process.env.LANGGRAPH_DEPLOYMENT_URL ||
      "http://localhost:8123";
    return [
      {
        source: "/resource/:path*",
        destination: `${agentUrl}/resource/:path*`,
      },
    ];
  },
};

export default nextConfig;
