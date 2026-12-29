// User types
export interface User {
  id: string;
  email: string;
  name: string;
  phone?: string;
  hospital_name?: string;
  hospital_address?: string;
  qualification?: string;
  registration_number?: string;
  department?: string;
  signature_url?: string;
  is_active?: boolean;
  is_verified?: boolean;
  created_at?: string;
}

export interface UserUpdate {
  name?: string;
  phone?: string;
  hospital_name?: string;
  hospital_address?: string;
  qualification?: string;
  registration_number?: string;
  department?: string;
  signature_url?: string;
}

export interface LoginCredentials {
  username: string;
  password: string;
}

export interface RegisterData {
  email: string;
  password: string;
  name: string;
  phone?: string;
  hospital_name?: string;
  qualification?: string;
}

export interface AuthTokens {
  access_token: string;
  refresh_token: string;
  token_type: string;
}

// Patient types
export interface Patient {
  id: string;
  patient_id: string;
  first_name: string;
  last_name: string;
  date_of_birth?: string;
  gender?: "male" | "female" | "other";
  blood_group?: string;
  phone_primary: string;
  phone_secondary?: string;
  email?: string;
  address?: Address;
  emergency_contact?: EmergencyContact;
  allergies?: string[];
  chronic_conditions?: string[];
  current_medications?: string[];
  status: "active" | "inactive" | "archived";
  created_at: string;
}

export interface Address {
  line1?: string;
  line2?: string;
  city?: string;
  state?: string;
  postal_code?: string;
  country: string;
}

export interface EmergencyContact {
  name: string;
  relation?: string;
  phone: string;
}

export interface PatientCreate {
  first_name: string;
  last_name: string;
  phone_primary: string;
  phone_secondary?: string;
  date_of_birth?: string;
  gender?: "male" | "female" | "other";
  blood_group?: string;
  email?: string;
  address?: Address;
  emergency_contact?: EmergencyContact;
  allergies?: string[];
  chronic_conditions?: string[];
  current_medications?: string[];
}

export interface PatientUpdate {
  first_name?: string;
  last_name?: string;
  date_of_birth?: string;
  gender?: "male" | "female" | "other";
  blood_group?: string;
  phone_secondary?: string;
  email?: string;
  address?: Address;
  emergency_contact?: EmergencyContact;
  allergies?: string[];
  chronic_conditions?: string[];
  current_medications?: string[];
  status?: "active" | "inactive" | "archived";
}

// Visit types
export interface Visit {
  id: string;
  visit_number: string;
  patient_id: string;
  doctor_id: string;
  visit_date: string;
  chief_complaint?: string;
  symptoms?: Symptom[];
  diagnosis?: string;
  notes?: string;
  vitals?: Vitals;
  status: "in_progress" | "completed" | "cancelled";
  created_at: string;
}

export interface VisitCreate {
  patient_id: string;
  chief_complaint?: string;
  diagnosis?: string;
  notes?: string;
  vitals?: Vitals;
}

export interface Symptom {
  description: string;
  duration?: string;
  severity?: "mild" | "moderate" | "severe";
  location?: string;
}

export interface Vitals {
  weight_kg?: number;
  height_cm?: number;
  bmi?: number;
  blood_pressure?: string;
  pulse?: number;
  temperature?: number;
  spo2?: number;
}

// Recording types
export interface EngineStatus {
  sarvam_configured?: boolean;
  stt_engine: string;
  stt_model: string;
  stt_stream_model?: string;
  live_preview_model?: string;
  live_final_model?: string;
  stt_provider_order?: string[];
  local_model?: string;
  local_device?: string;
  cached_models?: string[];
  device: string;
  compute_type?: string;
  cpu_threads?: number;
  model_loaded: boolean;
  groq_configured?: boolean;
  groq_key_count?: number;
  groq_whisper_model?: string | null;
  deepgram_configured?: boolean;
  gemini_configured?: boolean;
  gemini_key_count?: number;
  gemini_model?: string | null;
  provider_order?: string[];
  fallback_chain?: string[];
  offline_ready?: boolean;
  ffmpeg_available?: boolean;
  extractor_engine?: string;
  ollama_available?: boolean;
  ollama_model?: string | null;
  strict_no_suggestions?: boolean;
  offline_mode?: boolean;
}

export interface RecordingSession {
  session_id: string;
  visit_id: string;
  websocket_url: string;
  language: string;
  status?: string;
}

export interface RecordingStopResult {
  session_id: string;
  recording_id?: string;
  visit_id?: string;
  audio_url?: string;
  transcript?: string;
  detected_language?: string;
  detected_languages?: string[];
  duration_seconds: number;
  status: string;
}

// Prescription & Extraction types
export interface ReportMedication {
  id?: string;
  name: string;
  type?: string;
  generic?: string;
  hindi_name?: string;
  dosage?: string;
  frequency?: string;
  times_per_day?: number;
  timing?: string;
  timing_hindi?: string;
  relation_to_food?: string;
  duration?: string;
  duration_days?: number;
  route?: string;
  instructions?: string;
  special_instructions?: string;
  instructions_hindi?: string;
}

export interface ExtractionResponse {
  visit_id?: string;
  chief_complaint?: string;
  diagnosis?: string;
  symptoms?: {
    chief_complaint?: string;
    symptoms?: Symptom[];
    history_of_present_illness?: string;
  };
  vitals?: Vitals;
  prescription?: {
    medications?: Array<{
      name: string;
      type?: string;
      dosage?: string;
      frequency?: string;
      times_per_day?: number;
      timing?: string;
      relation_to_food?: string;
      duration?: string;
      duration_days?: number;
      route?: string;
      special_instructions?: string;
      instructions?: string;
      instructions_hindi?: string;
    }>;
    investigations?: string[];
    follow_up?: {
      duration?: string;
      notes?: string;
    };
  };
  diet_plan?: {
    foods_to_avoid?: string[];
    hydration_advice?: string;
    dietary_restrictions?: string[];
    breakfast?: { items?: string[] };
    lunch?: { items?: string[] };
    dinner?: { items?: string[] };
  };
  care_instructions?: {
    lifestyle_recommendations?: string[];
    warning_signs?: string[];
    when_to_seek_help?: string[];
    additional_notes?: string;
  };
  medications?: ReportMedication[];
  confidence_scores?: Record<string, number>;
  requires_review?: boolean;
  clinical_filter?: {
    raw_clause_count: number;
    kept_clause_count: number;
    filtered_count: number;
    filtered_noise_lines: string[];
    clinical_focus_lines: string[];
  };
}

// Report types
export interface Report {
  id: string;
  report_number: string;
  report_id?: string;
  visit_id: string;
  report_type: "full" | "prescription" | "diet" | "care" | "prescription_only" | "diet_only" | "care_only";
  pdf_url?: string;
  preview_url?: string;
  pdf_download_url?: string;
  qr_code_data?: string;
  checksum?: string;
  status: string;
  created_at: string;
  downloaded_at?: string;
  expires_at?: string;
  patient_id?: string;
  patient_name?: string;
  patient_id_code?: string;
  patient_age?: number;
  patient_gender?: string;
  patient_phone?: string;
  clinic_name?: string;
  hospital_name?: string;
  visit_date?: string;
  chief_complaint?: string;
  diagnosis?: string;
  icd_code?: string;
  clinical_notes?: string;
  vitals?: string | Record<string, unknown> | null;
  medications?: ReportMedication[];
  injections?: Array<{ name: string; dosage?: string; frequency?: string; route?: string; duration?: string }>;
  dietary_advice?: string;
  care_instructions?: string;
  investigations?: string | string[];
  follow_up?: string;
  red_flags?: string | string[];
  doctor_name?: string;
  doctor_qualification?: string;
  doctor_reg?: string;
  encounter_code?: string;
  raw_transcript?: string;
  transcript?: string;
}

export interface ReportUpdatePayload {
  diagnosis?: string;
  icd_code?: string;
  chief_complaint?: string;
  vitals?: string | Record<string, unknown>;
  clinical_notes?: string;
  medications?: ReportMedication[];
  injections?: Array<{ name: string; dosage?: string; frequency?: string; route?: string; duration?: string }>;
  investigations?: string[];
  dietary_advice?: string | Record<string, unknown> | string[];
  care_instructions?: string | string[];
  follow_up?: string;
  red_flags?: string | string[];
  status?: "pending" | "draft" | "completed" | "signed" | "failed";
}

export interface AnalyticsSummary {
  range?: string;
  total_patients: number;
  active_patients?: number;
  total_visits: number;
  period_visits?: number;
  completed_visits?: number;
  today_visits?: number;
  total_reports: number;
  signed_reports?: number;
  total_recordings?: number;
  avg_recording_duration_seconds?: number;
  avg_consultation_minutes?: number;
  visits_by_day?: Array<{ date: string; visits: number; reports: number }>;
  language_distribution?: Array<{ language: string; count: number; percentage?: number }>;
  top_diagnoses?: Array<{ diagnosis: string; count: number; percentage?: number }>;
  top_medications?: Array<{ name: string; count: number }>;
}

// Pagination
export interface PaginatedResponse<T> {
  results: T[];
  total: number;
  skip: number;
  limit: number;
}
