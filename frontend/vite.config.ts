import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

/**
 * Read API_TOKEN for the dev proxy.
 *
 * In production nginx injects the bearer token (see nginx.conf.template) so it
 * never reaches the browser. `npm run dev` has to do the same thing, or every
 * request 401s — and the token must stay on this side of the proxy, out of the
 * bundle. Vite config runs in Node, so reading the repo's .env here is safe;
 * `import.meta.env`/`VITE_*` would NOT be, because those are inlined into the
 * client build and shipped to the browser.
 */
function apiToken(): string {
  if (process.env.API_TOKEN) return process.env.API_TOKEN;
  try {
    const env = readFileSync(resolve(__dirname, "../.env"), "utf8");
    const line = env.split("\n").find((l) => l.startsWith("API_TOKEN="));
    return line ? line.slice("API_TOKEN=".length).trim() : "";
  } catch {
    return "";
  }
}

const TOKEN = apiToken();
const TARGET = process.env.VITE_DEV_API_TARGET ?? "http://localhost:8000";

if (!TOKEN) {
  console.warn(
    "\n[dev] No API_TOKEN found (checked $API_TOKEN and ../.env).\n" +
      "      Requests through /api will return 401.\n",
  );
}

// The dev server proxies /api to the API, exactly as nginx does in production,
// so the browser always sees one origin. Without that the httpOnly session
// cookies would be cross-origin and every turn would start a new conversation.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: TARGET,
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, ""),
        configure: (proxy) => {
          proxy.on("proxyReq", (proxyReq) => {
            if (TOKEN) proxyReq.setHeader("Authorization", `Bearer ${TOKEN}`);
          });
          proxy.on("proxyRes", (proxyRes) => {
            // Server-Sent Events must not be buffered, or the whole reply
            // arrives at once and streaming looks broken in dev only.
            if (proxyRes.headers["content-type"]?.includes("text/event-stream")) {
              proxyRes.headers["cache-control"] = "no-cache";
              proxyRes.headers["x-accel-buffering"] = "no";
            }
          });
        },
      },
    },
  },
  build: { outDir: "dist", sourcemap: true },
});
