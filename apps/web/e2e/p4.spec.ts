import { expect, test, type Page } from "@playwright/test";

/** M4: ask -> pin -> filter -> edit -> share, in a real browser against the real API (keyword mode, no LLM). */

async function ask(page: Page, q: string, title: string) {
  await page.getByRole("textbox", { name: "Question" }).fill(q);
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  await expect(page.getByRole("heading", { name: title, level: 4 }).first()).toBeVisible();
}

test("ask → pin → filter → chat edit → share", async ({ page, browser }) => {
  await page.goto("/");
  await expect(page.getByRole("status").filter({ hasText: "keyword mode" })).toBeVisible();
  await page.getByRole("button", { name: "Use this sample: Sales" }).click();
  await expect(page.getByRole("textbox", { name: "Question" })).toBeVisible();

  // ask and pin to a new dashboard
  await ask(page, "total amount by region", "Total amount by region");
  await page.getByRole("button", { name: "Pin", exact: true }).click();
  await page.getByLabel("New dashboard name").fill("Sales board");
  await page.getByRole("button", { name: "New", exact: true }).click();
  await expect(page.getByText("Pinned to “Sales board”")).toBeVisible();

  // a second answer pinned to the existing dashboard
  await ask(page, "total amount by month", "Total amount by order date (month)");
  await page.locator("article").first().getByRole("button", { name: "Pin", exact: true }).click();
  await page.getByRole("menuitem", { name: /Sales board/ }).click();
  await page.getByRole("button", { name: "Open" }).first().click();

  // the dashboard shows both tiles with real data
  await expect(page.getByLabel("Dashboard title")).toHaveValue("Sales board");
  const tiles = page.locator("article[aria-label]").filter({ has: page.locator(".tile-handle") });
  await expect(tiles).toHaveCount(2);
  await expect(tiles.first()).toContainText("Verified");

  // global filter: only West -> the by-region tile has exactly one row
  await page.getByLabel("Add filter").selectOption("region");
  await page.getByRole("button", { name: /region:/i }).click();
  await page.getByRole("checkbox", { name: "West" }).check();
  const byRegion = page.getByRole("article", { name: "Total amount by region" });
  await byRegion.getByRole("button", { name: /as a data table/ }).click();
  await expect(byRegion.locator("tbody tr")).toHaveCount(1);
  await expect(byRegion.locator("tbody")).toContainText("West");
  await page.getByRole("button", { name: "Clear all" }).click();
  await expect(byRegion.locator("tbody tr")).toHaveCount(4);

  // chat edit, then undo it
  await page.getByLabel("Edit this dashboard").fill("make chart 2 a bar");
  await page.getByRole("button", { name: "Edit", exact: true }).click();
  await expect(page.getByRole("status").filter({ hasText: "Chart 2 is now a bar" })).toBeVisible();
  await page.getByRole("button", { name: "Undo", exact: true }).last().click();
  await expect(page.getByRole("status").filter({ hasText: "Undone." })).toBeVisible();

  // an edit the dashboard can't honour is explained, not applied
  await page.getByLabel("Edit this dashboard").fill("make chart 1 a line");
  await page.getByRole("button", { name: "Edit", exact: true }).click();
  await expect(page.getByText(/needs a date/)).toBeVisible();

  // share, then open the link as an anonymous visitor
  await page.getByRole("button", { name: "Share", exact: true }).click();
  await page.getByRole("button", { name: "Create link" }).click();
  const url = await page.getByLabel("Share link").inputValue();
  expect(url).toMatch(/\/s\/[\w-]{40,}$/);

  const anon = await browser.newContext();
  const shared = await anon.newPage();
  await shared.goto(url);
  await expect(shared.getByRole("heading", { name: "Sales board" })).toBeVisible();
  await expect(shared.getByText(/Read-only snapshot/)).toBeVisible();
  await expect(shared.locator("article[aria-label]")).toHaveCount(2);
  await expect(shared.getByRole("button", { name: /^Edit/ })).toHaveCount(0);
  await expect(shared.getByRole("button", { name: "Share", exact: true })).toHaveCount(0);
  await anon.close();

  // revoking kills the link
  await page.getByRole("button", { name: "Revoke" }).click();
  const gone = await browser.newContext();
  const dead = await gone.newPage();
  await dead.goto(url);
  await expect(dead.getByText("This link isn't available")).toBeVisible();
  await gone.close();
});

test("a link that never existed shows a friendly page", async ({ page }) => {
  await page.goto("/s/" + "x".repeat(43));
  await expect(page.getByText("This link isn't available")).toBeVisible();
});
