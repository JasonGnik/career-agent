import type { NextConfig } from "next";

const desktop = process.env.NEXT_PUBLIC_CAREER_DESKTOP === '1';
const config: NextConfig = {
  ...(desktop && { output: 'export', env: { NEXT_PUBLIC_CAREER_ACCOUNTS: '1' } }),
  devIndicators: false,
  // next dev otherwise recreates AGENTS.md when it detects a coding agent.
  agentRules: false,
  // Drafted answers can require several consecutive claim checks.
  experimental: { useTypeScriptCli: false, proxyTimeout: 600_000 },
  rewrites: desktop ? undefined : async () => {
    if (process.env.VERCEL && (!process.env.CAREER_API_ORIGIN?.startsWith("https://") ||
      process.env.NEXT_PUBLIC_CAREER_ACCOUNTS !== "1" || process.env.NEXT_PUBLIC_CAREER_HOSTED !== "1")) {
      throw new Error("Set the hosted account flags and HTTPS API origin before deploying.");
    }
    const apiOrigin = process.env.CAREER_API_ORIGIN || "http://127.0.0.1:8000";
    return [{ source: "/api/:path*", destination: `${apiOrigin}/:path*` }];
  },
};
export default config;
