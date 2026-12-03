import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  output: "standalone",
  // NOTE: `@copilotkit/runtime` must NOT be listed in serverExternalPackages.
  // It was in the template's initial commit, but since CopilotKit 1.71 the
  // package ships a restructured dist (subpath exports with both .mjs/.cjs).
  // Leaving it external made the server bundle `require()` the ESM artifact at
  // runtime ("Cannot use import statement outside a module") while collecting
  // page data for /api/copilotkit/[[...slug]]. Bundling it instead works.
};

export default nextConfig;
