import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

/** P6 accessibility gate: axe-core (WCAG 2.0/2.1 A and AA rules) on every main screen, in light and dark, plus the
 *  keyboard paths that axe cannot see. Serious and critical violations fail the run. */

async function scan(page: Page, where: string) {
  const r = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
  const bad = r.violations.filter((v) => v.impact === "serious" || v.impact === "critical");
  expect(bad.map((v) => `${where}: ${v.id} (${v.impact}) ${v.nodes.slice(0, 2).map((n) => n.target.join(" ")).join(" | ")}`)).toEqual([]);
}

for (const theme of ["light", "dark"] as const) {
  test(`main screens have no serious accessibility violations (${theme})`, async ({ page }) => {
    await page.addInitScript((t) => { try { localStorage.setItem("refract-theme", t); } catch { /* ignore */ } }, theme);
    await page.emulateMedia({ colorScheme: theme });
    await page.goto("/");
    await page.evaluate((t) => document.documentElement.classList.toggle("dark", t === "dark"), theme);
    await scan(page, "empty state");

    await page.getByRole("button", { name: "Use this sample: Retail orders" }).click();
    await expect(page.getByRole("textbox", { name: "Question" })).toBeVisible();
    await scan(page, "profile + ask");

    await page.getByRole("textbox", { name: "Question" }).fill("total amount by region");
    await page.getByRole("button", { name: "Ask", exact: true }).click();
    const card = page.locator("article").filter({ hasText: "total amount by region" }).first();
    await expect(card.getByRole("heading", { name: "Total amount by region", level: 4 })).toBeVisible();
    await card.getByRole("button", { name: /View data/ }).click();
    await scan(page, "answer with data table");

    await page.getByRole("textbox", { name: "Question" }).fill("Why did revenue drop?");
    await page.getByRole("button", { name: "Ask", exact: true }).click();
    await expect(page.getByTestId("why").getByRole("heading", { level: 4 })).toBeVisible();
    await scan(page, "why result");

    await page.getByRole("tab", { name: "Clean" }).click();
    await scan(page, "clean");
    await page.getByRole("tab", { name: "Dashboards" }).click();
    await scan(page, "dashboards");
    await page.getByRole("tab", { name: "Feedback" }).click();
    await scan(page, "feedback");
  });
}

test("tabs are keyboard operable and the skip link works", async ({ page }) => {
  await page.goto("/");
  await page.keyboard.press("Tab");
  await expect(page.getByRole("link", { name: "Skip to content" })).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.locator("#main")).toBeFocused();

  await page.getByRole("button", { name: "Use this sample: Sales" }).click();
  const ask = page.getByRole("tab", { name: "Ask" });
  await ask.focus();
  await page.keyboard.press("ArrowRight");
  await expect(page.getByRole("tab", { name: "Clean" })).toHaveAttribute("aria-selected", "true");
  await expect(page.getByRole("tab", { name: "Clean" })).toBeFocused();
  await page.keyboard.press("End");
  await expect(page.getByRole("tab", { name: "Feedback" })).toHaveAttribute("aria-selected", "true");
  await page.keyboard.press("Home");
  await expect(page.getByRole("tab", { name: "Ask" })).toHaveAttribute("aria-selected", "true");
  await expect(page.getByRole("tabpanel")).toBeVisible();
});

test("closing a popover with Escape returns focus to its trigger", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Use this sample: Retail orders" }).click();
  await page.getByRole("textbox", { name: "Question" }).fill("total amount by month");
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  const card = page.locator("article").filter({ hasText: "total amount by month" }).first();
  await expect(card.getByRole("heading", { level: 4 })).toBeVisible();
  const pin = card.getByRole("button", { name: "Pin", exact: true });
  await pin.click();
  await expect(card.getByRole("group").first()).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(pin).toBeFocused();
});

test("personal-data columns are flagged and examples stay off by default", async ({ page }) => {
  await page.goto("/");
  const csv = "customer,email,region,amount\n" + Array.from({ length: 12 }, (_, i) => `c${i},user${i}@example.com,${i % 2 ? "North" : "South"},${i * 10}`).join("\n");
  await page.setInputFiles('input[type="file"]', { name: "people.csv", mimeType: "text/csv", buffer: Buffer.from(csv) });
  const box = page.getByRole("group", { name: "Personal data" });
  await expect(box).toBeVisible();
  const toggle = box.getByRole("checkbox", { name: /Send examples to the AI/ }).first();
  await expect(toggle).not.toBeChecked();
  await toggle.click(); // controlled by the server round-trip, so wait for the new state instead of asserting it at once
  await expect(toggle).toBeChecked();
  await scan(page, "profile with personal data");
});
