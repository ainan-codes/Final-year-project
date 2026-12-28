import axios from "axios";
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

export interface ReportGenerateRequest {
  visit_id: string;
  report_type?: "full" | "prescription" | "diet" | "care" | "prescription_only" | "diet_only" | "care_only";
  format?: "pdf" | "html";
  include_hindi?: boolean;
  qr_verification?: boolean;
}

export const authApi = {
  getMe: async (): Promise<User> => {
    const res = await apiClient.get<User>("/auth/me");
    return res.data;
  },

  login: async (
    credentials: LoginCredentials
  ): Promise<{ user: User; tokens: AuthTokens }> => {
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
  },

  register: async (data: RegisterData): Promise<User> => {
    const res = await apiClient.post<User>("/auth/register", data);
    return res.data;
  },

  updateProfile: async (data: UserUpdate): Promise<User> => {
    const res = await apiClient.patch<User>("/auth/me", data);
    return res.data;
  },

  changePassword: async (
    current_password: string,
    new_password: string
  ): Promise<void> => {
    await apiClient.post("/auth/change-password", {
      current_password,
      new_password,
    });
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
    if (params?.search) {
      const res = await apiClient.get<PaginatedResponse<Patient>>("/patients/search", {
        params: { q: params.search, status: params.status, skip: params.skip || 0, limit: params.limit || 50 },
      });
      return res.data;
    }
    const res = await apiClient.get<PaginatedResponse<Patient>>("/patients", { params });
    return res.data;
  },

  get: async (id: string): Promise<Patient> => {
    const res = await apiClient.get<Patient>(`/patients/${id}`);
    return res.data;
  },

  getHistory: async (id: string, skip: number, limit: number): Promise<PaginatedResponse<Visit>> => {
    const res = await apiClient.get<PaginatedResponse<Visit>>(
      `/patients/${id}/history`, { params: { skip, limit } }
    );
    return res.data;
  },

  search: async (query: string): Promise<{ results: Patient[]; total: number }> => {
    const res = await apiClient.get<{ results: Patient[]; total: number }>(
      "/patients/search",
      { params: { q: query } }
    );
    return res.data;
  },

  create: async (data: PatientCreate): Promise<Patient> => {
    const res = await apiClient.post<Patient>("/patients", data);
    return res.data;
  },

  update: async (id: string, data: PatientUpdate): Promise<Patient> => {
    const res = await apiClient.patch<Patient>(`/patients/${id}`, data);
    return res.data;
  },

  delete: async (id: string): Promise<void> => {
    await apiClient.delete(`/patients/${id}`);
  },

  checkDuplicate: async (
    phone: string
  ): Promise<{ is_duplicate: boolean; existing_patient_id?: string }> => {
    const res = await apiClient.get<{
      phone: string;
      is_duplicate: boolean;
      existing_patient_id?: string;
    }>("/patients/check-phone", { params: { phone } });
    return res.data;
  },
};

export const visitsApi = {
  create: async (data: VisitCreate): Promise<Visit> => {
    const res = await apiClient.post<Visit>("/visits", data);
    return res.data;
  },

  list: async (params?: {
    patient_id?: string;
    status?: Visit["status"];
    skip?: number;
    limit?: number;
  }): Promise<PaginatedResponse<Visit>> => {
    const res = await apiClient.get<PaginatedResponse<Visit>>("/visits", { params });
    return res.data;
  },

  get: async (id: string): Promise<any> => {
    const res = await apiClient.get(`/visits/${id}`);
    return res.data;
  },

  update: async (id: string, data: Partial<VisitCreate> & { status?: string }): Promise<Visit> => {
    const res = await apiClient.patch<Visit>(`/visits/${id}`, data);
    return res.data;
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
    const res = await apiClient.post<RecordingSession>("/recording/start", {
      sample_rate: 16000,
      audio_format: "pcm16",
      ...params,
    });
    return res.data;
  },

  stopSession: async (
    sessionId: string,
    saveAudio = true,
    transcriptOverride?: string
  ): Promise<RecordingStopResult> => {
    const res = await apiClient.post<RecordingStopResult>(
      `/recording/${sessionId}/stop`,
      {
        save_audio: saveAudio,
        ...(transcriptOverride !== undefined ? { transcript_override: transcriptOverride } : {}),
      },
      { timeout: 90000 }
    );
    return res.data;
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
    report_type?: string;
    search?: string;
    skip?: number;
    limit?: number;
  }): Promise<PaginatedResponse<Report>> => {
    const res = await apiClient.get<PaginatedResponse<Report>>("/reports", { params });
    return res.data;
  },

  get: async (id: string): Promise<Report> => {
    const res = await apiClient.get<Report>(`/reports/${id}`);
    return res.data;
  },

  getPreview: async (id: string): Promise<string> => {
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
  },

  generate: async (data: ReportGenerateRequest): Promise<Report> => {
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
  },

  generateAll: async (visitId: string): Promise<{ visit_id: string; reports: Array<{ type: string; report_id: string; report_number: string }> }> => {
    const res = await apiClient.post(`/reports/visit/${visitId}/generate-all`, {}, { timeout: 180000 });
    return res.data;
  },

  update: async (id: string, data: Partial<Report> | ReportUpdatePayload): Promise<Report> => {
    const res = await apiClient.patch<Report>(`/reports/${id}`, data);
    return res.data;
  },

  delete: async (id: string): Promise<void> => {
    await apiClient.delete(`/reports/${id}`);
  },

  downloadPdf: async (id: string, reportNumber?: string): Promise<void> => {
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
    const res = await apiClient.get<AnalyticsSummary>("/analytics/summary", {
      params: { range },
    });
    return res.data;
  },
};
