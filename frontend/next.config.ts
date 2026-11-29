import type { NextConfig } from "next";

const internalApiBase =
  process.env.INTERNAL_API_BASE_URL ?? "http://localhost:8000/api/v1";

const nextConfig: NextConfig = {
  poweredByHeader: false,
  skipTrailingSlashRedirect: true,
  agentRules: false,
  async rewrites() {
    const normalized = internalApiBase.replace(/\/+$/, "");
    const backendOrigin = normalized.replace(/\/api\/v1$/, "");
    return [
      {
        source: "/api/v1/:path*",
        destination: `${normalized}/:path*/`,
      },
      {
        source: "/health/:path*",
        destination: `${backendOrigin}/health/:path*/`,
      },
    ];
  },
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "X-Frame-Options", value: "DENY" },
          { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
        ],
      },
    ];
  },
};

export default nextConfig;
