import { test, expect } from "@playwright/test";

function syntheticLongConsultation(): string {
  const lines = Array(360).fill(
    "Patient: I still have cough and headache in the evening. Doctor: I will check your temperature, breathing, and hydration today."
  );
  lines.splice(15, 0, "Patient: I took Aspirin last month. Should I use it again?");
  lines.splice(100, 0, "Doctor: Take Paracetamol 500 mg twice daily after food for five days.");
  lines.splice(240, 0, "Doctor: Take Cetirizine 10 mg at night for five days.");
  lines.push("Doctor: Stop Paracetamol. Take Dolo 650 mg three times a day after food for three days.");
  return lines.join("\n");
}

test("long consultation keeps only active doctor orders through report and QR", async ({ page }) => {
  test.setTimeout(240000);
  await page.goto("/login");
  await page.getByLabel(/email/i).fill("doctor@hospital.com");
  await page.getByLabel(/password/i).fill("DoctorPass123!");
  await page.getByRole("button", { name: /sign in/i }).click();
  await expect(page).toHaveURL(/dashboard/, { timeout: 15000 });

  await page.goto("/recording");
  const patient = page.locator("main button").filter({ hasText: "Select →" }).first();
  await expect(patient).toBeVisible();
  await patient.click();

  const transcript = syntheticLongConsultation();
  expect(transcript.split(/\s+/).length).toBeGreaterThan(7000);
  await page.locator("textarea").first().fill(transcript);
  await page.getByRole("button", { name: /Extract Note & Rx/i }).click();
  await expect(page.getByText(/Extracted from Visit/i)).toBeVisible({ timeout: 120000 });
  await expect(page.getByText(/Extracted Medications \(2\)/i)).toBeVisible();
  await expect(page.getByText("Cetirizine", { exact: true })).toBeVisible();
  await expect(page.getByText("Dolo", { exact: true })).toBeVisible();
  await expect(page.getByText("Paracetamol", { exact: true })).toHaveCount(0);

  await page.getByRole("button", { name: /Generate Report & Open Rx Editor/i }).click();
  await expect(page).toHaveURL(/\/reports\//, { timeout: 60000 });
  const reportNumber = ((await page.locator("h1").first().textContent()) || "").trim();
  expect(reportNumber).toMatch(/^RPT-/);
  await page.getByRole("button", { name: /Sign & Finalize/i }).click();
  await expect(page.getByText(/signed/i).first()).toBeVisible({ timeout: 15000 });

  await page.goto(`/verify/${encodeURIComponent(reportNumber)}`);
  await expect(page.getByText(/Stored Report Verified/i)).toBeVisible({ timeout: 15000 });
});
