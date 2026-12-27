import { fileURLToPath } from "node:url";
import { type APIRequestContext, expect, type Page, test } from "@playwright/test";

const FIXTURE = "http://127.0.0.1:9900";
const blueprint = fileURLToPath(new URL("../../../demo/blueprints/kubernetes-inference-platform.yaml", import.meta.url));

test.describe.configure({ mode: "serial" });

async function scenario(request: APIRequestContext, name: string) {
  expect((await request.post(`${FIXTURE}/__scenario?name=${name}`)).ok()).toBeTruthy();
}

async function runScan(page: Page) {
  await page.goto("/scan");
  await page.getByRole("checkbox", { name: /kubernetes-inference-platform/ }).check();
  await page.getByRole("button", { name: "Start scan" }).click();
  await expect(page).toHaveURL(/\/scans\/.+/);
  await expect(page.getByRole("link", { name: "Open report" })).toBeVisible({ timeout: 45_000 });
}

const shot = async (page: Page, name: string) => {
  if (!process.env.E2E_SCREENSHOTS) return;
  await page.waitForLoadState("networkidle");
  await page.screenshot({ path: `e2e-screenshots/${name}.png`, fullPage: true });
};

test.beforeEach(({ page }) => {
  page.on("pageerror", (error) => { throw error; });
});

test("guides a new user from an empty dashboard to tested connections", async ({ page, request }) => {
  await scenario(request, "baseline");
  await page.goto("/");
  await page.getByRole("link", { name: "Add a connection" }).click();
  await page.getByRole("button", { name: "Add environment" }).click();
  await page.getByLabel("Name").fill("Inference (fixtures)");
  await page.getByRole("dialog").getByRole("button", { name: "Add environment" }).click();

  await page.getByRole("button", { name: "Add connection to Inference (fixtures)" }).click();
  await page.getByLabel("URL").fill(FIXTURE);
  await page.getByRole("button", { name: "Save and test" }).click();
  await expect(page.getByText("Connected", { exact: true })).toHaveCount(1);

  await page.getByRole("button", { name: "Add connection to Inference (fixtures)" }).click();
  await page.getByLabel("Type").selectOption("kubernetes");
  await page.getByLabel("API server URL").fill(FIXTURE);
  await page.getByLabel("Namespaces").fill("demo");
  await page.getByLabel(/Service account token/).fill("e2e-token-value");
  await page.getByRole("button", { name: "Save and test" }).click();
  await expect(page.getByText("Connected", { exact: true })).toHaveCount(2);
  await expect(page.getByText(/token \*{8}/)).toBeVisible();
  expect(await page.content()).not.toContain("e2e-token-value");

  await page.getByRole("button", { name: "Add connection to Inference (fixtures)" }).click();
  await page.getByLabel("Type").selectOption("elasticsearch");
  await page.getByLabel("URL", { exact: true }).fill(FIXTURE);
  await page.getByLabel("Index pattern").fill("app-logs-*");
  await page.getByRole("button", { name: "Save and test" }).click();
  await expect(page.getByText("Connected", { exact: true })).toHaveCount(3);
  await shot(page, "connections");
});

test("disables, enables and explains a failing connection", async ({ page }) => {
  await page.goto("/connections");
  await page.getByRole("button", { name: "Disable Prometheus" }).click();
  await expect(page.getByText("Disabled", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Enable Prometheus" }).click();
  await page.getByRole("button", { name: "Edit Prometheus" }).click();
  await page.getByLabel("URL").fill("http://127.0.0.1:9");
  await page.getByRole("button", { name: "Save and test" }).click();
  await expect(page.getByText("Failing", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Edit Prometheus" }).click();
  await page.getByLabel("URL").fill(FIXTURE);
  await page.getByRole("button", { name: "Save and test" }).click();
  await expect(page.getByText("Failing", { exact: true })).toHaveCount(0);
});

test("runs a scan with a blueprint and shows live progress", async ({ page }) => {
  await page.goto("/scan");
  await page.locator('input[type="file"]').setInputFiles(blueprint);
  await expect(page.getByRole("checkbox", { name: /kubernetes-inference-platform/ })).toBeChecked();
  await shot(page, "start-scan");
  await runScan(page);
  await expect(page.getByText("Fixture data.")).toBeVisible();
  await shot(page, "scan");
});

test("traces a finding to its evidence and changes its status", async ({ page, request }) => {
  await scenario(request, "degraded");
  await runScan(page);
  await page.getByRole("link", { name: "Findings", exact: true }).first().click();
  await expect(page.getByRole("article").first()).toBeVisible();
  await page.goto("/findings?category=performance");
  const card = page.getByRole("article").first();
  await card.getByRole("button").first().click();
  for (const heading of ["What was observed", "Why it matters", "Corrective measures", "Supporting evidence"]) {
    await expect(card.getByRole("heading", { name: heading })).toBeVisible();
  }
  await expect(card.getByText(/^E-\d+$/).first()).toBeVisible();
  await expect(card.getByText("Query").first()).toBeVisible();
  await shot(page, "finding");
  await card.getByRole("button", { name: "Acknowledge" }).click();
  await expect(card.getByText("Acknowledged", { exact: true })).toBeVisible();
  await page.getByLabel("Resource").fill("no-such-resource");
  await expect(page.getByText("No findings match these filters")).toBeVisible();
});

test("checks marked findings in the next scan and reports what is still there", async ({ page }) => {
  await page.goto("/findings?category=performance");
  const card = page.getByRole("article").first();
  const title = (await card.getByRole("button").first().locator("span.font-medium").first().innerText()).trim();
  await card.getByRole("button").first().click();
  await card.getByRole("button", { name: "Mark as corrected" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Note (optional)").fill("Added a replica");
  await dialog.getByRole("button", { name: "Mark as corrected" }).click();
  await expect(card.getByText("Corrected, not checked yet")).toBeVisible();

  await runScan(page); // The fixtures are still degraded, so the correction did not work.
  await page.goto("/findings?status=reopened");
  await expect(page.getByText(/finding was marked, but is still present/)).toBeVisible();
  const back = page.getByRole("article").filter({ hasText: title });
  await expect(back.getByText("Still present")).toBeVisible();
  await back.getByRole("button").first().click();
  await expect(back.getByText("Your note: Added a replica")).toBeVisible();
  await shot(page, "still-present");
  await page.goto("/");
  await expect(page.getByText(/A finding that was marked is still present/)).toBeVisible();
});

test("shows statistics for each node", async ({ page }) => {
  await page.goto("/nodes");
  const table = page.getByRole("region", { name: "Nodes", exact: true });
  await expect(table.getByRole("row")).toHaveCount(3);
  await expect(page.locator(".recharts-line")).not.toHaveCount(0);
  await shot(page, "nodes");
  await table.getByRole("button", { name: "demo-node-2" }).click();
  await expect(page).toHaveURL(/node=demo-node-2/);
  await expect(page.getByRole("region", { name: "Statistics of demo-node-2" }).getByRole("cell", { name: /CPU/ })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Workloads on this node" })).toBeVisible();
  await shot(page, "node");
});

test("shows the overview, map, report and comparison of the scans", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Operational health" })).toBeVisible();
  await expect(page.locator(".recharts-line").first()).toBeVisible();
  await shot(page, "overview");

  await page.goto("/map");
  await expect(page.getByRole("group", { name: /^Workload inference-engine/ })).toBeVisible();
  await shot(page, "map");

  await page.goto("/reports");
  await expect(page.getByRole("heading", { name: "Executive summary" })).toBeVisible();
  await shot(page, "report");
  const download = page.waitForEvent("download");
  await page.getByRole("link", { name: "Markdown" }).click();
  expect((await download).suggestedFilename()).toMatch(/\.md$/);

  await page.goto("/compare");
  // The two newest scans are both degraded. Compare with the oldest, which was healthy.
  const first = page.getByLabel("First scan");
  await expect(first.locator("option")).toHaveCount(4); // Three scans and "Choose a scan".
  await expect(first).not.toHaveValue("");
  const oldest = await first.locator("option").last().getAttribute("value");
  await first.selectOption("");
  await expect(page.getByText("Choose two different scans")).toBeVisible();
  await first.selectOption(oldest);
  await expect(page.getByRole("heading", { name: /^New \([1-9]/ })).toBeVisible();
  await shot(page, "compare");

  await page.goto("/scans");
  await expect(page.getByRole("row")).toHaveCount(4);
  await page.getByRole("button", { name: "Duration" }).click();
  await expect(page.getByRole("columnheader", { name: /Duration/ })).toHaveAttribute("aria-sort", "descending");
  // The first scan runs with cold caches; whatever the order, the longest must come first.
  const seconds = (await page.getByRole("cell", { name: / s$/ }).allInnerTexts()).map((t) => (t.startsWith("Under") ? 0 : Number.parseFloat(t)));
  expect(seconds).toEqual([...seconds].sort((a, b) => b - a));
  await shot(page, "history");

  await page.goto("/settings");
  await expect(page.getByRole("radio", { name: /OpenAI/ })).toBeDisabled();
  await page.getByRole("button", { name: "Test" }).click();
  await shot(page, "settings");
});

test("fits small screens and works from the keyboard", async ({ page }) => {
  await page.setViewportSize({ width: 380, height: 800 });
  for (const path of ["/", "/connections", "/scan", "/scans", "/findings", "/nodes", "/nodes?node=demo-node-1", "/map", "/reports", "/compare", "/settings"]) {
    await page.goto(path);
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    await page.waitForLoadState("networkidle");
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(overflow, `${path} scrolls sideways`).toBeLessThanOrEqual(0);
  }
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await shot(page, "mobile");
  await page.keyboard.press("Tab");
  await expect(page.getByRole("link", { name: "Skip to content" })).toBeFocused();
});

test("supports the dark theme", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Use dark theme" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await expect(page.locator(".recharts-line").first()).toBeVisible();
  await shot(page, "overview-dark");
});
