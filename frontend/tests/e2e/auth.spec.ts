import { test, expect } from "@playwright/test";

test.describe("Authentication", () => {
  test.describe("Login Page", () => {
    test.beforeEach(async ({ page }) => {
      await page.goto("/login");
    });

    test("displays login form", async ({ page }) => {
      await expect(page.getByRole("heading", { name: /sign in/i })).toBeVisible();
      await expect(page.getByLabel(/email/i)).toBeVisible();
      await expect(page.getByLabel(/password/i)).toBeVisible();
      await expect(page.getByRole("button", { name: /sign in/i })).toBeVisible();
    });

    test("shows validation errors for empty form", async ({ page }) => {
      await page.getByRole("button", { name: /sign in/i }).click();

      // Check for validation messages
      await expect(page.getByText(/email is required/i)).toBeVisible();
      await expect(page.getByText(/password is required/i)).toBeVisible();
    });

    test("shows error for invalid email format", async ({ page }) => {
      await page.getByLabel(/email/i).fill("invalid-email");
      await page.getByLabel(/password/i).fill("password123");
      await page.getByRole("button", { name: /sign in/i }).click();

      await expect(page.getByText(/valid email/i)).toBeVisible();
    });

    test("navigates to register page", async ({ page }) => {
      await page.getByRole("link", { name: /register|sign up|create account/i }).click();
      await expect(page).toHaveURL(/register/);
    });

    test("submits form with valid credentials", async ({ page }) => {
      await page.getByLabel(/email/i).fill("doctor@hospital.com");
      await page.getByLabel(/password/i).fill("DoctorPass123!");
      await page.getByRole("button", { name: /sign in/i }).click();

      await page.waitForResponse((response) =>
        response.url().includes("/auth/login")
      ).catch(() => {});
      await expect(page).toHaveURL(/dashboard/, { timeout: 10000 });
    });
  });

  test.describe("Register Page", () => {
    test.beforeEach(async ({ page }) => {
      await page.goto("/register");
    });

    test("displays registration form", async ({ page }) => {
      await expect(page.getByRole("heading", { name: /register|sign up|create/i })).toBeVisible();
      await expect(page.getByLabel(/name/i)).toBeVisible();
      await expect(page.getByLabel(/email/i)).toBeVisible();
      await expect(page.getByLabel(/password/i).first()).toBeVisible();
    });

    test("validates password requirements", async ({ page }) => {
      await page.getByLabel(/name/i).fill("Test Doctor");
      await page.getByLabel(/email/i).fill("test@example.com");
      await page.getByLabel(/password/i).first().fill("weak");

      await page.getByRole("button", { name: /register|sign up|create/i }).click();

      // Should show password validation error
      await expect(page.getByText(/at least 8 characters/i)).toBeVisible();
    });

    test("navigates to login page", async ({ page }) => {
      await page.getByRole("link", { name: /login|sign in/i }).click();
      await expect(page).toHaveURL(/login/);
    });
  });

  test.describe("Protected Routes", () => {
    test("redirects unauthenticated users from dashboard", async ({ page }) => {
      await page.goto("/dashboard");

      // Should redirect to login
      await expect(page).toHaveURL(/login/);
    });

    test("redirects unauthenticated users from patients", async ({ page }) => {
      await page.goto("/patients");

      // Should redirect to login
      await expect(page).toHaveURL(/login/);
    });

    test("redirects unauthenticated users from recording", async ({ page }) => {
      await page.goto("/recording");

      // Should redirect to login
      await expect(page).toHaveURL(/login/);
    });
  });
});
