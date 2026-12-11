/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  compress: false, // gzip in the rewrite proxy buffers SSE
  distDir: process.env.NEXT_DIST_DIR || ".next",
  async rewrites() {
    return [
      {
        source: "/api/:path*",
        destination: `${process.env.PAPERTRADE_API_ORIGIN || "http://127.0.0.1:8011"}/api/:path*`,
      },
    ];
  },
};

module.exports = nextConfig;
