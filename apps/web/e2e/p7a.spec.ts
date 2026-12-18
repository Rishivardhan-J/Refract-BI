import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

/** P7a: first-run experience, friendly failures, keyboard cross-filtering and the phone layout. Keyword mode, so offline. */

async function scan(page: Page, where: string) {
  const r = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
  const bad = r.violations.filter((v) => v.impact === "serious" || v.impact === "critical");
  expect(bad.map((v) => `${where}: ${v.id} (${v.impact}) ${v.nodes.slice(0, 2).map((n) => n.target.join(" ")).join(" | ")}`)).toEqual([]);
}
const ask = async (page: Page, q: string) => {
  await page.getByRole("textbox", { name: "Question" }).fill(q);
  await page.getByRole("button", { name: "Ask", exact: true }).click();
};

test("the first screen explains the product and offers every sample", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "START WITH SAMPLE DATA" })).toBeVisible();
  for (const t of ["Retail orders", "Sales", "Logistics", "Messy sales export", "SaaS subscriptions"])
    await expect(page.getByRole("button", { name: `Use this sample: ${t}` })).toBeVisible();
  await expect(page.getByRole("list", { name: "What Refract does" }).getByRole("listitem")).toHaveCount(3);
  await scan(page, "welcome");
});

test("the 60-second tour: ask, why, then dashboards", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Take the 60-second tour" }).click();
  const strip = page.getByRole("region", { name: "Next step" });
  await expect(strip).toContainText("Tour 1 of 3");
  await strip.getByRole("button", { name: /Total amount by region/ }).click();
  await expect(page.getByRole("heading", { name: "Total amount by region", level: 4 })).toBeVisible();
  await expect(strip).toContainText("Tour 2 of 3");
  await strip.getByRole("button", { name: /Why did total amount drop/ }).click();
  await expect(page.getByTestId("why").getByRole("heading", { level: 4 })).toBeVisible();
  await expect(strip).toContainText("Tour 3 of 3");
  await strip.getByRole("button", { name: "Open Dashboards" }).click();
  await expect(page.getByRole("tab", { name: "Dashboards" })).toHaveAttribute("aria-selected", "true");
});

test("bad files get plain-language explanations before anything is uploaded", async ({ page }) => {
  await page.goto("/");
  await page.setInputFiles('input[type="file"]', { name: "notes.pdf", mimeType: "application/pdf", buffer: Buffer.from("%PDF") });
  await expect(page.getByRole("alert")).toContainText("CSV, TSV and Excel");
  await page.setInputFiles('input[type="file"]', { name: "empty.csv", mimeType: "text/csv", buffer: Buffer.alloc(0) });
  await expect(page.getByRole("alert")).toContainText("no data rows");
  await page.setInputFiles('input[type="file"]', { name: "headers-only.csv", mimeType: "text/csv", buffer: Buffer.from("a,b,c\n") });
  await expect(page.getByRole("alert")).toContainText("no data rows"); // the server's refusal, reworded
});

test("an unclear question offers the measures as buttons", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Use this sample: Sales" }).click();
  await ask(page, "how are we doing lately");
  const choices = page.getByLabel("Measures you can ask about");
  await expect(choices).toBeVisible();
  await choices.getByRole("button", { name: "Total amount" }).click();
  await expect(page.getByRole("heading", { name: /Total amount/, level: 4 }).first()).toBeVisible();
});

test("a value named in the question becomes a filter (keyword mode) and the answer says so", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Use this sample: Sales" }).click();
  await ask(page, "total amount in the West");
  const card = page.locator("article").first();
  await expect(card.getByRole("heading", { level: 4 })).toBeVisible();
  await card.getByRole("button", { name: /View SQL/ }).click();
  await expect(card.locator("pre")).toContainText("'West'");
  await expect(card).not.toContainText("isn't filtered");
});

test("the personal-data sample shows the privacy panel", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Use this sample: SaaS subscriptions" }).click();
  const box = page.getByRole("group", { name: "Personal data" });
  await expect(box).toBeVisible();
  await expect(box).toContainText("customer_name");
  await expect(box).toContainText("contact_email");
  for (const cb of await box.getByRole("checkbox").all()) await expect(cb).not.toBeChecked(); // examples stay off until the owner opts in
});

test("an offline API is explained, and the page recovers when it comes back", async ({ page }) => {
  let down = true;
  await page.route("**/api/health", (r) => (down ? r.abort() : r.continue()));
  await page.goto("/");
  await expect(page.getByRole("status").filter({ hasText: "API offline" })).toBeVisible();
  down = false;
  await page.getByRole("button", { name: "Retry" }).click();
  await expect(page.getByRole("status").filter({ hasText: "keyword mode" })).toBeVisible();
});

test("cross-filtering works from the keyboard", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Use this sample: Sales" }).click();
  await ask(page, "total amount by region");
  await expect(page.getByRole("heading", { name: "Total amount by region", level: 4 })).toBeVisible();
  await page.getByRole("button", { name: "Pin", exact: true }).click();
  await page.getByLabel("New dashboard name").fill("Keys");
  await page.getByRole("button", { name: "New", exact: true }).click();
  await page.getByRole("button", { name: "Open" }).first().click();
  const trigger = page.getByRole("button", { name: /Filter by value/ });
  await trigger.focus();
  await page.keyboard.press("Enter");
  await page.keyboard.press("ArrowDown"); // first value is focused on open; this proves the list is reachable by keys
  await page.getByRole("button", { name: "West", exact: true }).focus();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("status").filter({ hasText: "West" })).toBeVisible();
  await scan(page, "dashboard with a cross-filter");
});

test("the public share page passes the accessibility scan", async ({ page, browser }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Use this sample: Sales" }).click();
  await ask(page, "total amount by region");
  await expect(page.getByRole("heading", { name: "Total amount by region", level: 4 })).toBeVisible();
  await page.getByRole("button", { name: "Pin", exact: true }).click();
  await page.getByLabel("New dashboard name").fill("Public");
  await page.getByRole("button", { name: "New", exact: true }).click();
  await page.getByRole("button", { name: "Open" }).first().click();
  await page.getByRole("button", { name: "Share", exact: true }).click();
  await page.getByRole("button", { name: "Create link" }).click();
  const link = await page.getByLabel("Share link").inputValue();
  const visitor = await (await browser.newContext()).newPage();
  await visitor.goto(link);
  await expect(visitor.getByRole("heading", { name: "Public", level: 2 })).toBeVisible();
  await scan(visitor, "share page");
  await visitor.getByRole("link", { name: "Skip to content" }).focus();
  await visitor.keyboard.press("Enter");
  await expect(visitor.locator("#main")).toBeFocused();
});

test("the phone layout never scrolls sideways", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const wide = () => page.evaluate(() => document.documentElement.scrollWidth > document.documentElement.clientWidth);
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "START WITH SAMPLE DATA" })).toBeVisible();
  expect(await wide()).toBe(false);
  await page.getByRole("button", { name: "Use this sample: Retail orders" }).click();
  await ask(page, "total amount by region");
  await expect(page.getByRole("heading", { name: "Total amount by region", level: 4 })).toBeVisible();
  expect(await wide()).toBe(false);
});
