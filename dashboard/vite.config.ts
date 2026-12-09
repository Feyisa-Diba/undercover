import { fileURLToPath } from "node:url";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// Only npm run dev and npm run build read .env, from the repo root, and Vite
// reads VITE_* from the environment either way, so a build on a server with no
// .env works. The unit tests and the end-to-end tests set their own values, so
// the checks never read it.
const REPO_ROOT = fileURLToPath(new URL("..", import.meta.url));
const READS_ENV = new Set(["development", "production"]);

export default defineConfig(({ mode }) => ({
  plugins: [react()],
  envDir: READS_ENV.has(mode) ? REPO_ROOT : false,
  // The libraries go in chunks of their own, so no chunk is over 500 kB.
  build: {
    rolldownOptions: {
      output: {
        codeSplitting: {
          groups: [
            { name: "supabase", test: /node_modules[\\/]@supabase[\\/]/ },
            {
              name: "react",
              test: /node_modules[\\/](react|react-dom|scheduler)[\\/]/,
            },
            { name: "vendor", test: /node_modules/ },
          ],
        },
      },
    },
  },
  server: {
    proxy: { "/api": process.env.UNDERCOVER_API ?? "http://127.0.0.1:8000" },
  },
  test: {
    environment: "jsdom",
    env: {
      VITE_SUPABASE_URL: "https://supabase.test",
      VITE_SUPABASE_PUBLISHABLE_KEY: "test-publishable-key",
    },
    setupFiles: ["src/setupTests.ts"],
    coverage: {
      include: ["src/**"],
      exclude: ["src/main.tsx"],
      thresholds: { statements: 80 },
    },
  },
}));
