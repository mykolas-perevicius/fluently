import { defineConfig } from "@playwright/test";

/**
 * Runs against the containers, with a stand-in for Ollama (scripts/ci):
 *   docker compose -f docker-compose.yml -f scripts/ci/compose.yml up --build
 */
export default defineConfig({
  testDir: ".",
  // The stand-in for Ollama is shared, and each test looks at what it was sent
  workers: 1,
  fullyParallel: false,
  forbidOnly: true,
  retries: 0,
  timeout: 60_000,
  expect: { timeout: 15_000 },
  use: { baseURL: "http://localhost:5173", browserName: "chromium" },
  projects: [
    { name: "desktop", use: { viewport: { width: 1280, height: 800 } } },
    {
      name: "phone",
      use: {
        viewport: { width: 390, height: 844 },
        isMobile: true,
        hasTouch: true,
        deviceScaleFactor: 2,
      },
    },
  ],
});
