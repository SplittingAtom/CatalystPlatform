import { defineConfig } from "@playwright/test";

// Live-environment evidence runs for the Foundry app (Catalyst Agents Gate 3).
// Credentials come from the environment, never from the repo:
//   CATALYST_E2E_EMAIL / CATALYST_E2E_PASSWORD, optional FOUNDRY_BASE_URL / CATALYST_API_URL.
export default defineConfig({
  testDir: "./e2e",
  timeout: 240_000,
  retries: 0,
  workers: 1,
  reporter: [["list"]],
  use: {
    baseURL: process.env.FOUNDRY_BASE_URL ?? "https://foundry.atom.splittingatom.io",
    headless: true,
    screenshot: "only-on-failure",
    trace: "retain-on-failure",
  },
  outputDir: "./e2e-results",
});
