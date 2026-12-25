import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react()],
  server: {
    // System 1's frontend uses 5173.
    port: 5174,
    strictPort: true,
    // The browser talks only to this address, so the WI API needs no CORS setup.
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8001",
        rewrite: (path) => path.replace(/^\/api/, ""),
      },
    },
  },
  test: {
    environment: "jsdom",
    setupFiles: ["src/test/setup.ts"],
  },
});
