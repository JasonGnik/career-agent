import type { NextConfig } from "next";
const config: NextConfig = {
  devIndicators: false,
  // next dev otherwise recreates AGENTS.md when it detects a coding agent.
  agentRules: false,
  // Document feedback can require several consecutive claim checks on the local API.
  experimental: { useTypeScriptCli: false, proxyTimeout: 600_000 },
  async rewrites() {
    const apiOrigin = process.env.CAREER_API_ORIGIN || "http://127.0.0.1:8000";
    return [{ source: "/api/:path*", destination: `${apiOrigin}/:path*` }];
  },
};
export default config;
