// @ts-check
import node from "@astrojs/node";
import { defineConfig } from "astro/config";

// Every page renders on request from the exported JSON (see src/lib/data.ts),
// so new data shows up without a rebuild. Even the text pages render on request,
// because every page shows the data's as-of date.
export default defineConfig({
  site: "https://capitalradarlive.com",
  output: "server",
  adapter: node({ mode: "standalone" }),
  trailingSlash: "ignore",
  compressHTML: true,
  build: { inlineStylesheets: "always" },
  // The site has no forms that change state, and no POST endpoints.
  security: { checkOrigin: true },
  // No sessions: the site has no user state, and nothing should write to disk.
  session: false,
});
