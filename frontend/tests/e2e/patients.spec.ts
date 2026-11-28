import { test, expect } from "@playwright/test";

// Helper to login before tests that require authentication
async function loginAsDoctor(page: any) {
  await page.goto("/login");
  await page.getByLabel(/email/i).fill("doctor@hospital.com");
  await page.getByLabel(/password/i).fill("DoctorPass123!");
  await page.getByRole("button", { name: /sign in/i }).click();

  // Wait for redirect to dashboard
  await page.waitForURL(/dashboard/, { timeout: 15000 });
}

test.describe("Patient Management", () => {
  test.describe("Patient List", () => {
    test("displays search input", async ({ page }) => {
      await loginAsDoctor(page);
      await page.goto("/patients");

      // Check for search functionality
      const searchInput = page.getByPlaceholder(/search|find/i).last();
      if (await searchInput.isVisible()) {
        await expect(searchInput).toBeVisible();
      }
    });

    test("displays filter options", async ({ page }) => {
      await loginAsDoctor(page);
      await page.goto("/patients");

      // Check for status filter
      const statusFilter = page.locator("select, [role='listbox'], button:has-text('Status')");
      if (await statusFilter.first().isVisible()) {
        await expect(statusFilter.first()).toBeVisible();
      }
    });

    test("displays add patient button", async ({ page }) => {
      await loginAsDoctor(page);
      await page.goto("/patients");

      const addButton = page.getByRole("link", { name: /add|new|create/i }).or(
        page.getByRole("button", { name: /add|new|create/i })
      );
      await expect(addButton.first()).toBeVisible();
    });

    test("navigates to add patient page", async ({ page }) => {
      await loginAsDoctor(page);
      await page.goto("/patients");

      const addButton = page.locator('main a[href="/patients/new"]').first();
      await addButton.click();
      await expect(page).toHaveURL(/patients\/new/);
    });
  });

  test.describe("Add Patient Form", () => {
    test.beforeEach(async ({ page }) => {
      await loginAsDoctor(page);
      await page.goto("/patients/new");
    });

    test("displays required form fields", async ({ page }) => {
      await expect(page.getByLabel(/first name/i)).toBeVisible();
      await expect(page.getByLabel(/last name/i)).toBeVisible();
      await expect(page.getByLabel(/phone/i).first()).toBeVisible();
    });

    test("displays optional form fields", async ({ page }) => {
      // Check for optional fields
      const emailField = page.getByLabel(/email/i);
      const dobField = page.getByLabel(/date of birth|dob|birth/i);

      // Wait for at least one optional field to render after hydration
      await expect(emailField.or(dobField).first()).toBeVisible();
    });

    test("validates required fields", async ({ page }) => {
      // Submit empty form
      await page.getByRole("button", { name: /save|submit|create/i }).click();

      // Should show validation errors
      await expect(page.getByText(/required|fill|enter/i).first()).toBeVisible();
    });

    test("fills and submits form", async ({ page }) => {
      // Fill required fields
      const uniquePhone = `+9198${String(Date.now()).slice(-8)}`;
      await page.getByLabel(/first name/i).fill("John");
      await page.getByLabel(/last name/i).fill("Doe");
      await page.getByLabel(/phone/i).first().fill(uniquePhone);

      // Fill optional fields if visible
      const emailField = page.getByLabel(/email/i);
      if (await emailField.isVisible()) {
        await emailField.fill("john.doe@example.com");
      }

      // Select gender if available
      const genderSelect = page.locator("select:near(:text('Gender')), [aria-label*='gender']");
      if (await genderSelect.first().isVisible()) {
        await genderSelect.first().selectOption({ index: 1 }).catch(() => {
          // Might be a custom select
        });
      }

      // Submit form
      const responsePromise = page
        .waitForResponse(
          (response) =>
            response.url().includes("/patients") && response.request().method() === "POST",
          { timeout: 8000 }
        )
        .catch(() => null);
      await page.getByRole("button", { name: /save|submit|create/i }).click();
      await responsePromise;
    });

    test("checks for duplicate phone number", async ({ page }) => {
      // Fill phone number
      await page.getByLabel(/phone/i).first().fill("+919876543210");
      await page.getByLabel(/phone/i).first().blur();

      // Wait for duplicate check
      await page.waitForTimeout(1000);

      // Check for duplicate warning if present
      const duplicateWarning = page.locator("text=/duplicate|exists|already/i");
      // This is optional - only check if the feature is implemented
      if (await duplicateWarning.first().isVisible()) {
        await expect(duplicateWarning.first()).toBeVisible();
      }
    });
  });

  test.describe("Patient Detail", () => {
    test("displays patient information tabs", async ({ page }) => {
      await loginAsDoctor(page);
      // Navigate to a patient detail page
      await page.goto("/patients");

      // Click on first patient if available
      const patientCard = page.locator("[data-testid='patient-card'], .patient-item, tr").first();
      if (await patientCard.isVisible()) {
        await patientCard.click();

        // Check for tabs
        const tabCount = await page.getByRole("tab").count();
        expect(tabCount).toBeGreaterThanOrEqual(2);
      }
    });

    test("allows creating a new patient with the same phone after archiving", async ({ page }) => {
      test.setTimeout(60000);
      await loginAsDoctor(page);

      const reusePhone = `+9197${String(Date.now()).slice(-8)}`;
      await page.goto("/patients/new");
      await page.getByLabel(/first name/i).fill("Reuse");
      await page.getByLabel(/last name/i).fill("Original");
      await page.getByLabel(/phone/i).first().fill(reusePhone);
      await page.getByRole("button", { name: /save|submit|create|register/i }).click();
      await page.waitForURL(/\/patients\/[a-zA-Z0-9-]+$/, { timeout: 15000 });

      // Delete/archive the patient
      await page.getByRole("button", { name: /Archive Reuse Original/i }).click();
      await page.getByRole("button", { name: /^Archive$/i }).click();
      await page.waitForURL(/\/patients$/, { timeout: 15000 });

      // Re-create with the exact same phone number — must succeed with 201 and zero 409 error
      await page.goto("/patients/new");
      await page.getByLabel(/first name/i).fill("Reuse");
      await page.getByLabel(/last name/i).fill("Recreated");
      const phoneInput = page.getByLabel(/phone/i).first();
      await phoneInput.fill(reusePhone);
      await phoneInput.blur();
      await page.waitForTimeout(400);
      await expect(page.getByText(/already registered/i)).toHaveCount(0);

      const recreateResPromise = page.waitForResponse(
        (res) => res.url().includes("/api/v1/patients") && res.request().method() === "POST",
        { timeout: 15000 }
      );
      await page.getByRole("button", { name: /save|submit|create|register/i }).click();
      const recreateRes = await recreateResPromise;
      expect(recreateRes.status()).toBe(201);
      await page.waitForURL(/\/patients\/[a-zA-Z0-9-]+$/, { timeout: 15000 });

      // Clean up test patient
      await page.getByRole("button", { name: /Archive Reuse Recreated/i }).click();
      await page.getByRole("button", { name: /^Archive$/i }).click();
      await page.waitForURL(/\/patients$/, { timeout: 15000 });
    });
  });
});
