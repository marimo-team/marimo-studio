import { defineConfig, devices } from "@playwright/test";
import { availableParallelism } from "node:os";

import { e2eBrowserUse } from "./scripts/browser.ts";

export default defineConfig({
  testDir: "./tests",
  timeout: process.platform === "win32" ? 180_000 : 90_000,
  fullyParallel: true,
  forbidOnly: Boolean(process.env.CI),
  retries: 0,
  workers: Math.min(process.env.CI ? 8 : 4, availableParallelism()),
  reporter: "list",
  expect: { timeout: 15_000 },
  use: {
    screenshot: "only-on-failure",
    trace: "retain-on-failure",
  },
  projects: [
    {
      name: "chromium",
      use: { ...devices["Desktop Chrome"], ...e2eBrowserUse },
    },
  ],
});
