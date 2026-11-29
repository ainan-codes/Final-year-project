"use client";

import { useState, useEffect, useRef, useCallback } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { usePatient, usePatients } from "@/hooks/usePatients";
import { useDebounce } from "@/hooks/useDebounce";
import { useRecordingStore } from "@/stores/recordingStore";
import {
  visitsApi,
  recordingApi,
  extractionApi,
  reportsApi,
  API_BASE_URL,
  getStoredToken,
} from "@/lib/api";
import { SmoothWaveform } from "@/components/recording/SmoothWaveform";
import { RecordButton } from "@/components/recording/RecordButton";
import { EditableTranscript } from "@/components/recording/TranscriptDisplay";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Card } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  ArrowLeft,
  Search,
  User,
  Mic,
  Languages,
  FileText,
  Loader2,
  AlertCircle,
  AlertTriangle,
  UserPlus,
  ClipboardList,
  CheckCircle2,
  RotateCcw,
  Upload,
  Stethoscope,
  Pill,
  FileCheck,
  Sparkles,
} from "lucide-react";
import { formatDuration, getInitials, formatPhone, calculateAge } from "@/lib/utils";
import type { Patient, ExtractionResponse } from "@/types";

const LANGUAGES = [
  { code: "auto", label: "Auto-Detect Mix (En / Hi / Ml...)" },
  { code: "hinglish", label: "Hindi + English (Hinglish)" },
  { code: "en", label: "English (Standard)" },
  { code: "hi", label: "Hindi (हिन्दी)" },
  { code: "ml", label: "Malayalam (മലയാളം)" },
  { code: "ta", label: "Tamil (தமிழ்)" },
  { code: "te", label: "Telugu (తెలుగు)" },
  { code: "bn", label: "Bengali (বাংলা)" },
  { code: "mr", label: "Marathi (मराठी)" },
  { code: "gu", label: "Gujarati (ગુજરાતી)" },
  { code: "kn", label: "Kannada (ಕನ್ನಡ)" },
  { code: "pa", label: "Punjabi (ਪੰਜਾਬੀ)" },
];

function downsampleTo16kPcm16(
  input: Float32Array,
  inputSampleRate: number
): ArrayBuffer {
  const targetRate = 16000;
  let samples = input;
  if (inputSampleRate > targetRate) {
    const ratio = inputSampleRate / targetRate;
    const outLen = Math.floor(input.length / ratio);
    const resampled = new Float32Array(outLen);
    for (let i = 0; i < outLen; i++) {
      const start = Math.floor(i * ratio);
      const end = Math.min(input.length, Math.floor((i + 1) * ratio));
      let sum = 0;
      for (let j = start; j < end; j++) sum += input[j];
      resampled[i] = sum / Math.max(1, end - start);
    }
    samples = resampled;
  } else if (inputSampleRate > 0 && inputSampleRate < targetRate && input.length > 0) {
    const ratio = inputSampleRate / targetRate;
    const outLen = Math.max(1, Math.round(input.length / ratio));
    const resampled = new Float32Array(outLen);
    for (let i = 0; i < outLen; i++) {
      const srcPos = Math.min(input.length - 1, i * ratio);
      const idx = Math.floor(srcPos);
      const frac = srcPos - idx;
      const s0 = input[idx];
      const s1 = input[Math.min(input.length - 1, idx + 1)];
      resampled[i] = s0 + (s1 - s0) * frac;
    }
    samples = resampled;
  }
  const buffer = new ArrayBuffer(samples.length * 2);
  const view = new DataView(buffer);
  for (let i = 0; i < samples.length; i++) {
    const s = Math.max(-1, Math.min(1, samples[i]));
    view.setInt16(i * 2, s < 0 ? s * 0x8000 : s * 0x7fff, true);
  }
  return buffer;
}

function buildWsUrl(wsPath: string): string {
  const token = getStoredToken();
  let url = wsPath;
  if (!wsPath.startsWith("ws://") && !wsPath.startsWith("wss://")) {
    const envWs = process.env.NEXT_PUBLIC_WS_URL;
    if (envWs) {
      const base = envWs.replace(/\/ws\/?$/, "");
      url = `${base}${wsPath.startsWith("/") ? "" : "/"}${wsPath}`;
    } else {
      const httpBase = API_BASE_URL.replace(/\/api\/v1\/?$/, "");
      const wsBase = httpBase.replace(/^http/i, "ws");
      url = `${wsBase}${wsPath.startsWith("/") ? "" : "/"}${wsPath}`;
    }
  }
  if (token && !url.includes("token=")) {
    url += `${url.includes("?") ? "&" : "?"}token=${encodeURIComponent(token)}`;
  }
  return url;
}

type ReportDocType = "full" | "prescription" | "diet" | "care";
type UploadModelTier = "large-v3-turbo" | "large-v3" | "small" | "medium" | "base" | "tiny" | "sarvam";
type TranscriptionEngine = "whisper" | "sarvam";

export default function RecordingPage() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const preselectedPatientId = searchParams.get("patient");
  const preselectedVisitId = searchParams.get("visit");

  const [selectedPatient, setSelectedPatient] = useState<Patient | null>(null);
  const [visitId, setVisitId] = useState<string | null>(null);
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);
  const [searchQuery, setSearchQuery] = useState("");
  const debouncedSearch = useDebounce(searchQuery, 250);

  const [transcriptText, setTranscriptText] = useState("");
  const [extraction, setExtraction] = useState<ExtractionResponse | null>(null);
  const [editableDiagnosis, setEditableDiagnosis] = useState("");
  const [reportType, setReportType] = useState<ReportDocType>("full");
  const [existingReports, setExistingReports] = useState<
    Array<{ id: string; report_number: string; report_type: string; status: string }>
  >([]);
  const [isTranscribingFile, setIsTranscribingFile] = useState(false);
  const [uploadModelSize, setUploadModelSize] = useState<UploadModelTier>("large-v3");
  const [transcriptionEngine, setTranscriptionEngine] = useState<TranscriptionEngine>("whisper");
  const userSelectedUploadModelRef = useRef<boolean>(false);
  const [uploadProgress, setUploadProgress] = useState<{
    stage: string;
    progressPct: number;
    processedSeconds?: number;
    totalSeconds?: number;
  } | null>(null);
  const [isExtracting, setIsExtracting] = useState(false);
  const [isGeneratingReport, setIsGeneratingReport] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [switchNotice, setSwitchNotice] = useState<string | null>(null);
  const [detectedLanguages, setDetectedLanguages] = useState<string[]>([]);
  const [languageHistory, setLanguageHistory] = useState<string[]>([]);
  const [showFilteredNoise, setShowFilteredNoise] = useState(false);
  const [audioInputs, setAudioInputs] = useState<MediaDeviceInfo[]>([]);
  const [selectedDeviceId, setSelectedDeviceId] = useState<string>("default");

  const wsRef = useRef<WebSocket | null>(null);
  const audioCtxRef = useRef<AudioContext | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const sourceNodeRef = useRef<MediaStreamAudioSourceNode | null>(null);
  const processorRef = useRef<ScriptProcessorNode | null>(null);
  const timerRef = useRef<NodeJS.Timeout | null>(null);
  const pausedRef = useRef(false);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const sessionBaseTranscriptRef = useRef<string>("");
  const committedWsTextRef = useRef<string>("");
  const lastWsFullTextRef = useRef<string>("");
  const lastExtractedTranscriptRef = useRef<string>("");
  const hydratedVisitRef = useRef<string | null>(null);
  const latestTranscriptRef = useRef<string>("");
  const transcriptEditedByUserRef = useRef<boolean>(false);
  const wsCompletionResolverRef = useRef<(() => void) | null>(null);

  useEffect(() => {
    latestTranscriptRef.current = transcriptText;
  }, [transcriptText]);

  const refreshAudioInputs = useCallback(async () => {
    if (typeof navigator === "undefined" || !navigator.mediaDevices?.enumerateDevices) return;
    try {
      const devices = await navigator.mediaDevices.enumerateDevices();
      setAudioInputs(devices.filter((d) => d.kind === "audioinput"));
    } catch {
      // enumerateDevices unavailable in restricted contexts
    }
  }, []);

  useEffect(() => {
    refreshAudioInputs();
    if (typeof navigator !== "undefined" && navigator.mediaDevices?.addEventListener) {
      navigator.mediaDevices.addEventListener("devicechange", refreshAudioInputs);
      return () => {
        navigator.mediaDevices.removeEventListener("devicechange", refreshAudioInputs);
      };
    }
  }, [refreshAudioInputs]);

  const {
    status,
    duration,
    language,
    audioLevel,
    setLanguage,
    setStatus,
    incrementDuration,
    setAudioLevel,
    setWsConnected,
    reset,
  } = useRecordingStore();

  useEffect(() => {
    try {
      const savedLang = localStorage.getItem("medilab-default-language");
      if (savedLang) setLanguage(savedLang);
    } catch {
      // ignore
    }
  }, [setLanguage]);

  const { data: engineStatus } = useQuery({
    queryKey: ["recording", "engine-status"],
    queryFn: () => recordingApi.getEngineStatus(),
    staleTime: 60_000,
    retry: false,
  });

  useEffect(() => {
    if (userSelectedUploadModelRef.current || !engineStatus) return;
    if (engineStatus.device === "cloud") {
      setUploadModelSize("large-v3-turbo");
      return;
    }
    const active = engineStatus.stt_model;
    if (
      active === "large-v3" ||
      active === "medium" ||
      active === "small" ||
      active === "base" ||
      active === "tiny"
    ) {
      setUploadModelSize(active);
    }
  }, [engineStatus]);

  const { data: preselectedPatient } = usePatient(preselectedPatientId || "");
  const { data: patientsData, isLoading: patientsLoading } = usePatients({
    search: debouncedSearch || undefined,
    limit: 20,
  });

  useEffect(() => {
    if (preselectedPatient && !selectedPatient) {
      setSelectedPatient(preselectedPatient);
    }
  }, [preselectedPatient, selectedPatient]);

  // Hydrate existing consultation visit when opened via /recording?patient=...&visit=...
  useEffect(() => {
    if (!preselectedVisitId || hydratedVisitRef.current === preselectedVisitId) return;
    hydratedVisitRef.current = preselectedVisitId;
    let active = true;
    visitsApi
      .get(preselectedVisitId)
      .then((v) => {
        if (!active || !v) return;
        setVisitId(v.id);
        if (v.transcript) {
          setTranscriptText(v.transcript);
          lastExtractedTranscriptRef.current = v.transcript.trim();
        }
        if (v.recording_language) {
          setLanguage(v.recording_language);
        }
        if (v.diagnosis) {
          setEditableDiagnosis(v.diagnosis);
        }
        if (Array.isArray(v.reports)) {
          setExistingReports(v.reports);
        }
        if (v.chief_complaint || v.diagnosis || (v.medications && v.medications.length > 0) || v.vitals) {
          setExtraction({
            visit_id: v.id,
            chief_complaint: v.chief_complaint || undefined,
            diagnosis: v.diagnosis || undefined,
            symptoms: {
              chief_complaint: v.chief_complaint || undefined,
              symptoms: Array.isArray(v.symptoms) ? v.symptoms : undefined,
            },
            vitals: v.vitals || undefined,
            prescription: {
              medications: Array.isArray(v.medications) ? v.medications : [],
              investigations: Array.isArray(v.investigations) ? v.investigations : undefined,
              follow_up: v.follow_up_notes ? { notes: v.follow_up_notes } : undefined,
            },
            medications: Array.isArray(v.medications) ? v.medications : [],
            diet_plan: v.diet_plan || undefined,
            care_instructions: v.care_instructions || undefined,
          });
        }
      })
      .catch(() => {
        // Keep new visit flow if visit lookup unavailable
      });
    return () => {
      active = false;
    };
  }, [preselectedVisitId, setLanguage]);

  const cleanupCapture = useCallback(() => {
    if (timerRef.current) {
      clearInterval(timerRef.current);
      timerRef.current = null;
    }
    if (sourceNodeRef.current) {
      sourceNodeRef.current.disconnect();
      sourceNodeRef.current = null;
    }
    if (processorRef.current) {
      processorRef.current.disconnect();
      processorRef.current = null;
    }
    if (audioCtxRef.current) {
      audioCtxRef.current.close().catch(() => { });
      audioCtxRef.current = null;
    }
    if (streamRef.current) {
      streamRef.current.getTracks().forEach((t) => t.stop());
      streamRef.current = null;
    }
    setAudioLevel(0);
  }, [setAudioLevel]);

  const cleanupAudio = useCallback(() => {
    cleanupCapture();
    if (wsRef.current) {
      wsRef.current.close();
      wsRef.current = null;
    }
    wsCompletionResolverRef.current?.();
    wsCompletionResolverRef.current = null;
    setWsConnected(false);
  }, [cleanupCapture, setWsConnected]);

  useEffect(() => {
    return () => {
      cleanupAudio();
    };
  }, [cleanupAudio]);

  const mergeWsTranscript = useCallback((wsFullText: string): string => {
    const normalized = wsFullText.trim();
    lastWsFullTextRef.current = normalized;
    const committed = committedWsTextRef.current;
    let delta = normalized;
    if (committed) {
      if (normalized === committed) {
        delta = "";
      } else if (normalized.startsWith(committed)) {
        delta = normalized.slice(committed.length).trim();
      }
    }
    const base = sessionBaseTranscriptRef.current;
    if (!delta) return base;
    return base ? `${base}\n${delta}` : delta;
  }, []);

  const ensureVisit = async (patient: Patient): Promise<string> => {
    if (visitId) return visitId;
    const visit = await visitsApi.create({
      patient_id: patient.id,
      chief_complaint: "Outpatient consultation",
    });
    setVisitId(visit.id);
    return visit.id;
  };

  const handleSelectPatient = (patient: Patient) => {
    reset();
    sessionBaseTranscriptRef.current = "";
    committedWsTextRef.current = "";
    lastWsFullTextRef.current = "";
    lastExtractedTranscriptRef.current = "";
    latestTranscriptRef.current = "";
    transcriptEditedByUserRef.current = false;
    hydratedVisitRef.current = null;
    setSelectedPatient(patient);
    setVisitId(null);
    setActiveSessionId(null);
    setExistingReports([]);
    setReportType("full");
    setTranscriptText("");
    setExtraction(null);
    setEditableDiagnosis("");
    setDetectedLanguages([]);
    setLanguageHistory([]);
    setShowFilteredNoise(false);
    setErrorMessage(null);
  };

  const handleStartRecording = async () => {
    if (!selectedPatient) return;
    setErrorMessage(null);
    setSwitchNotice(null);
    pausedRef.current = false;
    transcriptEditedByUserRef.current = false;
    sessionBaseTranscriptRef.current = transcriptText.trim();
    committedWsTextRef.current = "";
    lastWsFullTextRef.current = "";
    setLanguageHistory(language ? [language] : []);

    try {
      setStatus("connecting");
      const baseAudioConstraints: MediaTrackConstraints = {
        channelCount: 1,
        sampleRate: 16000,
        echoCancellation: true,
        noiseSuppression: true,
      };
      let stream: MediaStream;
      try {
        stream = await navigator.mediaDevices.getUserMedia({
          audio:
            selectedDeviceId && selectedDeviceId !== "default"
              ? { ...baseAudioConstraints, deviceId: { exact: selectedDeviceId } }
              : baseAudioConstraints,
        });
      } catch (micErr) {
        if (selectedDeviceId && selectedDeviceId !== "default") {
          setSelectedDeviceId("default");
          stream = await navigator.mediaDevices.getUserMedia({
            audio: baseAudioConstraints,
          });
        } else {
          throw micErr;
        }
      }
      streamRef.current = stream;
      refreshAudioInputs();

      const currentVisitId = await ensureVisit(selectedPatient);
      const session = await recordingApi.startSession({
        patient_id: selectedPatient.id,
        visit_id: currentVisitId,
        language,
      });
      setActiveSessionId(session.session_id);

      let audioCtx: AudioContext;
      try {
        audioCtx = new AudioContext({ sampleRate: 16000 });
      } catch {
        audioCtx = new AudioContext();
      }
      if (audioCtx.state === "suspended") {
        await audioCtx.resume().catch(() => {});
      }
      audioCtxRef.current = audioCtx;
      const source = audioCtx.createMediaStreamSource(stream);
      sourceNodeRef.current = source;
      const processor = audioCtx.createScriptProcessor(4096, 1, 1);
      processorRef.current = processor;

      const wsUrl = buildWsUrl(session.websocket_url);
      const ws = new WebSocket(wsUrl);
      ws.binaryType = "arraybuffer";
      wsRef.current = ws;

      ws.onopen = () => {
        setWsConnected(true);
        ws.send(
          JSON.stringify({
            type: "config",
            format: "pcm16",
            sample_rate: 16000,
            language,
          })
        );
        setStatus("recording");
        timerRef.current = setInterval(() => {
          if (!pausedRef.current) {
            incrementDuration();
          }
        }, 1000);
      };

      ws.onmessage = (event) => {
        try {
          const msg = JSON.parse(event.data);
          if (msg.type === "transcript" || msg.type === "completed") {
            const nextText = (msg.full_text || msg.text || "").trim();
            if (nextText) {
              const merged = mergeWsTranscript(nextText);
              latestTranscriptRef.current = merged;
              setTranscriptText(merged);
            }
            const langsFromMsg: string[] = Array.isArray(msg.detected_languages)
              ? msg.detected_languages
              : msg.language && msg.language !== "auto" && msg.language !== "hinglish"
                ? [msg.language]
                : [];
            if (langsFromMsg.length > 0) {
              setDetectedLanguages((prev) =>
                Array.from(new Set([...prev, ...langsFromMsg]))
              );
            }
            if (msg.type === "completed") {
              wsCompletionResolverRef.current?.();
              wsCompletionResolverRef.current = null;
            }
          } else if (msg.type === "configured") {
            if (msg.switched && msg.switched_from && msg.switched_from !== msg.language) {
              setSwitchNotice(`Switched consultation stream: ${msg.switched_from} → ${msg.language}`);
            }
          } else if (msg.type === "error") {
            setErrorMessage(msg.message || "Audio transcription error");
          }
        } catch {
          // ignore non-JSON messages
        }
      };

      ws.onclose = () => {
        setWsConnected(false);
        wsCompletionResolverRef.current?.();
        wsCompletionResolverRef.current = null;
      };

      ws.onerror = () => {
        setErrorMessage(
          "Live speech WebSocket could not connect. You can upload audio or type notes directly."
        );
        cleanupAudio();
        setStatus("idle");
      };

      processor.onaudioprocess = (e) => {
        const input = e.inputBuffer.getChannelData(0);
        // Compute live RMS level for waveform
        let sumSq = 0;
        for (let i = 0; i < input.length; i++) {
          sumSq += input[i] * input[i];
        }
        const rms = Math.sqrt(sumSq / input.length);
        setAudioLevel(pausedRef.current ? 0 : Math.min(1, rms * 5));

        if (!pausedRef.current && ws.readyState === WebSocket.OPEN) {
          const pcmBuffer = downsampleTo16kPcm16(input, audioCtx.sampleRate);
          ws.send(pcmBuffer);
        }
      };

      source.connect(processor);
      processor.connect(audioCtx.destination);
    } catch (err) {
      cleanupAudio();
      setStatus("error");
      const message =
        err instanceof Error
          ? err.message
          : "Microphone access was denied or unavailable.";
      setErrorMessage(
        `${message}. You can upload an audio recording or enter consultation notes directly below.`
      );
    }
  };

  const handlePauseRecording = () => {
    pausedRef.current = true;
    setStatus("paused");
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ type: "pause" }));
    }
  };

  const handleResumeRecording = () => {
    pausedRef.current = false;
    setStatus("recording");
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ type: "resume" }));
    }
  };

  const handleLanguageChange = (nextLang: string) => {
    setLanguage(nextLang);
    try {
      localStorage.setItem("medilab-default-language", nextLang);
    } catch {
      // ignore storage failure
    }
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(
        JSON.stringify({
          type: "config",
          language: nextLang,
        })
      );
      setLanguageHistory((prev) =>
        prev[prev.length - 1] === nextLang ? prev : [...prev, nextLang]
      );
      setSwitchNotice(`Switched live stream language to ${nextLang}`);
    }
  };

  const handleAudioDeviceChange = async (nextDeviceId: string) => {
    setSelectedDeviceId(nextDeviceId);
    if (
      (status !== "recording" && status !== "paused") ||
      !audioCtxRef.current ||
      !processorRef.current
    ) {
      return;
    }
    try {
      const nextStream = await navigator.mediaDevices.getUserMedia({
        audio: {
          channelCount: 1,
          sampleRate: 16000,
          echoCancellation: true,
          noiseSuppression: true,
          ...(nextDeviceId !== "default" ? { deviceId: { exact: nextDeviceId } } : {}),
        },
      });
      if (sourceNodeRef.current) {
        sourceNodeRef.current.disconnect();
      }
      if (streamRef.current) {
        streamRef.current.getTracks().forEach((t) => t.stop());
      }
      streamRef.current = nextStream;
      const nextSource = audioCtxRef.current.createMediaStreamSource(nextStream);
      sourceNodeRef.current = nextSource;
      nextSource.connect(processorRef.current);
      const label =
        audioInputs.find((d) => d.deviceId === nextDeviceId)?.label || "Selected Microphone";
      setSwitchNotice(`Switched active microphone to ${label}`);
    } catch (err) {
      setErrorMessage(
        err instanceof Error ? `Could not switch microphone: ${err.message}` : "Failed to switch audio input"
      );
    }
  };

  const handleStopRecording = async () => {
    setStatus("processing");
    cleanupCapture();

    if (wsRef.current?.readyState === WebSocket.OPEN) {
      await new Promise<void>((resolve) => {
        const timeout = setTimeout(() => {
          wsCompletionResolverRef.current = null;
          resolve();
        }, 12000);
        wsCompletionResolverRef.current = () => {
          clearTimeout(timeout);
          wsCompletionResolverRef.current = null;
          resolve();
        };
        wsRef.current?.send(JSON.stringify({ type: "stop" }));
      });
    }
    cleanupAudio();

    if (activeSessionId) {
      try {
        const sentOverride = transcriptEditedByUserRef.current
          ? latestTranscriptRef.current.trim() || undefined
          : undefined;
        const res = await recordingApi.stopSession(
          activeSessionId,
          true,
          sentOverride
        );
        if (!sentOverride && res.transcript && res.transcript.trim()) {
          const merged = mergeWsTranscript(res.transcript);
          if (merged) {
            latestTranscriptRef.current = merged;
            setTranscriptText(merged);
          }
        }
        const finalLangs =
          res.detected_languages && res.detected_languages.length > 0
            ? res.detected_languages
            : res.detected_language &&
                res.detected_language !== "auto" &&
                res.detected_language !== "hinglish"
              ? [res.detected_language]
              : [];
        if (finalLangs.length > 0) {
          setDetectedLanguages((prev) =>
            Array.from(new Set([...prev, ...finalLangs]))
          );
        }
      } catch (err: any) {
        setErrorMessage(
          err?.response?.data?.detail || "Stopped recording locally. Review transcript below."
        );
      }
    }
    sessionBaseTranscriptRef.current = "";
    committedWsTextRef.current = "";
    lastWsFullTextRef.current = "";
    setStatus("completed");
  };

  const handleFileUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    if (status === "recording") {
      handlePauseRecording();
    }
    setErrorMessage(null);
    setIsTranscribingFile(true);
    setUploadProgress({ stage: "Uploading audio...", progressPct: 2 });
    try {
      const result = await recordingApi.transcribeFile(file, language, {
        modelSize: uploadModelSize,
        onProgress: (info) => {
          setUploadProgress({
            stage: info.stage,
            progressPct: info.progressPct,
            processedSeconds: info.processedSeconds,
            totalSeconds: info.totalSeconds,
          });
        },
      });
      const combined =
        result.text ||
        (result.segments || []).map((s) => s.text).join(" ").trim();
      if (combined) {
        committedWsTextRef.current = lastWsFullTextRef.current;
        const prev = latestTranscriptRef.current.trim();
        const updated = prev ? `${prev}\n${combined}` : combined;
        if (status === "recording" || status === "paused") {
          sessionBaseTranscriptRef.current = updated;
        }
        latestTranscriptRef.current = updated;
        setTranscriptText(updated);

        const langs =
          result.detected_languages && result.detected_languages.length > 0
            ? result.detected_languages
            : result.language && result.language !== "auto" && result.language !== "hinglish"
              ? [result.language]
              : [];
        if (langs.length > 0) {
          setDetectedLanguages((prevLangs) =>
            Array.from(new Set([...prevLangs, ...langs]))
          );
        }
        const durNote = result.duration_seconds ? ` • ${formatDuration(Math.round(result.duration_seconds))}` : "";
        setSwitchNotice(
          `Transcribed ${file.name}${durNote} (${uploadModelSize.toUpperCase()} • ${langs.join(", ") || result.language || language})`
        );
      } else {
        setErrorMessage("No speech detected in uploaded audio file.");
      }
    } catch (err: any) {
      setErrorMessage(
        err?.response?.data?.detail ||
        err?.message ||
        "Audio file transcription failed. Make sure the backend server is running."
      );
    } finally {
      setIsTranscribingFile(false);
      setUploadProgress(null);
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  };

  const handleExtractNotes = async () => {
    if (!selectedPatient) return;
    const trimmed = transcriptText.trim();
    if (trimmed.length < 10) {
      setErrorMessage("Enter or transcribe at least a short consultation note before extracting.");
      return;
    }
    setErrorMessage(null);
    setIsExtracting(true);
    try {
      const currentVisitId = await ensureVisit(selectedPatient);
      const extracted = await extractionApi.extractVisit(currentVisitId, {
        transcript: trimmed,
        language,
      });
      setExtraction(extracted);
      setEditableDiagnosis(extracted.diagnosis || "");
      lastExtractedTranscriptRef.current = trimmed;
    } catch (err: any) {
      setErrorMessage(
        err?.response?.data?.detail || "Extraction failed. Please verify transcript text."
      );
    } finally {
      setIsExtracting(false);
    }
  };

  const handleGenerateReport = async () => {
    if (!selectedPatient) return;
    setErrorMessage(null);
    setIsGeneratingReport(true);
    try {
      const currentVisitId = await ensureVisit(selectedPatient);
      const trimmed = transcriptText.trim();
      let activeDiagnosis = editableDiagnosis.trim();
      let currentExtraction = extraction;

      if (trimmed.length >= 10 && (!currentExtraction || lastExtractedTranscriptRef.current !== trimmed)) {
        try {
          const extracted = await extractionApi.extractVisit(currentVisitId, {
            transcript: trimmed,
            language,
          });
          currentExtraction = extracted;
          setExtraction(extracted);
          lastExtractedTranscriptRef.current = trimmed;
          if (!activeDiagnosis && extracted.diagnosis) {
            activeDiagnosis = extracted.diagnosis;
            setEditableDiagnosis(extracted.diagnosis);
          }
        } catch {
          // continue generating report with visit data
        }
      }

      if (activeDiagnosis && activeDiagnosis !== (currentExtraction?.diagnosis || "")) {
        await visitsApi.update(currentVisitId, {
          diagnosis: activeDiagnosis,
        });
      }

      const report = await reportsApi.generate({
        visit_id: currentVisitId,
        report_type: reportType,
        format: "pdf",
        include_hindi: true,
        qr_verification: true,
      });
      router.push(`/reports/${report.id}`);
    } catch (err: any) {
      setErrorMessage(
        err?.response?.data?.detail || "Failed to generate report. Please check visit details."
      );
    } finally {
      setIsGeneratingReport(false);
    }
  };

  const handleReset = () => {
    cleanupAudio();
    reset();
    sessionBaseTranscriptRef.current = "";
    committedWsTextRef.current = "";
    lastWsFullTextRef.current = "";
    lastExtractedTranscriptRef.current = "";
    latestTranscriptRef.current = "";
    transcriptEditedByUserRef.current = false;
    hydratedVisitRef.current = null;
    setSwitchNotice(null);
    setSelectedPatient(null);
    setVisitId(null);
    setActiveSessionId(null);
    setExistingReports([]);
    setReportType("full");
    setTranscriptText("");
    setExtraction(null);
    setEditableDiagnosis("");
    setDetectedLanguages([]);
    setLanguageHistory([]);
    setShowFilteredNoise(false);
    setErrorMessage(null);
  };

  const extractedMeds =
    extraction?.medications ||
    extraction?.prescription?.medications ||
    [];

  return (
    <div className="max-w-7xl mx-auto space-y-5 pb-14">
      {/* Top Consultation Bar */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 p-4 rounded-xl bg-card border border-border shadow-paper">
        <div className="flex items-center gap-3">
          {selectedPatient && (
            <Button
              variant="outline"
              size="iconSm"
              onClick={handleReset}
              aria-label="Choose a different patient"
            >
              <ArrowLeft className="h-4 w-4" aria-hidden="true" />
            </Button>
          )}
          <div>
            <p className="text-[11px] font-semibold uppercase tracking-wider text-primary">
              Outpatient Consultation Desk
            </p>
            <h1 className="text-xl font-bold text-foreground">
              {selectedPatient
                ? `${selectedPatient.first_name} ${selectedPatient.last_name}`
                : "Select Patient & Begin Recording"}
            </h1>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          {audioInputs.length > 0 && (
            <Select value={selectedDeviceId} onValueChange={handleAudioDeviceChange}>
              <SelectTrigger
                className="w-48 h-9 text-xs font-medium bg-background"
                aria-label="Audio input device"
              >
                <Mic className="mr-2 h-3.5 w-3.5 text-primary shrink-0" aria-hidden="true" />
                <SelectValue placeholder="Default Mic" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="default" className="text-xs">
                  System Default Mic
                </SelectItem>
                {audioInputs
                  .filter((d) => d.deviceId && d.deviceId !== "default")
                  .map((device, idx) => (
                    <SelectItem key={device.deviceId} value={device.deviceId} className="text-xs">
                      {device.label || `Microphone ${idx + 1}`}
                    </SelectItem>
                  ))}
              </SelectContent>
            </Select>
          )}

          <Select
            value={language}
            onValueChange={handleLanguageChange}
          >
            <SelectTrigger
              className="w-52 h-9 text-xs font-medium bg-background"
              aria-label="Consultation language"
            >
              <Languages className="mr-2 h-3.5 w-3.5 text-primary shrink-0" aria-hidden="true" />
              <SelectValue placeholder="Language" />
            </SelectTrigger>
            <SelectContent>
              {LANGUAGES.map((l) => (
                <SelectItem key={l.code} value={l.code} className="text-xs">
                  {l.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>

          <Badge variant="outline" className="text-[11px] font-mono py-1 px-2.5">
            {engineStatus
              ? `Whisper ${engineStatus.stt_model} • ${engineStatus.device.toUpperCase()}`
              : "Offline Demo Mode"}
          </Badge>

          {detectedLanguages.length > 0 && (
            <Badge variant="secondary" className="text-[11px] font-mono py-1 px-2.5">
              Detected: {detectedLanguages.map((l) => l.toUpperCase()).join(" + ")}
            </Badge>
          )}
        </div>
      </div>

      {switchNotice && (
        <div className="p-2.5 px-3.5 rounded-lg border border-primary/25 bg-accent/60 text-foreground text-xs font-medium flex items-center justify-between gap-2">
          <span>{switchNotice}</span>
          <button
            type="button"
            onClick={() => setSwitchNotice(null)}
            className="text-muted-foreground hover:text-foreground text-[11px]"
          >
            Dismiss
          </button>
        </div>
      )}

      {errorMessage && (
        <div
          role="alert"
          className="p-3.5 rounded-lg border border-destructive/30 bg-destructive/10 text-destructive text-xs font-medium flex items-center gap-2.5"
        >
          <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{errorMessage}</span>
        </div>
      )}

      {!selectedPatient ? (
        /* ============================================================== */
        /* STEP 1: PATIENT SELECTION WITH DISABLED RECORD CONSOLE PREVIEW */
        /* ============================================================== */
        <div className="grid gap-6 lg:grid-cols-12">
          <Card className="lg:col-span-7 p-6 space-y-5">
            <div className="flex items-center justify-between gap-3">
              <div>
                <h2 className="text-base font-bold text-foreground">
                  1. Select Patient Chart
                </h2>
                <p className="text-xs text-muted-foreground mt-0.5">
                  Search by name, mobile number, or patient ID before starting audio capture
                </p>
              </div>
              <Button variant="outline" size="sm" asChild>
                <Link href="/patients/new?return=/recording">
                  <UserPlus className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
                  Walk-In Patient
                </Link>
              </Button>
            </div>

            <div className="relative">
              <Search
                className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-muted-foreground"
                aria-hidden="true"
              />
              <Input
                placeholder="Search patient name, phone, or EHR ID..."
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                className="pl-9 h-10 bg-background"
                data-testid="patient-search"
                autoFocus
              />
            </div>

            {patientsLoading ? (
              <div className="py-10 flex justify-center">
                <Loader2 className="h-6 w-6 text-primary animate-spin" />
              </div>
            ) : !patientsData?.results?.length ? (
              <div className="p-8 text-center rounded-lg border border-dashed border-border space-y-3">
                <User className="h-8 w-8 text-muted-foreground mx-auto opacity-50" aria-hidden="true" />
                <p className="text-sm font-medium text-foreground">
                  {debouncedSearch
                    ? `No patient matched "${debouncedSearch}"`
                    : "No registered patients yet"}
                </p>
                <Button size="sm" asChild>
                  <Link href="/patients/new?return=/recording">
                    <UserPlus className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
                    Register Patient
                  </Link>
                </Button>
              </div>
            ) : (
              <div className="space-y-2 max-h-96 overflow-y-auto pr-1">
                {patientsData.results.map((patient) => {
                  const age = patient.date_of_birth
                    ? calculateAge(patient.date_of_birth)
                    : null;
                  return (
                    <button
                      key={patient.id}
                      type="button"
                      onClick={() => handleSelectPatient(patient)}
                      className="w-full flex items-center justify-between p-3.5 rounded-lg border border-border bg-background hover:border-primary/50 hover:bg-accent/40 transition-colors text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                    >
                      <div className="flex items-center gap-3 min-w-0">
                        <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-accent text-primary text-xs font-semibold">
                          {getInitials(`${patient.first_name} ${patient.last_name}`)}
                        </div>
                        <div className="min-w-0">
                          <p className="font-semibold text-sm text-foreground truncate">
                            {patient.first_name} {patient.last_name}
                          </p>
                          <p className="text-xs text-muted-foreground font-mono tabular-nums">
                            {patient.patient_id}
                            {age !== null ? ` • ${age}y` : ""} •{" "}
                            {formatPhone(patient.phone_primary)}
                          </p>
                        </div>
                      </div>
                      <span className="text-xs font-semibold text-primary shrink-0">
                        Select &rarr;
                      </span>
                    </button>
                  );
                })}
              </div>
            )}
          </Card>

          <Card className="lg:col-span-5 p-6 flex flex-col justify-between space-y-5 bg-card">
            <div className="space-y-4">
              <div>
                <h2 className="text-base font-bold text-foreground">
                  2. Pre-Consultation Console
                </h2>
                <p className="text-xs text-muted-foreground mt-0.5">
                  Select a patient on the left to activate live microphone capture, audio file upload, and extraction.
                </p>
              </div>

              <SmoothWaveform isRecording={false} audioLevel={0} />

              <div className="flex justify-center pt-1">
                <RecordButton
                  status="idle"
                  disabled={true}
                  onStart={() => { }}
                  onStop={() => { }}
                  onPause={() => { }}
                  onResume={() => { }}
                />
              </div>

              <div className="grid grid-cols-2 gap-2.5 text-xs pt-2">
                <div className="p-3 rounded-lg border border-border bg-background">
                  <span className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground block">
                    Speech Engine
                  </span>
                  <span className="font-mono font-semibold text-foreground mt-0.5 block truncate">
                    {engineStatus
                      ? `Whisper ${engineStatus.stt_model} • ${engineStatus.device.toUpperCase()}`
                      : "Local Check"}
                  </span>
                </div>
                <div className="p-3 rounded-lg border border-border bg-background">
                  <span className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground block">
                    Default Language
                  </span>
                  <span className="font-semibold text-foreground mt-0.5 block truncate">
                    {LANGUAGES.find((l) => l.code === language)?.label || language}
                  </span>
                </div>
                <div className="p-3 rounded-lg border border-border bg-background col-span-2">
                  <span className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground block">
                    Supported Audio Inputs &amp; Switching
                  </span>
                  <span className="text-muted-foreground mt-0.5 block">
                    Live mic switching across inputs, WAV / MP3 / OGG / WebM / M4A uploads, and mid-consultation language toggles.
                  </span>
                </div>
              </div>
            </div>

            <div className="p-3 rounded-lg border border-border bg-muted/40 text-xs text-muted-foreground">
              Every extracted symptom, vital, and tablet remains editable before generating the verified letterhead PDF.
            </div>
          </Card>
        </div>
      ) : (
        /* ============================================================== */
        /* STEP 2: SPLIT-VIEW CONSULTATION WORKSPACE (FREED / ELATION)    */
        /* ============================================================== */
        <div className="space-y-5">
          {/* Patient Context & Allergy Safety Banner */}
          <Card className="p-4 flex flex-col md:flex-row md:items-center justify-between gap-4">
            <div className="flex items-center gap-3.5">
              <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-lg bg-primary text-primary-foreground font-semibold">
                {getInitials(`${selectedPatient.first_name} ${selectedPatient.last_name}`)}
              </div>
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-bold text-base text-foreground">
                    {selectedPatient.first_name} {selectedPatient.last_name}
                  </span>
                  <Badge variant="outline" className="font-mono text-[11px] tabular-nums">
                    {selectedPatient.patient_id}
                  </Badge>
                  {selectedPatient.blood_group && (
                    <Badge variant="outline" className="font-mono text-[11px]">
                      {selectedPatient.blood_group}
                    </Badge>
                  )}
                </div>
                <p className="text-xs text-muted-foreground tabular-nums mt-0.5">
                  {selectedPatient.date_of_birth &&
                    `${calculateAge(selectedPatient.date_of_birth)} yrs • `}
                  {selectedPatient.gender ? `${selectedPatient.gender} • ` : ""}
                  <span className="font-mono">{formatPhone(selectedPatient.phone_primary)}</span>
                </p>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              {selectedPatient.allergies?.map((a, i) => (
                <Badge key={`allergy-${i}`} variant="destructive" className="text-xs">
                  <AlertTriangle className="h-3 w-3" aria-hidden="true" />
                  Allergy: {a}
                </Badge>
              ))}
              {selectedPatient.chronic_conditions?.map((c, i) => (
                <Badge key={`cond-${i}`} variant="warning" className="text-xs">
                  {c}
                </Badge>
              ))}
              <Button variant="ghost" size="sm" onClick={handleReset} className="text-xs">
                <RotateCcw className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
                Switch Patient
              </Button>
            </div>
          </Card>

          {/* Split View: Left = Voice & Transcript | Right = Structured Note */}
          <div className="grid gap-5 lg:grid-cols-12">
            {/* LEFT PANE: Recording & Transcript */}
            <Card className="lg:col-span-6 p-5 space-y-5">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <Mic className="h-4 w-4 text-primary" aria-hidden="true" />
                  <h2 className="text-sm font-bold uppercase tracking-wider text-foreground">
                    Voice Capture &amp; Transcript
                  </h2>
                </div>
                <span className="font-mono text-lg font-bold tabular-nums text-foreground">
                  {formatDuration(duration)}
                </span>
              </div>

              <SmoothWaveform
                isRecording={status === "recording"}
                isPaused={status === "paused"}
                audioLevel={audioLevel}
                className="h-20"
              />

              <div className="flex flex-col sm:flex-row items-center justify-between gap-4 pt-1">
                <RecordButton
                  status={status}
                  onStart={handleStartRecording}
                  onStop={handleStopRecording}
                  onPause={handlePauseRecording}
                  onResume={handleResumeRecording}
                  size="sm"
                />

                <div className="flex flex-wrap items-center gap-2">
                  <Select
                    value={uploadModelSize}
                    onValueChange={(v) => {
                      userSelectedUploadModelRef.current = true;
                      const model = v as UploadModelTier;
                      setUploadModelSize(model);
                      if (model === "sarvam") {
                        setTranscriptionEngine("sarvam");
                      } else {
                        setTranscriptionEngine("whisper");
                      }
                    }}
                    disabled={isTranscribingFile}
                  >
                    <SelectTrigger
                      className="w-56 h-8 text-xs font-medium bg-background"
                      aria-label="Transcription model"
                    >
                      <SelectValue placeholder="Model tier" />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="sarvam" className="text-xs">
                        Sarvam AI (Real-Time • Indian Languages)
                      </SelectItem>
                      <SelectItem value="large-v3" className="text-xs">
                        Whisper Large-v3 (Local • Max Accuracy)
                      </SelectItem>
                      <SelectItem value="large-v3-turbo" className="text-xs">
                        Whisper Large-v3-Turbo (Cloud • Groq Backup)
                      </SelectItem>
                      <SelectItem value="medium" className="text-xs">
                        Whisper Medium (Local Balanced / GPU)
                      </SelectItem>
                      <SelectItem value="small" className="text-xs">
                        Whisper Small (Local Fast CPU)
                      </SelectItem>
                      <SelectItem value="base" className="text-xs">
                        Whisper Base (Light CPU)
                      </SelectItem>
                      <SelectItem value="tiny" className="text-xs">
                        Whisper Tiny (Ultra-Fast 1h Offline)
                      </SelectItem>
                    </SelectContent>
                  </Select>

                  <input
                    ref={fileInputRef}
                    type="file"
                    accept="audio/*,.wav,.mp3,.m4a,.webm,.ogg,.flac"
                    className="hidden"
                    onChange={handleFileUpload}
                  />
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() => fileInputRef.current?.click()}
                    disabled={isTranscribingFile}
                    className="text-xs"
                  >
                    {isTranscribingFile ? (
                      <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                    ) : (
                      <Upload className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
                    )}
                    {isTranscribingFile
                      ? `${uploadProgress?.progressPct ?? 0}% Transcribing...`
                      : "Upload Audio (up to 1h+)"}
                  </Button>
                </div>
              </div>

              {isTranscribingFile && uploadProgress && (
                <div className="p-3 rounded-lg border border-primary/25 bg-accent/40 space-y-1.5 text-xs">
                  <div className="flex items-center justify-between gap-2 font-medium text-foreground">
                    <span>{uploadProgress.stage}</span>
                    <span className="font-mono tabular-nums text-primary">
                      {uploadProgress.totalSeconds && uploadProgress.totalSeconds > 0
                        ? `${formatDuration(Math.round(uploadProgress.processedSeconds || 0))} / ${formatDuration(Math.round(uploadProgress.totalSeconds))}`
                        : `${uploadProgress.progressPct}%`}
                    </span>
                  </div>
                  <div className="h-1.5 w-full rounded-full bg-border overflow-hidden">
                    <div
                      className="h-full bg-primary transition-all duration-300"
                      style={{ width: `${Math.max(4, Math.min(100, uploadProgress.progressPct))}%` }}
                    />
                  </div>
                </div>
              )}

              <EditableTranscript
                text={transcriptText}
                onChange={(val) => {
                  transcriptEditedByUserRef.current = true;
                  latestTranscriptRef.current = val;
                  setTranscriptText(val);
                }}
              />

              <div className="flex items-center justify-between gap-3">
                <span className="text-[11px] text-muted-foreground">
                  Edit spoken text above or dictate directly before extracting.
                </span>
                <Button
                  type="button"
                  variant="default"
                  size="sm"
                  onClick={handleExtractNotes}
                  disabled={isExtracting || transcriptText.trim().length < 10}
                  className="font-semibold shrink-0"
                >
                  {isExtracting ? (
                    <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                  ) : (
                    <Sparkles className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
                  )}
                  {isExtracting ? "Extracting..." : "Extract Note & Rx"}
                </Button>
              </div>
            </Card>

            {/* RIGHT PANE: Structured Consultation Note */}
            <Card className="lg:col-span-6 p-5 flex flex-col justify-between space-y-5">
              <div className="space-y-5">
                <div className="flex items-center justify-between border-b border-border pb-3">
                  <div className="flex items-center gap-2">
                    <ClipboardList className="h-4 w-4 text-primary" aria-hidden="true" />
                    <h2 className="text-sm font-bold uppercase tracking-wider text-foreground">
                      Structured Clinical Note
                    </h2>
                  </div>
                  {extraction ? (
                    <Badge variant="success" className="text-[11px]">
                      <CheckCircle2 className="h-3 w-3 mr-1" aria-hidden="true" />
                      Extracted from Visit
                    </Badge>
                  ) : (
                    <Badge variant="outline" className="text-[11px]">
                      Awaiting Extraction
                    </Badge>
                  )}
                </div>

                {!extraction ? (
                  <div className="py-12 text-center space-y-2 rounded-lg border border-dashed border-border bg-muted/20 px-6">
                    <Stethoscope className="h-8 w-8 text-muted-foreground mx-auto opacity-45" aria-hidden="true" />
                    <p className="text-sm font-semibold text-foreground">
                      No structured clinical data extracted yet
                    </p>
                    <p className="text-xs text-muted-foreground max-w-sm mx-auto leading-relaxed">
                      Record or enter the consultation dialogue on the left, then click{" "}
                      <strong>Extract Note &amp; Rx</strong>. Only symptoms, vitals, and medications actually stated will be logged.
                    </p>
                  </div>
                ) : (
                  <div className="space-y-4">
                    {/* Chief Complaint / Diagnosis */}
                    <div className="p-3.5 rounded-lg border border-border bg-background space-y-2">
                      <p className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                        Chief Complaint &amp; Assessment
                      </p>
                      <p className="text-sm font-medium text-foreground">
                        {extraction.symptoms?.chief_complaint ||
                          extraction.chief_complaint ||
                          "No chief complaint captured"}
                      </p>
                      <div className="pt-1 space-y-1">
                        <label className="text-[11px] font-semibold text-muted-foreground block">
                          Provisional Diagnosis (Editable)
                        </label>
                        <Input
                          value={editableDiagnosis}
                          onChange={(e) => setEditableDiagnosis(e.target.value)}
                          placeholder="Add or adjust working diagnosis before report generation"
                          className="h-8 text-xs font-medium bg-card"
                        />
                      </div>
                      {extraction.symptoms?.symptoms && extraction.symptoms.symptoms.length > 0 && (
                        <div className="flex flex-wrap gap-1.5 pt-1">
                          {extraction.symptoms.symptoms.map((sym, i) => (
                            <Badge key={i} variant="warning" className="text-[11px]">
                              {sym.description}
                              {sym.duration ? ` (${sym.duration})` : ""}
                            </Badge>
                          ))}
                        </div>
                      )}
                    </div>

                    {/* Vitals */}
                    {extraction.vitals && (
                      <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 font-mono tabular-nums text-xs">
                        <div className="p-2.5 rounded-lg border border-border bg-background">
                          <span className="text-[10px] text-muted-foreground block">BP</span>
                          <span className="font-semibold">
                            {extraction.vitals.blood_pressure || "—"}
                          </span>
                        </div>
                        <div className="p-2.5 rounded-lg border border-border bg-background">
                          <span className="text-[10px] text-muted-foreground block">PULSE</span>
                          <span className="font-semibold">
                            {extraction.vitals.pulse ? `${extraction.vitals.pulse} bpm` : "—"}
                          </span>
                        </div>
                        <div className="p-2.5 rounded-lg border border-border bg-background">
                          <span className="text-[10px] text-muted-foreground block">TEMP</span>
                          <span className="font-semibold">
                            {extraction.vitals.temperature ? `${extraction.vitals.temperature}°F` : "—"}
                          </span>
                        </div>
                        <div className="p-2.5 rounded-lg border border-border bg-background">
                          <span className="text-[10px] text-muted-foreground block">SpO2</span>
                          <span className="font-semibold">
                            {extraction.vitals.spo2 ? `${extraction.vitals.spo2}%` : "—"}
                          </span>
                        </div>
                      </div>
                    )}

                    {/* Prescribed Medications */}
                    <div className="space-y-2">
                      <p className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground flex items-center gap-1.5">
                        <Pill className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
                        Extracted Medications ({extractedMeds.length})
                      </p>
                      {extractedMeds.length === 0 ? (
                        <p className="text-xs text-muted-foreground italic p-3 rounded-lg border border-border bg-background">
                          No medications were stated in the transcript. You can add them directly in the Rx Editor on the next screen.
                        </p>
                      ) : (
                        <div className="divide-y divide-border rounded-lg border border-border bg-background">
                          {extractedMeds.map((med: any, idx: number) => (
                            <div key={idx} className="p-3 text-xs flex items-start justify-between gap-2">
                              <div>
                                <p className="font-semibold text-foreground">{med.name}</p>
                                <p className="text-muted-foreground mt-0.5">
                                  {[med.dosage, med.frequency, med.timing, med.duration]
                                    .filter(Boolean)
                                    .join(" • ")}
                                </p>
                              </div>
                              {med.route && (
                                <Badge variant="outline" className="font-mono text-[10px]">
                                  {med.route}
                                </Badge>
                              )}
                            </div>
                          ))}
                        </div>
                      )}
                    </div>

                    {/* Diet & Care Summary */}
                    {(extraction.diet_plan?.hydration_advice ||
                      extraction.care_instructions?.lifestyle_recommendations?.length) && (
                        <div className="p-3.5 rounded-lg border border-border bg-background space-y-1.5 text-xs">
                          <p className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                            Diet &amp; Care Advice
                          </p>
                          {extraction.diet_plan?.hydration_advice && (
                            <p className="text-foreground">{extraction.diet_plan.hydration_advice}</p>
                          )}
                          {extraction.care_instructions?.lifestyle_recommendations?.map((tip, i) => (
                            <p key={i} className="text-muted-foreground">• {tip}</p>
                          ))}
                        </div>
                      )}

                    {/* Noise & Chit-Chat Filter Summary */}
                    {extraction.clinical_filter && (
                      <div className="p-3 rounded-lg border border-border bg-muted/20 space-y-2 text-xs">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex items-center gap-2 text-foreground font-medium">
                            <CheckCircle2 className="h-3.5 w-3.5 text-primary shrink-0" aria-hidden="true" />
                            <span>
                              Clinical Filter: kept {extraction.clinical_filter.kept_clause_count} clinical
                              {extraction.clinical_filter.filtered_count > 0
                                ? ` • filtered ${extraction.clinical_filter.filtered_count} chit-chat/noise`
                                : " (no filler detected)"}
                            </span>
                          </div>
                          {extraction.clinical_filter.filtered_count > 0 && (
                            <button
                              type="button"
                              onClick={() => setShowFilteredNoise((v) => !v)}
                              className="text-[11px] font-semibold text-primary hover:underline"
                            >
                              {showFilteredNoise ? "Hide filtered lines" : "View filtered lines"}
                            </button>
                          )}
                        </div>
                        {showFilteredNoise &&
                          extraction.clinical_filter.filtered_noise_lines.length > 0 && (
                            <div className="pt-1.5 border-t border-border/60 space-y-1">
                              <p className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
                                Excluded Non-Clinical / Small Talk:
                              </p>
                              {extraction.clinical_filter.filtered_noise_lines.map((line, i) => (
                                <p key={i} className="text-[11px] text-muted-foreground line-through">
                                  {line}
                                </p>
                              ))}
                            </div>
                          )}
                      </div>
                    )}
                  </div>
                )}
              </div>

              <div className="pt-4 border-t border-border space-y-3">
                {languageHistory.length > 1 && (
                  <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground">
                    <span className="font-medium">Stream sequence:</span>
                    {languageHistory.map((langCode, idx) => (
                      <Badge key={`${langCode}-${idx}`} variant="outline" className="text-[10px] font-mono">
                        {langCode}
                      </Badge>
                    ))}
                  </div>
                )}

                {existingReports.length > 0 && (
                  <div className="flex flex-wrap items-center justify-between gap-2 p-2.5 rounded-lg border border-border bg-background text-xs">
                    <span className="text-muted-foreground">
                      Existing visit report: <strong className="font-mono text-foreground">{existingReports[0].report_number}</strong>
                    </span>
                    <Button size="sm" variant="outline" asChild className="h-7 text-xs">
                      <Link href={`/reports/${existingReports[0].id}`}>Open Existing Report</Link>
                    </Button>
                  </div>
                )}

                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div className="flex flex-wrap items-center gap-1 bg-muted/60 p-1 rounded-lg border border-border">
                    {(
                      [
                        { id: "full", label: "Full Report" },
                        { id: "prescription", label: "Rx Only" },
                        { id: "diet", label: "Diet" },
                        { id: "care", label: "Care" },
                      ] as const
                    ).map((opt) => (
                      <button
                        key={opt.id}
                        type="button"
                        onClick={() => setReportType(opt.id)}
                        className={`px-2.5 py-1 rounded-md text-[11px] font-semibold transition-colors ${reportType === opt.id
                          ? "bg-primary text-primary-foreground"
                          : "text-muted-foreground hover:text-foreground"
                          }`}
                      >
                        {opt.label}
                      </button>
                    ))}
                  </div>
                  <Button
                    type="button"
                    variant="default"
                    onClick={handleGenerateReport}
                    disabled={isGeneratingReport}
                    className="font-semibold"
                  >
                    {isGeneratingReport ? (
                      <>
                        <Loader2 className="mr-2 h-4 w-4 animate-spin" aria-hidden="true" />
                        Generating Report...
                      </>
                    ) : (
                      <>
                        <FileCheck className="mr-2 h-4 w-4" aria-hidden="true" />
                        Generate Report &amp; Open Rx Editor
                      </>
                    )}
                  </Button>
                </div>
              </div>
            </Card>
          </div>
        </div>
      )}
    </div>
  );
}
