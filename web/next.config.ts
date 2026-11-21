import type { NextConfig } from "next";
const config: NextConfig = {
  devIndicators: false,
  // Document feedback can require several consecutive claim checks on the local API.
  experimental: { useTypeScriptCli: false, proxyTimeout: 600_000 },
  async rewrites() {
    return [{ source: "/api/:path*", destination: "http://127.0.0.1:8000/:path*" }];
  },
};
export default config;
