"use client";

import Link from "next/link";
import { useState, useEffect } from "react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Logo } from "@/components/brand/Logo";
import {
  Mic,
  FileText,
  ShieldCheck,
  Stethoscope,
  Languages,
  ArrowRight,
  Play,
  Pause,
  RotateCcw,
  User,
  Printer,
  QrCode,
  ClipboardList,
  Database,
  Check,
} from "lucide-react";

const SAMPLE_EXCHANGE = [
  {
    speaker: "Doctor" as const,
    text: "Namaste Mr. Verma, how are you feeling today? What brings you in?",
    lang: "English / Hindi",
  },
  {
    speaker: "Patient" as const,
    text: "Doctor sahab, 3 din se tez bukhar hai aur badan dard bohot zyada hai. Khansi bhi shuru hui hai.",
    lang: "Hindi",
  },
  {
    speaker: "Doctor" as const,
    text: "Let me check your temperature and chest. Temp is 101.4°F, BP 130/85 mmHg, SpO2 98%. Have you taken anything yet?",
    lang: "English",
  },
  {
    speaker: "Patient" as const,
    text: "Bas ek paracetamol li thi kal raat ko, par aaram nahi mila.",
    lang: "Hindi",
  },
  {
    speaker: "Doctor" as const,
    text: "I'm prescribing Tab. Dolo 650mg thrice daily after meals for 3 days and Tab. Azithromycin 500mg once daily for 5 days. Drink warm water, take light khichdi, and avoid cold drinks.",
    lang: "English",
  },
];

const SUPPORTED_LANGUAGES = [
  { name: "English", native: "English", region: "Standard OPD" },
  { name: "Hindi", native: "हिन्दी", region: "North & Central" },
  { name: "Tamil", native: "தமிழ்", region: "Tamil Nadu" },
  { name: "Telugu", native: "తెలుగు", region: "Andhra & Telangana" },
  { name: "Bengali", native: "বাংলা", region: "West Bengal" },
  { name: "Marathi", native: "मराठी", region: "Maharashtra" },
  { name: "Gujarati", native: "ગુજરાતી", region: "Gujarat" },
  { name: "Kannada", native: "ಕನ್ನಡ", region: "Karnataka" },
  { name: "Malayalam", native: "മലയാളം", region: "Kerala" },
  { name: "Punjabi", native: "ਪੰਜਾਬੀ", region: "Punjab" },
];

export default function LandingPage() {
  const [isPlayingDemo, setIsPlayingDemo] = useState(false);
  const [demoStep, setDemoStep] = useState(1);

  useEffect(() => {
    if (!isPlayingDemo) return;
    const timer = setInterval(() => {
      setDemoStep((prev) => {
        if (prev >= SAMPLE_EXCHANGE.length - 1) {
          setIsPlayingDemo(false);
          return prev;
        }
        return prev + 1;
      });
    }, 2000);
    return () => clearInterval(timer);
  }, [isPlayingDemo]);

  const handleToggleDemo = () => {
    if (demoStep >= SAMPLE_EXCHANGE.length - 1 && !isPlayingDemo) {
      setDemoStep(0);
      setIsPlayingDemo(true);
    } else {
      setIsPlayingDemo((v) => !v);
    }
  };

  const handleResetDemo = () => {
    setIsPlayingDemo(false);
    setDemoStep(0);
  };

  return (
    <div className="min-h-screen bg-background text-foreground">
      {/* Top Navigation */}
      <header className="sticky top-0 z-50 border-b border-border bg-card/95 backdrop-blur-sm">
        <div className="max-w-6xl mx-auto flex items-center justify-between px-6 h-16">
          <Logo size="md" href="/" subtitle="Outpatient Chart & Rx" />

          <nav className="hidden md:flex items-center gap-7 text-sm font-medium text-muted-foreground">
            <a href="#preview" className="hover:text-foreground transition-colors">
              Consultation View
            </a>
            <a href="#workflow" className="hover:text-foreground transition-colors">
              Clinic Workflow
            </a>
            <a href="#languages" className="hover:text-foreground transition-colors">
              Languages
            </a>
            <a href="#privacy" className="hover:text-foreground transition-colors">
              Local & Private
            </a>
          </nav>

          <div className="flex items-center gap-2.5">
            <Button variant="ghost" size="sm" asChild className="font-medium">
              <Link href="/login">Sign In</Link>
            </Button>
            <Button variant="default" size="sm" asChild className="font-semibold">
              <Link href="/dashboard">
                Open Workspace
                <ArrowRight className="ml-1.5 h-4 w-4" aria-hidden="true" />
              </Link>
            </Button>
          </div>
        </div>
      </header>

      {/* Main Content */}
      <main>
      {/* Hero Section */}
      <section className="pt-14 pb-12 md:pt-20 md:pb-16 px-6 border-b border-border bg-card">
        <div className="max-w-4xl mx-auto text-center space-y-6">
          <div className="inline-flex items-center gap-2 rounded-md border border-border bg-background px-3 py-1 text-xs font-medium text-muted-foreground">
            <Stethoscope className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
            <span>Built for busy outpatient clinics • Runs locally with offline speech transcription</span>
          </div>

          <h1 className="text-3xl sm:text-5xl font-bold tracking-tight text-foreground leading-[1.15]">
            Spend consultations with your patient,{" "}
            <span className="text-primary">not your keyboard.</span>
          </h1>

          <p className="max-w-2xl mx-auto text-base sm:text-lg text-muted-foreground leading-relaxed">
            MediLab captures bilingual doctor-patient conversations in English and 10 Indian languages, structures symptoms, vitals, and prescriptions strictly from what was spoken, and prints a verified clinic letterhead with bilingual patient instructions.
          </p>

          <div className="flex flex-wrap items-center justify-center gap-3 pt-2">
            <Button size="lg" variant="default" asChild>
              <Link href="/dashboard">
                <Mic className="mr-2 h-4 w-4" aria-hidden="true" />
                Start Consultation Workspace
              </Link>
            </Button>
            <Button
              size="lg"
              variant="outline"
              onClick={() => {
                setDemoStep(0);
                setIsPlayingDemo(true);
                document.getElementById("preview")?.scrollIntoView({ behavior: "smooth" });
              }}
            >
              <Play className="mr-2 h-4 w-4 text-primary" aria-hidden="true" />
              Run Sample Consultation
            </Button>
          </div>

          {/* Grounded Operational Facts (not exaggerated marketing claims) */}
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 pt-6 max-w-3xl mx-auto text-left">
            <div className="rounded-lg border border-border bg-background p-3.5">
              <p className="text-sm font-semibold text-foreground">10+ Languages</p>
              <p className="text-xs text-muted-foreground mt-0.5">English, Hindi, Tamil, Telugu & more</p>
            </div>
            <div className="rounded-lg border border-border bg-background p-3.5">
              <p className="text-sm font-semibold text-foreground">Strict Extraction</p>
              <p className="text-xs text-muted-foreground mt-0.5">Only logs medications you state</p>
            </div>
            <div className="rounded-lg border border-border bg-background p-3.5">
              <p className="text-sm font-semibold text-foreground">Bilingual Rx</p>
              <p className="text-xs text-muted-foreground mt-0.5">English & patient-readable Hindi</p>
            </div>
            <div className="rounded-lg border border-border bg-background p-3.5">
              <p className="text-sm font-semibold text-foreground">Offline Ready</p>
              <p className="text-xs text-muted-foreground mt-0.5">Local Whisper STT & SQLite/Postgres</p>
            </div>
          </div>
        </div>
      </section>

      {/* Split-View Consultation Workspace Preview */}
      <section id="preview" className="py-14 px-6 max-w-6xl mx-auto">
        <div className="rounded-xl border border-border bg-card shadow-paper overflow-hidden">
          {/* Top toolbar */}
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 px-6 py-4 border-b border-border bg-muted/40">
            <div>
              <p className="text-xs font-semibold uppercase tracking-wider text-primary">
                Consultation Split View
              </p>
              <h2 className="text-lg font-bold text-foreground">
                Live Transcript Beside Structured Clinical Chart
              </h2>
            </div>

            <div className="flex items-center gap-2">
              <Button
                variant={isPlayingDemo ? "destructive" : "default"}
                size="sm"
                onClick={handleToggleDemo}
              >
                {isPlayingDemo ? (
                  <>
                    <Pause className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
                    Pause
                  </>
                ) : (
                  <>
                    <Play className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
                    {demoStep >= SAMPLE_EXCHANGE.length - 1 ? "Replay" : "Play Sample"}
                  </>
                )}
              </Button>
              <Button variant="outline" size="sm" onClick={handleResetDemo}>
                <RotateCcw className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
                Reset
              </Button>
            </div>
          </div>

          {/* Two-column workspace */}
          <div className="grid md:grid-cols-2 divide-y md:divide-y-0 md:divide-x divide-border">
            {/* Left: Spoken Conversation */}
            <div className="p-6 space-y-4">
              <div className="flex items-center justify-between">
                <span className="text-xs font-semibold uppercase tracking-wider text-muted-foreground flex items-center gap-1.5">
                  <Mic className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
                  Consultation Audio & Transcript
                </span>
                <Badge variant={isPlayingDemo ? "destructive" : "outline"} className="font-mono text-[11px]">
                  {isPlayingDemo ? "CAPTURING" : "SAMPLE"}
                </Badge>
              </div>

              <div className="space-y-2.5 max-h-[360px] overflow-y-auto pr-1">
                {SAMPLE_EXCHANGE.slice(0, demoStep + 1).map((item, idx) => (
                  <div
                    key={idx}
                    className={`p-3 rounded-lg border text-sm ${
                      item.speaker === "Doctor"
                        ? "bg-accent/50 border-primary/20"
                        : "bg-background border-border"
                    }`}
                  >
                    <div className="flex items-center justify-between text-xs font-semibold mb-1">
                      <span className="inline-flex items-center gap-1.5 text-foreground">
                        {item.speaker === "Doctor" ? (
                          <Stethoscope className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
                        ) : (
                          <User className="h-3.5 w-3.5 text-muted-foreground" aria-hidden="true" />
                        )}
                        {item.speaker === "Doctor" ? "Dr. Sharma" : "Patient (R. Verma)"}
                      </span>
                      <span className="text-[11px] font-normal text-muted-foreground">{item.lang}</span>
                    </div>
                    <p className="text-foreground/90 leading-relaxed">{item.text}</p>
                  </div>
                ))}
              </div>
            </div>

            {/* Right: Clinical Note & Prescription Output */}
            <div className="p-6 space-y-4 bg-background/50">
              <div className="flex items-center justify-between">
                <span className="text-xs font-semibold uppercase tracking-wider text-muted-foreground flex items-center gap-1.5">
                  <ClipboardList className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
                  Structured Visit Note & Rx
                </span>
                <Badge variant="success" className="text-[11px]">
                  Editable Before Signing
                </Badge>
              </div>

              <div className="rounded-lg border border-border bg-card p-4 space-y-4">
                <div>
                  <p className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                    Chief Complaints
                  </p>
                  <div className="flex flex-wrap gap-1.5 mt-1.5">
                    <Badge variant="warning">Fever (3 days)</Badge>
                    <Badge variant="warning">Myalgia / Body ache</Badge>
                    {demoStep >= 1 && <Badge variant="warning">Cough</Badge>}
                  </div>
                </div>

                <div>
                  <p className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                    Vitals
                  </p>
                  <div className="grid grid-cols-3 gap-2 mt-1.5 font-mono tabular-nums text-xs">
                    <div className="p-2 rounded-md bg-muted/50 border border-border">
                      <span className="text-muted-foreground block text-[10px]">TEMP</span>
                      <span className="font-semibold text-foreground">
                        {demoStep >= 2 ? "101.4°F" : "—"}
                      </span>
                    </div>
                    <div className="p-2 rounded-md bg-muted/50 border border-border">
                      <span className="text-muted-foreground block text-[10px]">BP</span>
                      <span className="font-semibold text-foreground">
                        {demoStep >= 2 ? "130/85" : "—"}
                      </span>
                    </div>
                    <div className="p-2 rounded-md bg-muted/50 border border-border">
                      <span className="text-muted-foreground block text-[10px]">SpO2</span>
                      <span className="font-semibold text-foreground">
                        {demoStep >= 2 ? "98%" : "—"}
                      </span>
                    </div>
                  </div>
                </div>

                <div>
                  <p className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                    Prescription (Rx)
                  </p>
                  {demoStep >= 4 ? (
                    <div className="mt-1.5 divide-y divide-border rounded-md border border-border text-xs">
                      <div className="p-2.5 flex items-center justify-between gap-2">
                        <div>
                          <p className="font-semibold text-foreground">Tab. Dolo 650mg</p>
                          <p className="text-muted-foreground">1 tab • TDS (After Meals) • 3 days</p>
                        </div>
                        <Badge variant="outline" className="font-mono text-[10px]">Oral</Badge>
                      </div>
                      <div className="p-2.5 flex items-center justify-between gap-2">
                        <div>
                          <p className="font-semibold text-foreground">Tab. Azithromycin 500mg</p>
                          <p className="text-muted-foreground">1 tab • OD • 5 days</p>
                        </div>
                        <Badge variant="outline" className="font-mono text-[10px]">Oral</Badge>
                      </div>
                    </div>
                  ) : (
                    <p className="text-xs text-muted-foreground italic py-2">
                      Awaiting spoken prescription instructions...
                    </p>
                  )}
                </div>

                <div>
                  <p className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                    Dietary & Home Care
                  </p>
                  <p className="text-xs text-foreground mt-1 leading-relaxed">
                    {demoStep >= 4
                      ? "Warm water hydration, light khichdi, avoid cold drinks."
                      : "Captured automatically when stated during closing advice."}
                  </p>
                </div>
              </div>
            </div>
          </div>

          <div className="px-6 py-3.5 border-t border-border bg-muted/30 flex flex-col sm:flex-row items-center justify-between gap-3 text-xs text-muted-foreground">
            <span className="flex items-center gap-1.5">
              <ShieldCheck className="h-4 w-4 text-primary" aria-hidden="true" />
              Clinician reviews and approves every entry before generating the final PDF.
            </span>
            <Button size="sm" variant="outline" asChild>
              <Link href="/recording">Open Live Consultation Workspace</Link>
            </Button>
          </div>
        </div>
      </section>

      {/* Workflow Capabilities */}
      <section id="workflow" className="py-14 px-6 max-w-6xl mx-auto border-t border-border">
        <div className="max-w-2xl mb-10 space-y-2">
          <p className="text-xs font-semibold uppercase tracking-wider text-primary">
            Designed Around OPD Reality
          </p>
          <h2 className="text-2xl sm:text-3xl font-bold tracking-tight text-foreground">
            Everything required from check-in to printed prescription
          </h2>
        </div>

        <div className="grid sm:grid-cols-2 lg:grid-cols-3 gap-5">
          {[
            {
              icon: Mic,
              title: "Local Whisper Speech Capture",
              desc: "Streams microphone audio over WebSocket or transcribes uploaded recordings locally using faster-whisper on CPU or GPU.",
            },
            {
              icon: Languages,
              title: "Bilingual & Regional Context",
              desc: "Handles English alongside Hindi, Tamil, Telugu, Bengali, Marathi, Gujarati, Kannada, Malayalam, and Punjabi.",
            },
            {
              icon: FileText,
              title: "Structured Rx Editor",
              desc: "Review extracted diagnosis, vitals, dosage frequency, meal timing, and Hindi patient guidance in a clean table.",
            },
            {
              icon: Printer,
              title: "Clinic Letterhead PDF",
              desc: "Generates print-ready A4 clinical prescriptions and standalone HTML exports formatted with clinic and doctor credentials.",
            },
            {
              icon: QrCode,
              title: "Tamper-Evident QR Verification",
              desc: "Each report receives a SHA-256 checksum and public verification link so pharmacies and patients can verify authenticity.",
            },
            {
              icon: Database,
              title: "Works Offline or Self-Hosted",
              desc: "Runs on local SQLite and local disk storage for single-clinic laptops, or scales to PostgreSQL, Redis, and MinIO.",
            },
          ].map((item) => (
            <div
              key={item.title}
              className="rounded-xl border border-border bg-card p-6 space-y-3 shadow-paper"
            >
              <div className="h-10 w-10 rounded-lg bg-accent text-primary flex items-center justify-center">
                <item.icon className="h-5 w-5" aria-hidden="true" />
              </div>
              <h3 className="text-base font-semibold text-foreground">{item.title}</h3>
              <p className="text-sm text-muted-foreground leading-relaxed">{item.desc}</p>
            </div>
          ))}
        </div>
      </section>

      {/* Supported Languages */}
      <section id="languages" className="py-14 px-6 max-w-6xl mx-auto border-t border-border">
        <div className="flex flex-col md:flex-row md:items-end justify-between gap-4 mb-8">
          <div className="space-y-1.5">
            <p className="text-xs font-semibold uppercase tracking-wider text-primary">
              Multilingual OPD Support
            </p>
            <h2 className="text-2xl font-bold text-foreground">
              Built for natural clinical dialogue across India
            </h2>
          </div>
          <p className="text-sm text-muted-foreground max-w-md">
            Consult in the language your patient is most comfortable speaking, then issue clear English + Hindi dosing guidance.
          </p>
        </div>

        <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-5 gap-3">
          {SUPPORTED_LANGUAGES.map((lang) => (
            <div
              key={lang.name}
              className="rounded-lg border border-border bg-card p-3.5"
            >
              <p className="text-sm font-semibold text-foreground">{lang.name}</p>
              <p className="text-sm text-primary font-medium mt-0.5">{lang.native}</p>
              <p className="text-[11px] text-muted-foreground mt-1">{lang.region}</p>
            </div>
          ))}
        </div>
      </section>

      {/* Privacy & Closing CTA */}
      <section id="privacy" className="py-14 px-6 max-w-6xl mx-auto">
        <div className="rounded-xl border border-primary/20 bg-primary text-primary-foreground p-8 md:p-12 flex flex-col md:flex-row md:items-center justify-between gap-6">
          <div className="space-y-3 max-w-xl">
            <div className="inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider opacity-90">
              <Check className="h-4 w-4" aria-hidden="true" />
              Local-First Clinical Records
            </div>
            <h2 className="text-2xl md:text-3xl font-bold tracking-tight">
              Ready for your next outpatient shift.
            </h2>
            <p className="text-sm md:text-base opacity-90 leading-relaxed">
              Sign in with your clinic account to manage patient charts, record consultations, and issue verified prescriptions.
            </p>
          </div>
          <div className="flex flex-wrap gap-3 shrink-0">
            <Button
              size="lg"
              variant="secondary"
              asChild
              className="bg-background text-foreground hover:bg-background/90 font-semibold"
            >
              <Link href="/dashboard">
                Open Doctor Workspace
                <ArrowRight className="ml-2 h-4 w-4" aria-hidden="true" />
              </Link>
            </Button>
          </div>
        </div>
      </section>
      </main>

      {/* Footer */}
      <footer className="border-t border-border py-8 px-6 bg-card">
        <div className="max-w-6xl mx-auto flex flex-col sm:flex-row items-center justify-between gap-4 text-xs text-muted-foreground">
          <Logo size="sm" href="/" subtitle="Clinical Chart & Rx" />
          <div className="flex flex-wrap items-center gap-5">
            <Link href="/dashboard" className="hover:text-foreground">Overview</Link>
            <Link href="/recording" className="hover:text-foreground">Consultation</Link>
            <Link href="/patients" className="hover:text-foreground">Patients</Link>
            <Link href="/reports" className="hover:text-foreground">Reports & Rx</Link>
            <Link href="/settings" className="hover:text-foreground">Settings</Link>
          </div>
          <p>&copy; {new Date().getFullYear()} MediLab Clinical Documentation</p>
        </div>
      </footer>
    </div>
  );
}
