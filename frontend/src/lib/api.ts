import axios, { AxiosError } from "axios";
import type {
  User,
  UserUpdate,
  LoginCredentials,
  RegisterData,
  AuthTokens,
  Patient,
  PatientCreate,
  PatientUpdate,
  Visit,
  VisitCreate,
  Report,
  ReportUpdatePayload,
  PaginatedResponse,
  RecordingSession,
  RecordingStopResult,
  EngineStatus,
  ExtractionResponse,
  AnalyticsSummary,
} from "@/types";

export const API_BASE_URL =
  process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000/api/v1";

export const apiClient = axios.create({
  baseURL: API_BASE_URL,
  headers: {
    "Content-Type": "application/json",
  },
  timeout: 60000,
});

function readAuthEnvelope(): {
  accessToken: string | null;
  refreshToken: string | null;
  parsed: any;
  storageKey: string | null;
} {
  if (typeof window === "undefined") {
    return { accessToken: null, refreshToken: null, parsed: null, storageKey: null };
  }
  try {
    const key = localStorage.getItem("medinote-auth")
      ? "medinote-auth"
      : localStorage.getItem("auth-storage")
        ? "auth-storage"
        : null;
    if (!key) return { accessToken: null, refreshToken: null, parsed: null, storageKey: null };
    const parsed = JSON.parse(localStorage.getItem(key) || "{}");
    const accessToken =
      parsed?.state?.tokens?.access_token || parsed?.state?.accessToken || null;
    const refreshToken =
      parsed?.state?.tokens?.refresh_token || parsed?.state?.refreshToken || null;
    return { accessToken, refreshToken, parsed, storageKey: key };
  } catch {
    return { accessToken: null, refreshToken: null, parsed: null, storageKey: null };
  }
}

export function getStoredToken(): string | null {
  return readAuthEnvelope().accessToken;
}

function persistRefreshedTokens(tokens: AuthTokens) {
  if (typeof window === "undefined") return;
  const { parsed, storageKey } = readAuthEnvelope();
  const key = storageKey || "medinote-auth";
  try {
    const nextState = {
      ...(parsed?.state || {}),
      tokens,
      accessToken: tokens.access_token,
      refreshToken: tokens.refresh_token,
      isAuthenticated: true,
    };
    localStorage.setItem(key, JSON.stringify({ ...(parsed || {}), state: nextState }));
  } catch {
    // ignore storage errors
  }
}

function clearStoredAuth() {
  if (typeof window === "undefined") return;
  try {
    localStorage.removeItem("medinote-auth");
    localStorage.removeItem("auth-storage");
  } catch {
    // ignore
  }
}

let activeRefreshPromise: Promise<string | null> | null = null;

async function refreshAccessToken(): Promise<string | null> {
  if (activeRefreshPromise) return activeRefreshPromise;
  activeRefreshPromise = (async () => {
    const { refreshToken } = readAuthEnvelope();
    if (!refreshToken || refreshToken === "offline-demo-refresh-token") {
      return null;
    }
    try {
      const res = await axios.post<AuthTokens>(
        `${API_BASE_URL}/auth/refresh`,
        { refresh_token: refreshToken },
        { headers: { "Content-Type": "application/json" }, timeout: 15000 }
      );
      if (res.data?.access_token) {
        persistRefreshedTokens(res.data);
        return res.data.access_token;
      }
      return null;
    } catch {
      return null;
    } finally {
      activeRefreshPromise = null;
    }
  })();
  return activeRefreshPromise;
}

apiClient.interceptors.request.use((config) => {
  const token = getStoredToken();
  if (token && !config.headers.Authorization) {
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
});

apiClient.interceptors.response.use(
  (response) => response,
  async (error) => {
    const original = error?.config as (typeof error.config & { _retry?: boolean }) | undefined;
    const status = error?.response?.status;
    const url: string = original?.url || "";
    const isAuthRoute =
      url.includes("/auth/login") ||
      url.includes("/auth/register") ||
      url.includes("/auth/refresh");

    if (status === 401 && original && !original._retry && !isAuthRoute) {
      original._retry = true;
      const newToken = await refreshAccessToken();
      if (newToken) {
        original.headers = original.headers || {};
        original.headers.Authorization = `Bearer ${newToken}`;
        return apiClient(original);
      }
      clearStoredAuth();
    }
    return Promise.reject(error);
  }
);

function isNetworkError(err: unknown): boolean {
  if (!axios.isAxiosError(err) || err.response) return false;
  const tok = getStoredToken();
  return !tok || tok === "offline-demo-access-token";
}

export interface ReportGenerateRequest {
  visit_id: string;
  report_type?: "full" | "prescription" | "diet" | "care" | "prescription_only" | "diet_only" | "care_only";
  format?: "pdf" | "html";
  include_hindi?: boolean;
  qr_verification?: boolean;
}

// Offline client-side fallback state used ONLY when backend server is unreachable
let fallbackPatients: Patient[] = [
  {
    id: "pat-101",
    patient_id: "MED-2026-0042",
    first_name: "Rajesh",
    last_name: "Sharma",
    date_of_birth: "1982-05-14",
    gender: "male",
    blood_group: "B+",
    phone_primary: "9876543210",
    email: "rajesh.sharma@example.com",
    address: {
      line1: "42, Shanti Nagar, Ring Road",
      city: "New Delhi",
      state: "Delhi",
      postal_code: "110001",
      country: "India",
    },
    emergency_contact: {
      name: "Pooja Sharma",
      relation: "Spouse",
      phone: "9876543211",
    },
    allergies: ["Penicillin"],
    chronic_conditions: ["Type 2 Diabetes", "Essential Hypertension"],
    current_medications: ["Metformin 500mg", "Telmisartan 40mg"],
    status: "active",
    created_at: new Date(Date.now() - 86400000 * 4).toISOString(),
  },
  {
    id: "pat-102",
    patient_id: "MED-2026-0089",
    first_name: "Sunita",
    last_name: "Devi",
    date_of_birth: "1975-11-20",
    gender: "female",
    blood_group: "O+",
    phone_primary: "9812345678",
    email: "sunita.devi@example.com",
    address: {
      line1: "15, Civil Lines",
      city: "Jaipur",
      state: "Rajasthan",
      postal_code: "302001",
      country: "India",
    },
    allergies: [],
    chronic_conditions: ["Hypothyroidism"],
    current_medications: ["Thyronorm 50mcg"],
    status: "active",
    created_at: new Date(Date.now() - 86400000 * 2).toISOString(),
  },
];

let fallbackVisits: Visit[] = [
  {
    id: "vis-101",
    visit_number: "VIS-2026-0042",
    patient_id: "pat-101",
    doctor_id: "doc-1",
    visit_date: new Date().toISOString(),
    chief_complaint: "Fever and cough for 3 days",
    diagnosis: "Acute Viral Upper Respiratory Infection",
    status: "completed",
    created_at: new Date().toISOString(),
  },
];

let fallbackReports: Report[] = [
  {
    id: "rep-201",
    report_number: "RX-DEL-2026-0881",
    visit_id: "vis-101",
    report_type: "full",
    status: "generated",
    created_at: new Date(Date.now() - 3600000 * 3).toISOString(),
    expires_at: new Date(Date.now() + 86400000 * 30).toISOString(),
    patient_name: "Rajesh Sharma",
    patient_age: 44,
    patient_gender: "male",
    diagnosis: "Acute Viral Upper Respiratory Infection",
    icd_code: "J06.9",
    clinical_notes:
      "Patient reports fever for 3 days (101.4°F), throat soreness, and mild cough.",
    vitals: "BP: 130/84 mmHg • Pulse: 82 bpm • SpO2: 98% • Temp: 100.8°F",
    medications: [],
    dietary_advice: "Warm water hydration, light khichdi, avoid chilled beverages.",
    care_instructions: "Steam inhalation twice daily, warm saline gargles, rest.",
    investigations: "CBC if fever persists beyond 48 hours",
    follow_up: "Review in 5 days or earlier if dyspnea develops.",
    red_flags: "Persistent fever >102°F, shortness of breath, or SpO2 <94%.",
    doctor_name: "Dr. Rajesh Sharma",
    doctor_qualification: "MBBS, MD (General Medicine)",
    clinic_name: "MediLab OPD Clinic",
  },
];

export const authApi = {
  getMe: async (): Promise<User> => {
    try {
      const res = await apiClient.get<User>("/auth/me");
      return res.data;
    } catch (err) {
      if (!isNetworkError(err)) throw err;
      return {
        id: "usr-demo-1",
        email: "doctor@hospital.com",
        name: "Dr. Rajesh Sharma",
        phone: "+91 98765 43210",
        hospital_name: "City OPD Clinic",
        qualification: "MBBS, MD (General Medicine)",
        is_active: true,
        created_at: new Date().toISOString(),
      };
    }
  },

  login: async (
    credentials: LoginCredentials
  ): Promise<{ user: User; tokens: AuthTokens }> => {
    try {
      const formBody = new URLSearchParams();
      formBody.append("username", credentials.username);
      formBody.append("password", credentials.password);

      const tokenRes = await apiClient.post<AuthTokens>("/auth/login", formBody, {
        headers: {
          "Content-Type": "application/x-www-form-urlencoded",
        },
      });
      const tokens = tokenRes.data;

      const meRes = await apiClient.get<User>("/auth/me", {
        headers: {
          Authorization: `Bearer ${tokens.access_token}`,
        },
      });

      return { user: meRes.data, tokens };
    } catch (err) {
      if (!isNetworkError(err)) {
        const axiosErr = err as AxiosError<{ detail?: string }>;
        const detail = axiosErr.response?.data?.detail;
        throw new Error(detail || "Invalid email or password");
      }
      // Offline fallback ONLY when backend is not running
      const user: User = {
        id: "usr-demo-1",
        email: credentials.username || "doctor@hospital.com",
        name: "Dr. Rajesh Sharma",
        phone: "+91 98765 43210",
        hospital_name: "City OPD Clinic",
        qualification: "MBBS, MD (General Medicine)",
        is_active: true,
        created_at: new Date().toISOString(),
      };
      const tokens: AuthTokens = {
        access_token: "offline-demo-access-token",
        refresh_token: "offline-demo-refresh-token",
        token_type: "bearer",
      };
      return { user, tokens };
    }
  },

  register: async (data: RegisterData): Promise<User> => {
    try {
      const res = await apiClient.post<User>("/auth/register", data);
      return res.data;
    } catch (err) {
      if (!isNetworkError(err)) {
        const axiosErr = err as AxiosError<{ detail?: string }>;
        throw new Error(axiosErr.response?.data?.detail || "Registration failed");
      }
      return {
        id: `usr-${Date.now()}`,
        email: data.email,
        name: data.name,
        phone: data.phone,
        hospital_name: data.hospital_name || "City OPD Clinic",
        qualification: data.qualification || "Consultant Physician",
        is_active: true,
        created_at: new Date().toISOString(),
      };
    }
  },

  updateProfile: async (data: UserUpdate): Promise<User> => {
    try {
      const res = await apiClient.patch<User>("/auth/me", data);
      return res.data;
    } catch (err) {
      if (!isNetworkError(err)) throw err;
      return {
        id: "usr-demo-1",
        email: "doctor@hospital.com",
        name: data.name || "Dr. Rajesh Sharma",
        phone: data.phone,
        hospital_name: data.hospital_name,
        hospital_address: data.hospital_address,
        qualification: data.qualification,
        registration_number: data.registration_number,
        department: data.department,
      };
    }
  },

  changePassword: async (
    current_password: string,
    new_password: string
  ): Promise<void> => {
    try {
      await apiClient.post("/auth/change-password", {
        current_password,
        new_password,
      });
    } catch (err) {
      if (!isNetworkError(err)) {
        const axiosErr = err as AxiosError<{ detail?: string }>;
        throw new Error(axiosErr.response?.data?.detail || "Failed to update password");
      }
    }
  },

  logout: async (): Promise<void> => {
    try {
      await apiClient.post("/auth/logout");
    } catch {
      // Stateless logout cleanup proceeds even if offline
    }
  },
};

export const patientsApi = {
  list: async (params?: {
    skip?: number;
    limit?: number;
    search?: string;
    status?: string;
  }): Promise<PaginatedResponse<Patient>> => {
    try {
      if (params?.search) {
        const res = await apiClient.get<PaginatedResponse<Patient>>("/patients/search", {
          params: { q: params.search, skip: params.skip || 0, limit: params.limit || 50 },
        });
        return res.data;
      }
      const res = await apiClient.get<PaginatedResponse<Patient>>("/patients", { params });
      return res.data;
    } catch (err) {
      if (!isNetworkError(err)) throw err;
      let filtered = [...fallbackPatients];
      if (params?.search) {
        const q = params.search.toLowerCase();
        filtered = filtered.filter(
          (p) =>
            p.first_name.toLowerCase().includes(q) ||
            p.last_name.toLowerCase().includes(q) ||
            p.phone_primary.includes(q) ||
            p.patient_id.toLowerCase().includes(q)
        );
      }
      return {
        results: filtered,
        total: filtered.length,
        skip: params?.skip || 0,
        limit: params?.limit || 50,
      };
    }
  },

  get: async (id: string): Promise<Patient> => {
    try {
      const res = await apiClient.get<Patient>(`/patients/${id}`);
      return res.data;
    } catch (err) {
      if (!isNetworkError(err)) throw err;
      return fallbackPatients.find((p) => p.id === id) || fallbackPatients[0];
    }
  },

  getHistory: async (id: string): Promise<Visit[]> => {
    try {
      const res = await apiClient.get<Visit[] | { results: Visit[] }>(
        `/patients/${id}/history`
      );
      return Array.isArray(res.data) ? res.data : res.data.results || [];
    } catch (err) {
      if (!isNetworkError(err)) throw err;
      return fallbackVisits.filter((v) => v.patient_id === id);
    }
  },

  search: async (query: string): Promise<{ results: Patient[]; total: number }> => {
    try {
      const res = await apiClient.get<{ results: Patient[]; total: number }>(
        "/patients/search",
        { params: { q: query } }
      );
      return res.data;
    } catch (err) {
      if (!isNetworkError(err)) throw err;
      const q = query.toLowerCase();
      const results = fallbackPatients.filter(
        (p) =>
          p.first_name.toLowerCase().includes(q) ||
          p.last_name.toLowerCase().includes(q) ||
          p.phone_primary.includes(q) ||
          p.patient_id.toLowerCase().includes(q)
      );
      return { results, total: results.length };
    }
  },

  create: async (data: PatientCreate): Promise<Patient> => {
    try {
      const res = await apiClient.post<Patient>("/patients", data);
      return res.data;
    } catch (err) {
      if (!isNetworkError(err)) throw err;
      const newPatient: Patient = {
        id: `pat-${Date.now()}`,
        patient_id: `MED-2026-${Math.floor(1000 + Math.random() * 9000)}`,
        first_name: data.first_name,
        last_name: data.last_name,
        phone_primary: data.phone_primary,
        phone_secondary: data.phone_secondary,
        date_of_birth: data.date_of_birth,
        gender: data.gender,
        blood_group: data.blood_group,
        email: data.email,
        address: data.address,
        emergency_contact: data.emergency_contact,
        allergies: data.allergies || [],
        chronic_conditions: data.chronic_conditions || [],
        current_medications: data.current_medications || [],
        status: "active",
        created_at: new Date().toISOString(),
      };
      fallbackPatients.unshift(newPatient);
      return newPatient;
    }
  },

  update: async (id: string, data: PatientUpdate): Promise<Patient> => {
    try {
      const res = await apiClient.patch<Patient>(`/patients/${id}`, data);
      return res.data;
    } catch (err) {
      if (!isNetworkError(err)) throw err;
      const idx = fallbackPatients.findIndex((p) => p.id === id);
      if (idx !== -1) {
        fallbackPatients[idx] = { ...fallbackPatients[idx], ...data };
        return fallbackPatients[idx];
      }
      return fallbackPatients[0];
    }
  },

  delete: async (id: string): Promise<void> => {
    try {
      await apiClient.delete(`/patients/${id}`);
    } catch (err) {
      if (!isNetworkError(err)) throw err;
      fallbackPatients = fallbackPatients.filter((p) => p.id !== id);
    }
  },

  checkDuplicate: async (
    phone: string
  ): Promise<{ is_duplicate: boolean; existing_patient_id?: string }> => {
    try {
      const res = await apiClient.get<{
        phone: string;
        is_duplicate: boolean;
        existing_patient_id?: string;
      }>("/patients/check-phone", { params: { phone } });
      return res.data;
    } catch (err) {
      if (!isNetworkError(err)) throw err;
      const match = fallbackPatients.find(
        (p) => p.phone_primary.replace(/\D/g, "") === phone.replace(/\D/g, "")
      );
      return { is_duplicate: !!match, existing_patient_id: match?.id };
    }
  },
};

export const visitsApi = {
  create: async (data: VisitCreate): Promise<Visit> => {
    try {
      const res = await apiClient.post<Visit>("/visits", data);
      return res.data;
    } catch (err) {
      if (!isNetworkError(err)) throw err;
      const visit: Visit = {
        id: `vis-${Date.now()}`,
        visit_number: `VIS-2026-${Math.floor(1000 + Math.random() * 9000)}`,
        patient_id: data.patient_id,
        doctor_id: "usr-demo-1",
        visit_date: new Date().toISOString(),
        chief_complaint: data.chief_complaint,
        diagnosis: data.diagnosis,
        notes: data.notes,
        vitals: data.vitals,
        status: "in_progress",
        created_at: new Date().toISOString(),
      };
      fallbackVisits.unshift(visit);
      return visit;
    }
  },

  list: async (params?: {
    patient_id?: string;
    skip?: number;
    limit?: number;
  }): Promise<PaginatedResponse<Visit>> => {
    try {
      const res = await apiClient.get<PaginatedResponse<Visit>>("/visits", { params });
      return res.data;
    } catch (err) {
      if (!isNetworkError(err)) throw err;
      const filtered = params?.patient_id
        ? fallbackVisits.filter((v) => v.patient_id === params.patient_id)
        : fallbackVisits;
      return {
        results: filtered,
        total: filtered.length,
        skip: params?.skip || 0,
        limit: params?.limit || 20,
      };
    }
  },

  get: async (id: string): Promise<any> => {
    try {
      const res = await apiClient.get(`/visits/${id}`);
      return res.data;
    } catch (err) {
      if (!isNetworkError(err)) throw err;
      return fallbackVisits.find((v) => v.id === id) || fallbackVisits[0];
    }
  },

  update: async (id: string, data: Partial<VisitCreate> & { status?: string }): Promise<Visit> => {
    try {
      const res = await apiClient.patch<Visit>(`/visits/${id}`, data);
      return res.data;
    } catch (err) {
      if (!isNetworkError(err)) throw err;
      const idx = fallbackVisits.findIndex((v) => v.id === id);
      if (idx !== -1) {
        fallbackVisits[idx] = {
          ...fallbackVisits[idx],
          ...data,
          status: (data.status as Visit["status"]) || fallbackVisits[idx].status,
        };
        return fallbackVisits[idx];
      }
      return fallbackVisits[0];
    }
  },
};

export const recordingApi = {
  getEngineStatus: async (): Promise<EngineStatus> => {
    const res = await apiClient.get<EngineStatus>("/recording/engine-status");
    return res.data;
  },

  startSession: async (params: {
    patient_id: string;
    visit_id?: string;
    language?: string;
    sample_rate?: number;
    audio_format?: "pcm16" | "wav" | "webm" | "ogg";
  }): Promise<RecordingSession> => {
    try {
      const res = await apiClient.post<RecordingSession>("/recording/start", {
        sample_rate: 16000,
        audio_format: "pcm16",
        ...params,
      });
      return res.data;
    } catch (err) {
      if (!isNetworkError(err)) throw err;
      const sid = `sess_${Date.now()}`;
      return {
        session_id: sid,
        visit_id: params.visit_id || "vis-101",
        websocket_url: `/api/v1/recording/ws/${sid}`,
        language: params.language || "en",
      };
    }
  },

  stopSession: async (
    sessionId: string,
    saveAudio = true,
    transcriptOverride?: string
  ): Promise<RecordingStopResult> => {
    try {
      const res = await apiClient.post<RecordingStopResult>(
        `/recording/${sessionId}/stop`,
        {
          save_audio: saveAudio,
          ...(transcriptOverride !== undefined ? { transcript_override: transcriptOverride } : {}),
        },
        { timeout: 90000 }
      );
      return res.data;
    } catch (err) {
      if (!isNetworkError(err)) throw err;
      return {
        session_id: sessionId,
        duration_seconds: 0,
        transcript: transcriptOverride || "",
        status: "completed",
      };
    }
  },

  transcribeFile: async (
    file: File,
    language = "en",
    options?: {
      modelSize?: string;
      useSarvam?: boolean;
      onProgress?: (info: {
        stage: string;
        progressPct: number;
        processedSeconds?: number;
        totalSeconds?: number;
        previewText?: string;
      }) => void;
    }
  ): Promise<{
    text: string;
    language?: string;
    detected_languages?: string[];
    segments?: Array<{ text: string; language?: string }>;
    duration_seconds?: number;
    engine?: string;
  }> => {
    // If Sarvam is selected, use the Sarvam endpoint
    if (options?.useSarvam || options?.modelSize === "sarvam") {
      const formData = new FormData();
      formData.append("file", file);
      formData.append("language", language);
      
      options?.onProgress?.({ stage: "Transcribing with Sarvam AI...", progressPct: 10 });
      
      try {
        const res = await apiClient.post("/recording/transcribe-sarvam", formData, {
          headers: { "Content-Type": "multipart/form-data" },
          timeout: 180000,
        });
        
        options?.onProgress?.({ stage: "Sarvam transcription complete", progressPct: 100 });
        
        return {
          text: res.data.transcript || "",
          language: res.data.language || language,
          engine: "sarvam",
          ...res.data,
        };
      } catch (err: any) {
        throw new Error(err?.response?.data?.detail || "Sarvam transcription failed");
      }
    }

    const formData = new FormData();
    formData.append("file", file);
    formData.append("language", language);
    if (options?.modelSize) {
      formData.append("model_size", options.modelSize);
    }

    // Use non-blocking background job queue cleanly so 1-hour+ uploads never hit browser/Axios timeouts
    try {
      options?.onProgress?.({ stage: "Uploading audio...", progressPct: 2 });
      const startRes = await apiClient.post<{
        job_id: string;
        status: string;
        model_size?: string;
      }>("/recording/transcribe-async", formData, {
        headers: { "Content-Type": "multipart/form-data" },
        timeout: 0,
        onUploadProgress: (evt) => {
          if (evt.total && evt.total > 0) {
            const upPct = Math.max(1, Math.min(99, Math.round((evt.loaded / evt.total) * 100)));
            options?.onProgress?.({
              stage: `Uploading audio (${upPct}%)...`,
              progressPct: Math.max(1, Math.round(upPct * 0.05)),
            });
          }
        },
      });

      const jobId = startRes.data?.job_id;
      if (jobId) {
        while (true) {
          await new Promise((r) => setTimeout(r, 1100));
          const jobRes = await apiClient.get<{
            status: "queued" | "decoding" | "transcribing" | "completed" | "failed";
            stage: string;
            progress_pct: number;
            processed_seconds?: number;
            total_seconds?: number;
            preview_text?: string;
            result?: {
              text: string;
              language?: string;
              detected_languages?: string[];
              segments?: Array<{ text: string; language?: string }>;
              duration_seconds?: number;
              engine?: string;
            };
            error?: string;
          }>(`/recording/transcribe-jobs/${jobId}`, { timeout: 30000 });

          const job = jobRes.data;
          options?.onProgress?.({
            stage: job.stage || "Transcribing audio...",
            progressPct: job.progress_pct ?? 10,
            processedSeconds: job.processed_seconds,
            totalSeconds: job.total_seconds,
            previewText: job.preview_text,
          });

          if (job.status === "completed" && job.result) {
            return job.result;
          }
          if (job.status === "failed") {
            throw new Error(job.error || "Background audio transcription failed.");
          }
        }
      }
    } catch (err: any) {
      // Fallback strictly if endpoint returned 404 (older backend), never swallow genuine errors
      if (err?.response?.status !== 404) {
        throw err;
      }
    }

    const res = await apiClient.post("/recording/transcribe", formData, {
      headers: { "Content-Type": "multipart/form-data" },
      timeout: 0,
    });
    return res.data;
  },
};

export const extractionApi = {
  extractVisit: async (
    visitId: string,
    payload?: {
      transcript?: string;
      language?: string;
      vitals?: Record<string, unknown>;
      diagnosis?: string;
      clinical_notes?: string;
    }
  ): Promise<ExtractionResponse> => {
    try {
      const res = await apiClient.post<
        ExtractionResponse | { visit_id?: string; extraction?: ExtractionResponse; saved?: boolean }
      >(`/extraction/visit/${visitId}/extract`, payload || {}, { timeout: 180000 });
      const data = res.data;
      if (data && typeof data === "object" && "extraction" in data && data.extraction) {
        return {
          ...data.extraction,
          visit_id: data.visit_id || data.extraction.visit_id || visitId,
        };
      }
      return data as ExtractionResponse;
    } catch (err) {
      if (!isNetworkError(err)) throw err;
      return {
        visit_id: visitId,
        chief_complaint: payload?.transcript ? "Captured from consultation notes" : undefined,
        medications: [],
        requires_review: true,
      };
    }
  },

  extractFull: async (payload: {
    transcript: string;
    visit_id?: string;
    language?: string;
  }): Promise<ExtractionResponse> => {
    const res = await apiClient.post<ExtractionResponse>("/extraction/full", payload);
    return res.data;
  },
};

export const reportsApi = {
  list: async (params?: {
    visit_id?: string;
    patient_id?: string;
    status?: string;
    search?: string;
    skip?: number;
    limit?: number;
  }): Promise<PaginatedResponse<Report>> => {
    try {
      const res = await apiClient.get<PaginatedResponse<Report>>("/reports", { params });
      return res.data;
    } catch (err) {
      if (!isNetworkError(err)) throw err;
      let filtered = [...fallbackReports];
      if (params?.visit_id) {
        filtered = filtered.filter((r) => r.visit_id === params.visit_id);
      }
      if (params?.search) {
        const q = params.search.toLowerCase();
        filtered = filtered.filter(
          (r) =>
            r.report_number.toLowerCase().includes(q) ||
            (r.diagnosis || "").toLowerCase().includes(q) ||
            (r.patient_name || "").toLowerCase().includes(q)
        );
      }
      return {
        results: filtered,
        total: filtered.length,
        skip: params?.skip || 0,
        limit: params?.limit || 50,
      };
    }
  },

  get: async (id: string): Promise<Report> => {
    try {
      const res = await apiClient.get<Report>(`/reports/${id}`);
      return res.data;
    } catch (err) {
      if (!isNetworkError(err)) throw err;
      return fallbackReports.find((r) => r.id === id) || fallbackReports[0];
    }
  },

  getPreview: async (id: string): Promise<string> => {
    try {
      const res = await apiClient.get<string | { html?: string }>(
        `/reports/${id}/preview`,
        { responseType: "text" as any }
      );
      if (typeof res.data === "string") {
        // Check if backend accidentally sent JSON string
        if (res.data.trim().startsWith("{")) {
          try {
            const parsed = JSON.parse(res.data);
            if (parsed.html) return parsed.html;
          } catch {
            // keep raw string
          }
        }
        return res.data;
      }
      return res.data?.html || "";
    } catch (err) {
      if (!isNetworkError(err)) throw err;
      const r = fallbackReports.find((rep) => rep.id === id) || fallbackReports[0];
      return `<!DOCTYPE html><html><body style="font-family:sans-serif;padding:32px;color:#181a17;"><h2>${r.report_number}</h2><p><strong>Diagnosis:</strong> ${r.diagnosis || "—"}</p><p>${r.clinical_notes || ""}</p></body></html>`;
    }
  },

  generate: async (data: ReportGenerateRequest): Promise<Report> => {
    try {
      const res = await apiClient.post<any>("/reports/generate", {
        visit_id: data.visit_id,
        report_type: data.report_type || "full",
        format: data.format || "pdf",
        include_hindi: data.include_hindi ?? true,
        qr_verification: data.qr_verification ?? true,
      }, { timeout: 180000 });
      // Normalize response whether backend returns ReportResponse or ReportGenerateResponse
      const payload = res.data;
      return {
        ...payload,
        id: payload.id || payload.report_id,
      };
    } catch (err) {
      if (!isNetworkError(err)) throw err;
      const newReport: Report = {
        id: `rep-${Date.now()}`,
        report_number: `RX-DEL-2026-${Math.floor(1000 + Math.random() * 9000)}`,
        visit_id: data.visit_id,
        report_type: data.report_type || "full",
        status: "generated",
        created_at: new Date().toISOString(),
        expires_at: new Date(Date.now() + 86400000 * 30).toISOString(),
        medications: [],
      };
      fallbackReports.unshift(newReport);
      return newReport;
    }
  },

  generateAll: async (visitId: string): Promise<{ visit_id: string; reports: Array<{ type: string; report_id: string; report_number: string }> }> => {
    const res = await apiClient.post(`/reports/visit/${visitId}/generate-all`, {}, { timeout: 180000 });
    return res.data;
  },

  update: async (id: string, data: Partial<Report> | ReportUpdatePayload): Promise<Report> => {
    try {
      const res = await apiClient.patch<Report>(`/reports/${id}`, data);
      return res.data;
    } catch (err) {
      if (!isNetworkError(err)) throw err;
      const idx = fallbackReports.findIndex((r) => r.id === id);
      if (idx !== -1) {
        fallbackReports[idx] = { ...fallbackReports[idx], ...(data as Partial<Report>) };
        return fallbackReports[idx];
      }
      return fallbackReports[0];
    }
  },

  delete: async (id: string): Promise<void> => {
    try {
      await apiClient.delete(`/reports/${id}`);
    } catch (err) {
      if (!isNetworkError(err)) throw err;
      fallbackReports = fallbackReports.filter((r) => r.id !== id);
    }
  },

  downloadPdf: async (id: string, reportNumber?: string): Promise<void> => {
    try {
      const res = await apiClient.get(`/reports/${id}/download`, {
        responseType: "blob",
      });
      const contentType = res.headers["content-type"] || "";
      if (contentType.includes("application/json")) {
        const text = await (res.data as Blob).text();
        const parsed = JSON.parse(text);
        if (parsed.download_url) {
          window.open(parsed.download_url, "_blank", "noopener,noreferrer");
          return;
        }
      }
      const url = URL.createObjectURL(res.data);
      const a = document.createElement("a");
      a.href = url;
      a.download = `${reportNumber || id}.pdf`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch (err) {
      if (!isNetworkError(err)) throw err;
      if (typeof window !== "undefined") {
        window.print();
      }
    }
  },

  exportStandaloneHtml: async (id: string, reportNumber?: string): Promise<void> => {
    if (typeof window === "undefined") return;
    const html = await reportsApi.getPreview(id);
    const blob = new Blob([html], { type: "text/html;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${reportNumber || id}.html`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  },

  verify: async (reportNumber: string): Promise<any> => {
    const res = await apiClient.get(`/reports/verify/${encodeURIComponent(reportNumber)}`);
    return res.data;
  },
};

export const analyticsApi = {
  getSummary: async (range: "7d" | "30d" | "90d" | "all" = "30d"): Promise<AnalyticsSummary> => {
    try {
      const res = await apiClient.get<AnalyticsSummary>("/analytics/summary", {
        params: { range },
      });
      return res.data;
    } catch (err) {
      if (!isNetworkError(err)) throw err;
      const todayKey = new Date().toISOString().slice(0, 10);
      return {
        range,
        total_patients: fallbackPatients.length,
        active_patients: fallbackPatients.length,
        total_visits: fallbackVisits.length,
        period_visits: fallbackVisits.length,
        completed_visits: fallbackVisits.filter((v) => v.status === "completed").length,
        today_visits: fallbackVisits.length,
        total_reports: fallbackReports.length,
        signed_reports: 0,
        total_recordings: 0,
        avg_recording_duration_seconds: 0,
        avg_consultation_minutes: 0,
        visits_by_day: [{ date: todayKey, visits: fallbackVisits.length, reports: fallbackReports.length }],
        language_distribution: [{ language: "en", count: fallbackVisits.length }],
        top_diagnoses: fallbackReports
          .filter((r) => r.diagnosis)
          .map((r) => ({ diagnosis: r.diagnosis as string, count: 1 })),
        top_medications: [],
      };
    }
  },
};
