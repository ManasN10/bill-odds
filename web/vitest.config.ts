import path from "node:path";
import { configDefaults, defineConfig } from "vitest/config";

// Unit tests only. e2e/ holds the Playwright smoke tests, which need a built site and run with
// `npm run test:e2e`; loading them under Vitest fails before any test runs.
export default defineConfig({
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "src"),
      // `server-only` throws outside a React Server Component build; the server code's tests
      // import it directly, so it is an empty module here.
      "server-only": path.resolve(__dirname, "src/server/testing/empty.ts"),
    },
  },
  test: {
    exclude: [...configDefaults.exclude, "e2e/**"],
  },
});
