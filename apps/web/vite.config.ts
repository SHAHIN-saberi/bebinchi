import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

/**
 * Two jobs in one config:
 *
 * 1. the production build writes to `dist/`, which Django serves from the same
 *    origin (C-091), so no CORS rule and no second port exist;
 * 2. the dev server proxies `/api` and `/health` to Django, so the browser only
 *    ever talks to one origin and the CSRF cookie flow is identical in dev.
 */
export default defineConfig(({ command }) => ({
  // Built assets are served by Django/WhiteNoise under STATIC_URL, so the
  // bundle must be rooted there; the dev server keeps the site at "/".
  base: command === "build" ? "/static/" : "/",
  plugins: [react(), tailwindcss()],
  build: {
    outDir: "dist",
    emptyOutDir: true,
    sourcemap: false,
    rollupOptions: {
      output: {
        entryFileNames: "assets/app.js",
        chunkFileNames: "assets/[name].js",
        assetFileNames: "assets/[name][extname]",
      },
    },
  },
  server: {
    host: "0.0.0.0",
    port: 5173,
    strictPort: true,
    proxy: {
      "/api": { target: "http://127.0.0.1:8000", changeOrigin: false },
      "/health": { target: "http://127.0.0.1:8000", changeOrigin: false },
    },
  },
}));
