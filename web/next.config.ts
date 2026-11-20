import type { NextConfig } from "next";
const config: NextConfig = {
  devIndicators: false,
  experimental: { useTypeScriptCli: false },
  async rewrites() {
    return [{ source: "/api/:path*", destination: "http://127.0.0.1:8000/:path*" }];
  },
};
export default config;
