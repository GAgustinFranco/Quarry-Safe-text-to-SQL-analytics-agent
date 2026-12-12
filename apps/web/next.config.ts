import type { NextConfig } from "next";

import { apiBaseUrl } from "./lib/config";

const nextConfig: NextConfig = {
  // Proxy the API under the web origin: no CORS, and the SSE stream is passed through as it arrives.
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${apiBaseUrl()}/:path*` }];
  },
};

export default nextConfig;
