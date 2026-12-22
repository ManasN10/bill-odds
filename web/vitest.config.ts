import { configDefaults, defineConfig } from "vitest/config";

// Unit tests only. e2e/ holds the Playwright smoke tests, which need a built site and run with
// `npm run test:e2e`; loading them under Vitest fails before any test runs.
export default defineConfig({
  test: {
    exclude: [...configDefaults.exclude, "e2e/**"],
  },
});
