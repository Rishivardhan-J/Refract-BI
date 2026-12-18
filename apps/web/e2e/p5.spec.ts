import { expect, test } from "@playwright/test";
import { readFileSync } from "node:fs";

/** M5: "why did revenue drop?" -> drivers with the query behind each claim -> feedback -> triage -> eval export.
 *  Keyword mode (no LLM), against the real API, on the retail sample with a planted West / Enterprise collapse. */

test("why did revenue drop → drivers → feedback → triage → eval export", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Use this sample: Retail orders" }).click();
  await expect(page.getByRole("textbox", { name: "Question" })).toBeVisible();

  // suggestions come from the data, and include a "why" because revenue really moved
  const chip = page.getByRole("button", { name: "Why did total amount drop?" });
  await expect(chip).toBeVisible();
  await expect(page.getByRole("button", { name: "Total amount by month" })).toBeVisible();

  await page.getByRole("textbox", { name: "Question" }).fill("Why did revenue drop?");
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  const why = page.getByTestId("why");
  await expect(why.getByRole("heading", { level: 4 })).toHaveText("Total amount fell 14.6%: Oct 2025 → Nov 2025");
  await expect(why).toContainText("Dec 2025 is incomplete");           // the partial month is not mistaken for a crash
  await expect(why.getByRole("list", { name: "What happened" })).toContainText("region: West");
  await expect(why.getByRole("list", { name: "What happened" })).toContainText("Inside West, segment: Enterprise");
  await expect(why).toContainText("Verified");

  // every claim links to its query
  await why.getByRole("button", { name: /Show the query behind/ }).first().click();
  const claim = why.getByRole("region", { name: "Query behind this claim" });
  await expect(claim).toBeVisible();
  await claim.locator("summary").first().click();
  await expect(claim.locator("code").first()).toContainText("SELECT");

  // the data table is the accessible alternative to the chart
  await why.getByRole("button", { name: "Data", exact: true }).click();
  await expect(why.getByRole("table").first()).toContainText("West");

  // 👎 with a reason
  await why.getByRole("button", { name: "Wrong or unhelpful" }).click();
  await page.getByText("Something is missing", { exact: true }).click();
  await page.getByLabel("What's wrong?").fill("Expected product to be considered too");
  await page.getByRole("button", { name: "Send feedback" }).click();
  await expect(why.getByRole("button", { name: "Wrong or unhelpful" })).toHaveAttribute("aria-pressed", "true");

  // a normal answer on the same sample: 👍 and a 👎 that becomes an eval case
  await page.getByRole("textbox", { name: "Question" }).fill("total amount by region");
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  const card = page.locator("article").filter({ hasText: "total amount by region" }).first();
  await expect(card.getByRole("heading", { name: "Total amount by region", level: 4 })).toBeVisible();
  await expect(card.getByRole("button", { name: "Why?" })).toBeVisible();
  await expect(card.getByRole("group", { name: "Follow-up questions" }).or(card.getByLabel("Follow-up questions"))).toContainText("Total amount by month");
  await card.getByRole("button", { name: "Wrong or unhelpful" }).click();
  await card.getByText("The number is wrong", { exact: true }).click();
  await card.getByRole("button", { name: "Send feedback" }).click();

  // triage
  await page.getByRole("tab", { name: "Feedback" }).click();
  const items = page.getByRole("listitem").filter({ hasText: "total amount by region" });
  await expect(items).toHaveCount(1);
  await items.getByLabel("Correct SQL").fill("SELECT region, SUM(amount) AS total FROM retail GROUP BY region");
  await items.getByRole("button", { name: "Accept as eval case" }).click();
  await expect(items.getByText("accepted", { exact: true })).toBeVisible();

  const other = page.getByRole("listitem").filter({ hasText: "Why did revenue drop?" });
  await expect(other.getByRole("button", { name: "Accept as eval case" })).toHaveCount(0); // why feedback is not an eval case

  const [download] = await Promise.all([page.waitForEvent("download"), page.getByRole("button", { name: "Export accepted for evals" }).click()]);
  const out = JSON.parse(readFileSync(await download.path(), "utf8"));
  expect(out).toHaveLength(1);
  expect(out[0]).toMatchObject({ dataset: "retail", question: "total amount by region", category: "group", split: "dev", source: "feedback" });
  expect(out[0].reference_sql).toContain("GROUP BY region");
});

test("Why? on a dashboard tile explains it with the dashboard's filters", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Use this sample: Retail orders" }).click();
  await page.getByRole("textbox", { name: "Question" }).fill("total amount by month");
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  await expect(page.getByRole("heading", { level: 4 }).first()).toBeVisible();
  await page.getByRole("button", { name: "Pin", exact: true }).click();
  await page.getByLabel("New dashboard name").fill("Retail board");
  await page.getByRole("button", { name: "New", exact: true }).click();
  await page.getByRole("button", { name: "Open" }).first().click();

  await page.getByLabel("Add filter").selectOption("channel");
  await page.getByRole("button", { name: /channel:/i }).click();
  await page.getByRole("checkbox", { name: "Online" }).check();
  await page.keyboard.press("Escape");

  await page.getByRole("button", { name: /^Why did .* change\?$/ }).first().click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByTestId("why")).toBeVisible();
  await expect(dialog).toContainText("channel");                       // the filter is part of the question
  await expect(dialog.getByRole("heading", { level: 4 })).toContainText("Total amount");
  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);
});
