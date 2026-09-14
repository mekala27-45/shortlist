import type { NextConfig } from "next";

const config: NextConfig = {
  reactStrictMode: true,
  // Every page reads live data from the API. Prerendering them at build time
  // would ship a dashboard showing whatever the database held when Vercel last
  // deployed, which is worse than useless for a queue.
  typedRoutes: true,
};

export default config;
