import { defineConfig, devices } from '@playwright/test';

export default defineConfig({
  testDir: './e2e',
  fullyParallel: false,
  forbidOnly: !!process.env.CI,
  retries: 0,
  // Single worker required: mock services run as shared single processes with
  // process-global fault state. Tests must execute serially to prevent cross-test contamination.
  workers: 1,
  timeout: 45000,
  expect: {
    timeout: 15000,
  },
  reporter: 'list',
  use: {
    baseURL: 'http://127.0.0.1:5173',
    trace: 'on-first-retry',
  },
  projects: [
    {
      name: 'chromium',
      use: { ...devices['Desktop Chrome'] },
    },
  ],
  webServer: {
    command: 'cd .. && bash scripts/run_dev.sh',
    url: 'http://127.0.0.1:5173',
    reuseExistingServer: false,
    timeout: 30000,
    env: {
      ENABLE_MOCK_TEST_ENDPOINTS: 'true',
      DEFAULT_EXECUTION_MODE: 'REPLAY',
      DATABASE_URL:
        process.env.TEST_DATABASE_URL ||
        'postgresql+psycopg://outcomeproof:outcomeproof_dev_pw@localhost:15432/outcomeproof_test',
    },
  },
});
