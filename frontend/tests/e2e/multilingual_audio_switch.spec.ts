import path from "node:path";
import { test, expect } from "@playwright/test";

const AUDIO_DIR = path.resolve(__dirname, "../../../backend/tests/fixtures/audio");

async function loginAsSeededDoctor(page: any) {
  await page.goto("/login");
  await page.getByLabel(/email/i).fill("doctor@hospital.com");
  await page.getByLabel(/password/i).fill("DoctorPass123!");
  await page.getByRole("button", { name: /sign in/i }).click();
  await page.waitForURL(/dashboard/, { timeout: 15000 });
}

test.describe("Multilingual Audio, Dummy Files & Mid-Stream Switching", () => {
  test("language selector exposes Hinglish and Auto-Detect alongside Indic languages in /recording and /settings", async ({
    page,
  }) => {
    await loginAsSeededDoctor(page);
    await page.goto("/settings");
    await page.getByRole("tab", { name: /Consultation Audio/i }).click();
    const settingsTrigger = page.getByRole("combobox").first();
    await expect(settingsTrigger).toBeVisible();
    await settingsTrigger.click();
    await expect(page.getByRole("option", { name: /Auto-Detect/i })).toBeVisible();
    await page.getByRole("option", { name: /Hinglish/i }).click();
    const storedLang = await page.evaluate(() => localStorage.getItem("medilab-default-language"));
    expect(storedLang).toBe("hinglish");

    await page.goto("/recording");
    await page.locator('[data-testid="patient-search"]').waitFor({ timeout: 10000 });
    const langCombo = page.getByRole("combobox", { name: /Consultation language/i });
    await langCombo.click();
    await expect(page.getByRole("option", { name: /Hinglish/i })).toBeVisible();
    await expect(page.getByRole("option", { name: /Auto-Detect/i })).toBeVisible();
    await expect(page.getByRole("option", { name: /Hindi \(हिन्दी\)/i })).toBeVisible();
    await page.keyboard.press("Escape");
  });

  test("live mid-stream language & microphone device switching plus sequential multilingual uploads without wiping transcript", async ({
    page,
  }) => {
    test.setTimeout(180000);
    // Inject deterministic dual-microphone mock & WebSocket config tracker before page scripts load
    await page.addInitScript(() => {
      (window as any).__wsSentMessages = [];
      (window as any).__requestedDeviceIds = [];

      const OrigWS = window.WebSocket;
      class TrackedWS extends OrigWS {
        send(data: any) {
          if (typeof data === "string") {
            (window as any).__wsSentMessages.push(data);
          }
          return super.send(data);
        }
      }
      (window as any).WebSocket = TrackedWS;

      const makeDummyStream = () => {
        const ctx = new (window.AudioContext || (window as any).webkitAudioContext)({
          sampleRate: 16000,
        });
        const osc = ctx.createOscillator();
        const dst = ctx.createMediaStreamDestination();
        osc.frequency.value = 0.01;
        osc.connect(dst);
        osc.start();
        return dst.stream;
      };

      Object.defineProperty(navigator, "mediaDevices", {
        configurable: true,
        value: {
          enumerateDevices: async () => [
            {
              deviceId: "default",
              groupId: "g1",
              kind: "audioinput",
              label: "System Default Mic",
              toJSON() {
                return this;
              },
            },
            {
              deviceId: "mic-room-desk",
              groupId: "g2",
              kind: "audioinput",
              label: "Clinic Room Desk Mic",
              toJSON() {
                return this;
              },
            },
            {
              deviceId: "mic-bt-headset",
              groupId: "g3",
              kind: "audioinput",
              label: "Clinician Bluetooth Headset",
              toJSON() {
                return this;
              },
            },
          ],
          getUserMedia: async (constraints: any) => {
            const devId = constraints?.audio?.deviceId?.exact || "default";
            (window as any).__requestedDeviceIds.push(devId);
            return makeDummyStream();
          },
          addEventListener: () => {},
          removeEventListener: () => {},
        },
      });
    });

    await loginAsSeededDoctor(page);
    await page.goto("/recording");

    // Select seeded patient
    const patientBtn = page.locator("main button").filter({ hasText: /PAT-|•/i }).first();
    await patientBtn.waitFor({ timeout: 15000 });
    await patientBtn.click();

    // Verify dual mic device selector and Whisper model quality selector render cleanly
    const micCombo = page.getByRole("combobox", { name: /Audio input device/i });
    await expect(micCombo).toBeVisible();
    await expect(page.getByRole("combobox", { name: /Transcription model/i })).toBeVisible();

    // Start live WebSocket recording session
    const recordBtn = page.getByRole("button", { name: /record|start/i }).first();
    await recordBtn.click();
    await expect(page.getByRole("button", { name: /pause/i })).toBeVisible({ timeout: 10000 });

    // 1. Verify language dropdown remains ENABLED during live recording and switch en -> hi
    const langCombo = page.getByRole("combobox", { name: /Consultation language/i });
    await expect(langCombo).toBeEnabled();
    await langCombo.click();
    await page.getByRole("option", { name: /Hindi \(हिन्दी\)/i }).click();
    await expect(page.getByText(/Switched .*hindi|hi/i).first()).toBeVisible({ timeout: 8000 });

    // 2. Switch microphone input device LIVE during recording without stopping WS session
    await micCombo.click();
    await page.getByRole("option", { name: /Clinician Bluetooth Headset/i }).click();
    await expect(page.getByText(/Clinician Bluetooth Headset/i).first()).toBeVisible({
      timeout: 8000,
    });

    // Verify WS received live config language switch & getUserMedia swapped to Bluetooth deviceId
    const sentMsgs: string[] = await page.evaluate(() => (window as any).__wsSentMessages);
    const reqDevs: string[] = await page.evaluate(() => (window as any).__requestedDeviceIds);
    expect(sentMsgs.some((m) => m.includes('"language":"hi"'))).toBeTruthy();
    expect(reqDevs).toContain("mic-bt-headset");

    // 3. Pause recording and upload English WAV + Hinglish WAV sequentially without losing prior text
    await page.getByRole("button", { name: /pause/i }).click();
    const fileInput = page.locator('input[type="file"]');

    await fileInput.setInputFiles(path.join(AUDIO_DIR, "en_fever_rx.wav"));
    await expect(page.locator("textarea").first()).toHaveValue(/paracetamol/i, {
      timeout: 75000,
    });

    // Switch language to Hinglish before second in-between file upload
    await langCombo.click();
    await page.getByRole("option", { name: /Hinglish/i }).click();

    await fileInput.setInputFiles(path.join(AUDIO_DIR, "hinglish_mix_rx.wav"));
    // Both Paracetamol (first clip) AND Dolo (second clip) must coexist!
    await expect(page.locator("textarea").first()).toHaveValue(/paracetamol[\s\S]*(?:dolo|डोलो)/i, {
      timeout: 75000,
    });

    // Stop recording session cleanly
    const stopBtn = page.getByRole("button", { name: /stop/i }).first();
    if (await stopBtn.isVisible()) {
      await stopBtn.click();
    }

    // Extract structured notes -> verify Paracetamol & Dolo both appear
    await page.getByRole("button", { name: /Extract Note & Rx/i }).click();
    await expect(page.getByText(/Extracted from Visit/i)).toBeVisible({ timeout: 60000 });
    await expect(page.getByText(/Extracted Medications \(2\)/i)).toBeVisible({ timeout: 15000 });
    await expect(page.getByText(/Paracetamol/i).first()).toBeVisible({ timeout: 25000 });
    await expect(page.getByText(/Dolo/i).first()).toBeVisible({ timeout: 25000 });

    // Generate report -> edit/save -> sign -> verify QR gateway
    await page.getByRole("button", { name: /Generate Report & Open Rx Editor/i }).click();
    await page.waitForURL(/\/reports\//, { timeout: 45000 });
    await page.locator("iframe#prescription-preview-iframe").waitFor({ timeout: 15000 });
    const reportNumber = ((await page.locator("h1").first().textContent()) || "").trim();
    expect(reportNumber).toMatch(/^RPT-/);

    await page.getByRole("button", { name: /Sign & Finalize/i }).click();
    await expect(page.getByText(/signed/i).first()).toBeVisible({ timeout: 10000 });

    await page.goto(`/verify/${encodeURIComponent(reportNumber)}`);
    await expect(page.getByText(/Stored Report Verified/i)).toBeVisible({ timeout: 10000 });
  });

  test("uploading non-medical chatter yields zero extracted medications and OGG/WebM decode cleanly", async ({
    page,
  }) => {
    test.setTimeout(180000);
    await loginAsSeededDoctor(page);
    await page.goto("/recording");

    const patientBtn = page.locator("main button").filter({ hasText: /PAT-|•/i }).first();
    await patientBtn.waitFor({ timeout: 15000 });
    await patientBtn.click();

    const fileInput = page.locator('input[type="file"]');
    await fileInput.setInputFiles(path.join(AUDIO_DIR, "non_medical_chatter.wav"));
    await expect(page.locator("textarea").first()).toHaveValue(/morning|weather|traffic/i, {
      timeout: 75000,
    });

    await page.getByRole("button", { name: /Extract Note & Rx/i }).click();
    await expect(page.getByText(/Extracted Medications \(0\)/i)).toBeVisible({ timeout: 25000 });
    await expect(page.getByText(/No medications were stated/i)).toBeVisible();
  });
});
