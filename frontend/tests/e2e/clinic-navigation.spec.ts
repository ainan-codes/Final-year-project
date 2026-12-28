import { test, expect } from "@playwright/test";

test.beforeEach(async ({ page }) => {
  await page.goto("/login");
  await page.getByLabel(/email/i).fill("doctor@hospital.com");
  await page.getByLabel(/password/i).fill("DoctorPass123!");
  await page.getByRole("button", { name: /sign in/i }).click();
  await expect(page).toHaveURL(/dashboard/, { timeout: 15000 });
});

test("clinic navigation contains only everyday tasks", async ({ page }) => {
  const nav = page.getByRole("navigation", { name: "Clinic pages" });
  await expect(nav.getByRole("link", { name: "Home" })).toHaveAttribute("aria-current", "page");
  await expect(nav.getByRole("link", { name: "Patients" })).toBeVisible();
  await expect(nav.getByRole("link", { name: "Reports" })).toBeVisible();
  await expect(nav.getByRole("link", { name: "Settings" })).toBeVisible();
  await expect(nav.getByRole("link", { name: /Practice Metrics/i })).toHaveCount(0);

  await nav.getByRole("link", { name: "Patients" }).click();
  await expect(page).toHaveURL(/\/patients$/);
  await expect(nav.getByRole("link", { name: "Patients" })).toHaveAttribute("aria-current", "page");
});

test("old analytics address returns to clinic home", async ({ page }) => {
  await page.goto("/analytics");
  await expect(page).toHaveURL(/\/dashboard$/, { timeout: 15000 });
});

test("mobile menu opens and closes after choosing a page", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await page.getByRole("button", { name: "Toggle navigation menu" }).click();
  const nav = page.getByRole("navigation", { name: "Clinic pages" });
  await expect(nav.getByRole("link", { name: "Reports" })).toBeVisible();
  await nav.getByRole("link", { name: "Reports" }).click();
  await expect(page).toHaveURL(/\/reports$/);
  await expect(page.getByRole("button", { name: "Toggle navigation menu" })).toBeVisible();
});
