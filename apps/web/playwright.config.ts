import { defineConfig, devices } from "@playwright/test";

// The e2e run is hermetic: its own API (fresh SQLite + data dir, no LLM key -> keyword mode, dev auth) and its own
// Vite dev server, on ports that don't collide with `./run-dev.sh`.
const API = 8123, WEB = 5199;

export default defineConfig({
  testDir: "e2e",
  timeout: 60_000,
  expect: { timeout: 15_000 },
  fullyParallel: false,
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: { baseURL: `http://localhost:${WEB}`, trace: "retain-on-failure", screenshot: "only-on-failure" },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: [
    {
      command: `bash -c 'D=$(mktemp -d) && REFRACT_DATA_DIR=$D REFRACT_DATABASE_URL=sqlite:///$D/e2e.db REFRACT_LLM_ENABLED=false REFRACT_RATE_LIMIT_ENABLED=false ` +
        `GEMINI_API_KEY= GOOGLE_API_KEY= exec uv run --project ../api uvicorn refract.api.app:app --port ${API}'`,
      url: `http://localhost:${API}/api/health`, reuseExistingServer: false, timeout: 60_000,
    },
    {
      command: `REFRACT_API_URL=http://localhost:${API} pnpm exec vite --port ${WEB} --strictPort`,
      url: `http://localhost:${WEB}`, reuseExistingServer: false, timeout: 60_000,
    },
  ],
});
