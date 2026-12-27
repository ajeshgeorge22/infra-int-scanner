import { defineConfig, devices } from "@playwright/test";

// Runs the real API and worker on a throwaway SQLite database, fed by the fixture server. No Docker needed.
const python = process.env.PYTHON ?? (process.platform === "win32" ? ".venv\\Scripts\\python.exe" : "python");
const file = process.env.E2E_DATABASE ?? "e2e.db";
const removeOldDatabase = `${python} -c "import pathlib; pathlib.Path('${file}').unlink(missing_ok=True)"`; // The first test expects an empty dashboard.
const env = {
  DATABASE_URL: `sqlite:///${file}`, APP_SECRET_KEY: "ZTJlLXRlc3Qta2V5LW5vdC1hLXJlYWwtc2VjcmV0ISE=", LLM_PROVIDER: "mock",
  WORKER_POLL_SECONDS: "0.2", PYTHONUNBUFFERED: "1", OPENAI_API_KEY: "", ANTHROPIC_API_KEY: "",
};

export default defineConfig({
  testDir: "tests/e2e",
  timeout: 90_000,
  expect: { timeout: 15_000 }, // Shared CI runners can be slow.
  retries: process.env.CI ? 1 : 0,
  workers: 1,
  reporter: [["list"], ["html", { open: "never" }]],
  use: { baseURL: "http://127.0.0.1:4173", trace: "retain-on-failure" },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: [
    { command: `${python} ../demo/fixtures/server.py --port 9900`, cwd: "../backend", url: "http://127.0.0.1:9900/api/health", reuseExistingServer: false },
    { command: `${removeOldDatabase} && ${python} -m app.migrate && ${python} -m uvicorn app.main:create_app --factory --port 8190`, cwd: "../backend", url: "http://127.0.0.1:8190/ready", env, reuseExistingServer: false },
    { command: `${python} -m app.worker`, cwd: "../backend", env, wait: { stdout: /worker_started/ } },
    { command: "npx vite preview --host 127.0.0.1 --port 4173 --strictPort", url: "http://127.0.0.1:4173", env: { API_URL: "http://127.0.0.1:8190" }, reuseExistingServer: false },
  ],
});
