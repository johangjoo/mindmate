import { defineConfig, devices } from '@playwright/test';
export default defineConfig({
  testDir: './tests/browser', fullyParallel: true, timeout: 30000,
  use: { baseURL: 'http://127.0.0.1:3108', trace: 'retain-on-failure' },
  projects: [
    { name: 'android', use: { ...devices['Pixel 7'], browserName: 'chromium', channel: 'chrome' } },
    { name: 'iphone', use: { ...devices['iPhone 13'], browserName: 'webkit' } },
  ],
  webServer: {
    command: 'node --import tsx server.ts',
    url: 'http://127.0.0.1:3108/api/health',
    env: { MINDMATE_MOCK_VOICE_PREVIEWS: '1', PORT: '3108', HOST: '127.0.0.1', MINDMATE_API_URL: 'http://127.0.0.1:9' },
    reuseExistingServer: false, timeout: 30000,
  },
});
