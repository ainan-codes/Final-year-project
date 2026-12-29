import { test, expect } from "@playwright/test";

test("consultation names available transcription models and live engines", async ({ page }) => {
  await page.goto("/login");
  await page.getByLabel(/email/i).fill("doctor@hospital.com");
  await page.getByLabel(/password/i).fill("DoctorPass123!");
  await page.getByRole("button", { name: /sign in/i }).click();
  await page.waitForURL(/dashboard/, { timeout: 15000 });
  await page.goto("/recording");
  await page.locator("main button").filter({ hasText: /PAT-/ }).first().click();

  await expect(page.getByText(/Live mic: faster-whisper-tiny preview/)).toBeVisible();
  const selector = page.getByRole("combobox", { name: "Transcription model" });
  await selector.click();
  await expect(page.getByRole("option", { name: /Whisper base · local/ })).toBeVisible();
  await expect(page.getByRole("option", { name: /Whisper tiny · local/ })).toBeVisible();
  await expect(page.getByRole("option", { name: /Groq whisper-large-v3 · cloud/ })).toBeVisible();
  await expect(page.getByRole("option", { name: /Sarvam Saaras v4 · clips up to 30 s/ })).toBeVisible();
});
