const { chromium } = require('@playwright/test');
const fs = require('fs');
const path = require('path');

const outputDir = process.env.DEMO_OUTPUT_DIR || path.resolve(__dirname, '../../submission-preview');
fs.mkdirSync(outputDir, { recursive: true });

const transcript = [
  'Patient: I have had a cough and headache for three days.',
  'Doctor: I will check your temperature and breathing today.',
  'Patient: I took Aspirin last month. Should I take it again?',
  'Doctor: Do not restart Aspirin. Take Paracetamol 500 mg twice daily after food for five days.',
  'Patient: The cough is worse at night.',
  'Doctor: Take Cetirizine 10 mg at night for five days.',
  'Doctor: Stop Paracetamol. Take Dolo 650 mg three times a day after food for three days.',
  'Patient: I understand. I will return if symptoms worsen.',
].join('\n');

(async () => {
  const browser = await chromium.launch({ headless: true, channel: 'chrome' });
  const context = await browser.newContext({
    viewport: { width: 1440, height: 900 },
    deviceScaleFactor: 1,
    recordVideo: { dir: outputDir, size: { width: 1440, height: 900 } },
  });
  const page = await context.newPage();
  const pause = async (ms = 1800) => page.waitForTimeout(ms);
  try {
    await page.goto('http://127.0.0.1:3000/login');
    await pause();
    await page.getByLabel(/email/i).fill('doctor@hospital.com');
    await page.getByLabel(/password/i).fill('DoctorPass123!');
    await page.getByRole('button', { name: /sign in/i }).click();
    await page.waitForURL(/dashboard/, { timeout: 20000 });
    await pause(3000);
    await page.goto('http://127.0.0.1:3000/recording');
    await pause(3000);
    const patient = page.locator('main button').filter({ hasText: 'Select →' }).first();
    await patient.waitFor({ state: 'visible' });
    await patient.click();
    await pause(1600);
    await page.locator('textarea').first().fill(transcript);
    await pause(3500);
    await page.getByRole('button', { name: /Extract Note & Rx/i }).click();
    await page.getByText(/Extracted from Visit/i).waitFor({ state: 'visible', timeout: 120000 });
    await pause(5500);
    await page.getByRole('button', { name: /Generate Report & Open Rx Editor/i }).click();
    await page.waitForURL(/\/reports\//, { timeout: 60000 });
    await pause(4500);
    const reportNumber = ((await page.locator('h1').first().textContent()) || '').trim();
    if (!/^RPT-/.test(reportNumber)) throw new Error('No report number found');
    await page.getByRole('button', { name: /Sign & Finalize/i }).click();
    await page.getByText(/signed/i).first().waitFor({ state: 'visible', timeout: 20000 });
    await pause(3500);
    await page.goto(`http://127.0.0.1:3000/verify/${encodeURIComponent(reportNumber)}`);
    await page.getByText(/Stored Report Verified/i).waitFor({ state: 'visible', timeout: 20000 });
    await pause(5500);
    console.log(JSON.stringify({ reportNumber, video: await page.video().path() }));
  } finally {
    await context.close();
    await browser.close();
  }
})().catch((error) => { console.error(error); process.exitCode = 1; });
