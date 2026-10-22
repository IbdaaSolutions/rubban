import { defineConfig, devices } from "@playwright/test";

import { E2E_INFO, PORT, PYTHON } from "./tests/e2e/demo";

// The board is tested against a real Rubban service over a seeded, throwaway demo harbour
// (tests/fixtures/board_demo.py). RUBBAN_PYTHON selects the interpreter (default: uv run python).

export default defineConfig({
  testDir: "tests/e2e",
  fullyParallel: false,
  workers: 1,
  reporter: [["list"]],
  use: { baseURL: `http://127.0.0.1:${PORT}`, trace: "off" },
  webServer: {
    command: `cd .. && ${PYTHON} tests/fixtures/board_demo.py --port ${PORT} --composer --terminal --console --answer`,
    env: { RUBBAN_E2E_INFO: E2E_INFO },
    url: `http://127.0.0.1:${PORT}/api/v1/auth/methods`,
    reuseExistingServer: false,
    timeout: 30_000,
  },
  projects: [
    { name: "phone", use: { ...devices["Pixel 7"], viewport: { width: 360, height: 780 } } },
    { name: "foldable", use: { viewport: { width: 700, height: 840 } } },
    { name: "phone-390", use: { ...devices["Pixel 7"], viewport: { width: 390, height: 844 } } },
    { name: "tablet", use: { viewport: { width: 1024, height: 768 } } },
    { name: "wide", use: { viewport: { width: 2000, height: 1140 } } },
    // Last: the zz-actions spec changes the shared demo state and runs here only.
    { name: "desktop", use: { viewport: { width: 1440, height: 900 } } },
  ],
});
