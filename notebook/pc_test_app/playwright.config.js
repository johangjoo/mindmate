import {defineConfig} from '@playwright/test';
import {fileURLToPath} from 'node:url';
const python = process.env.MINDMATE_TEST_PYTHON || fileURLToPath(new URL(
  process.platform === 'win32' ? '../.venv/Scripts/python.exe' : '../.venv/bin/python', import.meta.url));
export default defineConfig({
  testDir:'./tests/browser',workers:1,fullyParallel:false,
  use:{baseURL:'http://127.0.0.1:18769',channel:'msedge',viewport:{width:1280,height:1000}},
  webServer:{command:`"${python}" -m pc_test_app.tests.browser_server`,
    cwd:fileURLToPath(new URL('..',import.meta.url)),url:'http://127.0.0.1:18769/health',reuseExistingServer:false,timeout:30000},
});
