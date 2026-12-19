import { defineConfig } from "@playwright/test";

const deployed = process.env.LAB_FRONTEND_URL;
export default defineConfig({
  testDir: "./tests/browser",
  testIgnore: deployed ? [] : ["**/provider.spec.js"],
  use: {
    baseURL: deployed || "http://127.0.0.1:5173",
    trace: "retain-on-failure",
  },
  reporter: [["list"], ["html", { open: "never" }]],
  webServer: deployed
    ? undefined
    : {
        command: "npm run dev -- --strictPort",
        url: "http://127.0.0.1:5173",
        reuseExistingServer: false,
        timeout: 20000,
      },
});
