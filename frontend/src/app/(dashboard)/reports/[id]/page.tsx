"use client";

import { useState, useEffect, useMemo } from "react";
import { useParams, useRouter } from "next/navigation";
import Link from "next/link";
import {
  useReport,
  useReportPreview,
  useDownloadReport,
  useExportHtmlReport,
  useDeleteReport,
  useUpdateReport,
} from "@/hooks/useReports";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import {
  ArrowLeft,
  Download,
  Printer,
  Trash2,
  FileText,
  Calendar,
  Loader2,
  ExternalLink,
  ShieldCheck,
  CheckCircle2,
  FileCode,
  Edit3,
  Eye,
  Plus,
  Save,
  X,
  Stethoscope,
  Pill,
  AlertTriangle,
  Apple,
  ChevronUp,
  ChevronDown,
  Copy,
  Search,
} from "lucide-react";
import { formatDateTime, cn } from "@/lib/utils";
import type { Report, ReportMedication, ReportUpdatePayload } from "@/types";

interface EditorFormState {
  diagnosis: string;
  icd_code: string;
  clinical_notes: string;
  vitals: string;
  medications: ReportMedication[];
  dietary_advice: string;
  care_instructions: string;
  investigations: string;
  follow_up: string;
  red_flags: string;
}

function formatVitalsForInput(vitals?: string | Record<string, unknown> | null): string {
  if (!vitals) return "";
  if (typeof vitals === "string") return vitals;
  if (typeof vitals.summary === "string" && vitals.summary.trim()) {
    return vitals.summary.trim();
  }
  const parts: string[] = [];
  if (vitals.blood_pressure) parts.push(`BP: ${vitals.blood_pressure}`);
  if (vitals.pulse) parts.push(`Pulse: ${vitals.pulse} bpm`);
  if (vitals.spo2) parts.push(`SpO2: ${vitals.spo2}%`);
  if (vitals.temperature) parts.push(`Temp: ${vitals.temperature}°F`);
  if (vitals.weight_kg) parts.push(`Wt: ${vitals.weight_kg} kg`);
  if (vitals.blood_sugar) parts.push(`Sugar: ${vitals.blood_sugar}`);
  return parts.join(" • ");
}

function formatListForInput(val?: string | string[] | null): string {
  if (!val) return "";
  return Array.isArray(val) ? val.join("\n") : val;
}

function parseDurationDays(val?: string | number | null): number | undefined {
  if (typeof val === "number" && Number.isFinite(val) && val > 0) return Math.round(val);
  if (!val) return undefined;
  const text = String(val).toLowerCase();
  const match = text.match(/(\d+)/);
  if (!match) return undefined;
  const n = parseInt(match[1], 10);
  if (text.includes("month")) return n * 30;
  if (text.includes("week")) return n * 7;
  return n;
}

const CLINICAL_DRUG_PRESETS: Array<{
  category: string;
  chipLabel: string;
  name: string;
  generic: string;
  hindi_name: string;
  dosage: string;
  frequency: string;
  times_per_day: number;
  timing: string;
  timing_hindi: string;
  duration: string;
  route: string;
}> = [
    {
      category: "Fever & Pain",
      chipLabel: "+ Tab. Dolo 650mg",
      name: "Tab. Dolo 650mg",
      generic: "Paracetamol 650mg",
      hindi_name: "डोलो 650 मि.ग्रा.",
      dosage: "1 Tablet",
      frequency: "TDS [ 1 - 1 - 1 ]",
      times_per_day: 3,
      timing: "After Meals",
      timing_hindi: "भोजन के बाद",
      duration: "5 Days",
      route: "Oral",
    },
    {
      category: "Fever & Pain",
      chipLabel: "+ Tab. Combiflam",
      name: "Tab. Combiflam",
      generic: "Ibuprofen 400mg + Paracetamol 325mg",
      hindi_name: "कॉम्बिफ़्लैम टैबलेट",
      dosage: "1 Tablet",
      frequency: "BD [ 1 - 0 - 1 ]",
      times_per_day: 2,
      timing: "After Meals",
      timing_hindi: "भोजन के बाद",
      duration: "3 Days",
      route: "Oral",
    },
    {
      category: "Antibiotics",
      chipLabel: "+ Tab. Azithromycin 500mg",
      name: "Tab. Azithromycin 500mg",
      generic: "Azithromycin 500mg",
      hindi_name: "एज़िथ्रोमाइसिन 500 मि.ग्रा.",
      dosage: "1 Tablet",
      frequency: "OD [ 0 - 0 - 1 ]",
      times_per_day: 1,
      timing: "After Meals",
      timing_hindi: "भोजन के बाद",
      duration: "3 Days",
      route: "Oral",
    },
    {
      category: "Antibiotics",
      chipLabel: "+ Tab. Augmentin 625",
      name: "Tab. Augmentin 625 Duo",
      generic: "Amoxicillin 500mg + Clavulanic Acid 125mg",
      hindi_name: "ऑगमेंटिन 625 डुओ",
      dosage: "1 Tablet",
      frequency: "BD [ 1 - 0 - 1 ]",
      times_per_day: 2,
      timing: "After Meals",
      timing_hindi: "भोजन के बाद",
      duration: "5 Days",
      route: "Oral",
    },
    {
      category: "Gastro",
      chipLabel: "+ Cap. Pan 40mg",
      name: "Cap. Pan 40mg",
      generic: "Pantoprazole 40mg",
      hindi_name: "पैन 40 कैप्सूल",
      dosage: "1 Capsule",
      frequency: "OD [ 1 - 0 - 0 ]",
      times_per_day: 1,
      timing: "Empty Stomach",
      timing_hindi: "सुबह खाली पेट",
      duration: "5 Days",
      route: "Oral",
    },
    {
      category: "Respiratory",
      chipLabel: "+ Tab. Monticope",
      name: "Tab. Monticope",
      generic: "Levocetirizine 5mg + Montelukast 10mg",
      hindi_name: "मॉन्टीकोप टैबलेट",
      dosage: "1 Tablet",
      frequency: "OD [ 0 - 0 - 1 ]",
      times_per_day: 1,
      timing: "At Bedtime",
      timing_hindi: "रात को सोने से पहले",
      duration: "7 Days",
      route: "Oral",
    },
    {
      category: "Chronic",
      chipLabel: "+ Tab. Telma 40mg",
      name: "Tab. Telma 40mg",
      generic: "Telmisartan 40mg",
      hindi_name: "टेल्मा 40 मि.ग्रा.",
      dosage: "1 Tablet",
      frequency: "OD [ 1 - 0 - 0 ]",
      times_per_day: 1,
      timing: "After Meals",
      timing_hindi: "सुबह नाश्ते के बाद",
      duration: "1 Month",
      route: "Oral",
    },
  ];

const PRESET_CATEGORIES = ["All", "Fever & Pain", "Antibiotics", "Respiratory", "Gastro", "Chronic"];

const DOSAGE_PILLS = [
  "1 Tablet",
  "2 Tablets",
  "1 Capsule",
  "5 ml Syrup",
  "10 ml Syrup",
  "1 Puff",
  "2 Drops",
];

const FREQUENCY_PILLS = [
  { label: "TDS [ 1 - 1 - 1 ]", code: "TDS [ 1 - 1 - 1 ]", times: 3 },
  { label: "BD [ 1 - 0 - 1 ]", code: "BD [ 1 - 0 - 1 ]", times: 2 },
  { label: "OD [ 0 - 0 - 1 ]", code: "OD [ 0 - 0 - 1 ]", times: 1 },
  { label: "OD [ 1 - 0 - 0 ]", code: "OD [ 1 - 0 - 0 ]", times: 1 },
  { label: "QID [ 1 - 1 - 1 - 1 ]", code: "QID [ 1 - 1 - 1 - 1 ]", times: 4 },
  { label: "SOS", code: "SOS", times: 1 },
];

const TIMING_PILLS = [
  { label: "After Meals", hindi: "भोजन के बाद" },
  { label: "Before Meals", hindi: "भोजन से पहले" },
  { label: "Empty Stomach", hindi: "सुबह खाली पेट" },
  { label: "At Bedtime", hindi: "रात को सोने से पहले" },
];

const DURATION_PILLS = ["3 Days", "5 Days", "7 Days", "10 Days", "14 Days", "1 Month", "SOS"];

function resolveMedicationSlots(med: ReportMedication) {
  const combined = `${med.frequency || ""} ${med.timing || ""} ${med.special_instructions || med.instructions || ""}`.toLowerCase();
  const rel = (med.relation_to_food || "").toLowerCase();
  const tpd = Number(med.times_per_day || 0);
  let morning = false;
  let afternoon = false;
  let evening = false;
  let night = false;
  let asNeeded = false;

  const m4 = combined.match(/(?<!\d)(\d+)\s*[-/]\s*(\d+)\s*[-/]\s*(\d+)\s*[-/]\s*(\d+)(?!\d)/);
  const m3 = combined.match(/(?<!\d)(\d+)\s*[-/]\s*(\d+)\s*[-/]\s*(\d+)(?!\d)/);

  if (m4) {
    morning = Number(m4[1]) > 0;
    afternoon = Number(m4[2]) > 0;
    evening = Number(m4[3]) > 0;
    night = Number(m4[4]) > 0;
  } else if (m3) {
    morning = Number(m3[1]) > 0;
    afternoon = Number(m3[2]) > 0;
    night = Number(m3[3]) > 0;
  } else {
    const mWord = /\b(morning|breakfast|subah|ravile|am)\b|सुबह|नाश्त/.test(combined) || rel === "empty_stomach" || combined.includes("empty stomach");
    const aWord = /\b(afternoon|lunch|noon|midday|uchakku|dopahar)\b|दोपहर/.test(combined);
    const eWord = /\b(evening|shaam|sham)\b|शाम/.test(combined);
    const nWord = /\b(night|bedtime|bed\s*time|sleep|dinner|hs|raat|raathri|pm)\b|रात|सोने/.test(combined);

    if (mWord || aWord || eWord || nWord) {
      morning = mWord;
      afternoon = aWord;
      evening = eWord;
      night = nWord;
      const cnt = Number(morning) + Number(afternoon) + Number(evening) + Number(night);
      if (tpd === 2 && /\b(twice|bd|two\s+times)\b/.test(combined) && cnt < 2) {
        morning = true;
        night = true;
      } else if (tpd === 3 && /\b(thrice|tds|tid|three\s+times)\b/.test(combined) && cnt < 3) {
        morning = true;
        afternoon = true;
        night = true;
      } else if (tpd >= 4 && /\b(qid|four\s+times)\b/.test(combined)) {
        morning = afternoon = evening = night = true;
      }
    } else if (/\b(sos|as\s+needed|when\s+needed|when\s+required|prn)\b/.test(combined) && !/\b(od|bd|tds|tid|qid|once|twice|thrice|daily)\b/.test(combined)) {
      asNeeded = true;
    } else if (tpd >= 4 || /\b(qid|four\s+times)\b/.test(combined)) {
      morning = afternoon = evening = night = true;
    } else if (tpd === 3 || /\b(tds|tid|thrice|three\s+times)\b/.test(combined)) {
      morning = afternoon = night = true;
    } else if (tpd === 2 || /\b(bd|twice|two\s+times)\b/.test(combined)) {
      morning = night = true;
    } else if (/\bhs\b/.test(combined)) {
      night = true;
    } else if (tpd === 1 || /\b(od|once|daily|every\s*day)\b/.test(combined)) {
      morning = true;
    }
  }

  return { morning, afternoon, evening, night, asNeeded };
}

export default function ReportDetailPage() {
  const params = useParams();
  const router = useRouter();
  const reportId = params.id as string;

  const [deleteDialogOpen, setDeleteDialogOpen] = useState(false);
  const [isEditing, setIsEditing] = useState(false);
  const [saveSuccess, setSaveSuccess] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [selectedCategory, setSelectedCategory] = useState<string>("All");
  const [presetSearch, setPresetSearch] = useState<string>("");
  const [iframeHeight, setIframeHeight] = useState<number>(640);

  const { data: report, isLoading } = useReport(reportId);
  const { data: previewHtml, isLoading: previewLoading, refetch: refetchPreview } = useReportPreview(reportId);
  const downloadMutation = useDownloadReport();
  const exportMutation = useExportHtmlReport();
  const deleteMutation = useDeleteReport();
  const updateMutation = useUpdateReport();

  const [formData, setFormData] = useState<EditorFormState>({
    diagnosis: "",
    icd_code: "",
    clinical_notes: "",
    vitals: "",
    medications: [],
    dietary_advice: "",
    care_instructions: "",
    investigations: "",
    follow_up: "",
    red_flags: "",
  });

  const filteredPresets = useMemo(() => {
    return CLINICAL_DRUG_PRESETS.filter((p) => {
      const matchesCategory = selectedCategory === "All" || p.category === selectedCategory;
      const matchesSearch =
        !presetSearch.trim() ||
        p.name.toLowerCase().includes(presetSearch.toLowerCase()) ||
        p.generic.toLowerCase().includes(presetSearch.toLowerCase()) ||
        p.hindi_name.includes(presetSearch);
      return matchesCategory && matchesSearch;
    });
  }, [selectedCategory, presetSearch]);

  useEffect(() => {
    if (report) {
      setFormData({
        diagnosis: report.diagnosis || "",
        icd_code: report.icd_code || "",
        clinical_notes: report.clinical_notes || "",
        vitals: formatVitalsForInput(report.vitals),
        medications: Array.isArray(report.medications)
          ? report.medications.map((m) => ({
            ...m,
            duration: m.duration || (m.duration_days ? `${m.duration_days} Days` : ""),
            timing_hindi: m.timing_hindi || m.instructions_hindi || "",
          }))
          : [],
        dietary_advice: report.dietary_advice || "",
        care_instructions: report.care_instructions || "",
        investigations: formatListForInput(report.investigations),
        follow_up: report.follow_up || "",
        red_flags: formatListForInput(report.red_flags),
      });
    }
  }, [report]);

  const handlePrint = () => {
    const existingIframe = document.getElementById("prescription-preview-iframe") as HTMLIFrameElement;
    if (existingIframe?.contentWindow) {
      existingIframe.contentWindow.focus();
      existingIframe.contentWindow.print();
      return;
    }
    if (previewHtml) {
      const hiddenIframe = document.createElement("iframe");
      hiddenIframe.style.position = "fixed";
      hiddenIframe.style.width = "0";
      hiddenIframe.style.height = "0";
      hiddenIframe.style.border = "0";
      document.body.appendChild(hiddenIframe);
      if (hiddenIframe.contentWindow) {
        hiddenIframe.contentWindow.document.open();
        hiddenIframe.contentWindow.document.write(previewHtml);
        hiddenIframe.contentWindow.document.close();
        setTimeout(() => {
          hiddenIframe.contentWindow?.focus();
          hiddenIframe.contentWindow?.print();
          setTimeout(() => {
            if (document.body.contains(hiddenIframe)) document.body.removeChild(hiddenIframe);
          }, 1500);
        }, 300);
      }
    }
  };

  const handleDelete = async () => {
    await deleteMutation.mutateAsync(reportId);
    router.push("/reports");
  };

  const handleAddMedication = () => {
    const newMed: ReportMedication = {
      id: `med-${Date.now()}`,
      name: "",
      generic: "",
      hindi_name: "",
      dosage: "1 Tablet",
      frequency: "BD [ 1 - 0 - 1 ]",
      times_per_day: 2,
      timing: "After Meals",
      timing_hindi: "भोजन के बाद",
      duration: "5 Days",
      route: "Oral",
    };
    setFormData((prev) => ({
      ...prev,
      medications: [...(prev.medications || []), newMed],
    }));
  };

  const handleAddPreset = (preset: (typeof CLINICAL_DRUG_PRESETS)[0]) => {
    const newMed: ReportMedication = {
      id: `med-${Date.now()}`,
      name: preset.name,
      generic: preset.generic,
      hindi_name: preset.hindi_name,
      dosage: preset.dosage,
      frequency: preset.frequency,
      times_per_day: preset.times_per_day,
      timing: preset.timing,
      timing_hindi: preset.timing_hindi,
      duration: preset.duration,
      route: preset.route,
    };
    setFormData((prev) => ({
      ...prev,
      medications: [...(prev.medications || []), newMed],
    }));
  };

  const handleUpdateMedication = (
    index: number,
    field: keyof ReportMedication,
    value: string | number
  ) => {
    setFormData((prev) => {
      const list = [...(prev.medications || [])];
      list[index] = { ...list[index], [field]: value };
      return { ...prev, medications: list };
    });
  };

  const handleRemoveMedication = (index: number) => {
    setFormData((prev) => {
      const list = [...(prev.medications || [])];
      list.splice(index, 1);
      return { ...prev, medications: list };
    });
  };

  const handleMoveMedication = (index: number, direction: "up" | "down") => {
    setFormData((prev) => {
      const list = [...(prev.medications || [])];
      const targetIndex = direction === "up" ? index - 1 : index + 1;
      if (targetIndex < 0 || targetIndex >= list.length) return prev;
      const temp = list[index];
      list[index] = list[targetIndex];
      list[targetIndex] = temp;
      return { ...prev, medications: list };
    });
  };

  const handleDuplicateMedication = (index: number) => {
    setFormData((prev) => {
      const list = [...(prev.medications || [])];
      const source = list[index];
      list.splice(index + 1, 0, {
        ...source,
        id: `med-${Date.now()}`,
        name: `${source.name} (Copy)`,
      });
      return { ...prev, medications: list };
    });
  };

  const handleSaveReport = async () => {
    setSaveError(null);
    try {
      const payload: ReportUpdatePayload = {
        diagnosis: formData.diagnosis.trim(),
        icd_code: formData.icd_code.trim(),
        clinical_notes: formData.clinical_notes.trim(),
        vitals: formData.vitals.trim(),
        medications: formData.medications.map((m) => ({
          name: m.name,
          type: m.type || "tablet",
          generic: m.generic?.trim() || undefined,
          hindi_name: m.hindi_name?.trim() || undefined,
          dosage: m.dosage || "-",
          frequency: m.frequency || "-",
          times_per_day: m.times_per_day,
          timing: m.timing,
          timing_hindi: m.timing_hindi || m.instructions_hindi,
          relation_to_food: m.relation_to_food,
          duration: m.duration?.trim() || undefined,
          duration_days: parseDurationDays(m.duration_days ?? m.duration),
          route: m.route || "Oral",
          special_instructions: m.special_instructions || m.instructions || undefined,
          instructions_hindi: m.timing_hindi || m.instructions_hindi,
        })),
        investigations: formData.investigations
          .split(/[\n,]+/)
          .map((s) => s.trim())
          .filter(Boolean),
        dietary_advice: formData.dietary_advice.trim(),
        care_instructions: formData.care_instructions.trim(),
        follow_up: formData.follow_up.trim(),
        red_flags: formData.red_flags
          .split(/\n+/)
          .map((s) => s.trim())
          .filter(Boolean),
      };
      await updateMutation.mutateAsync({
        id: reportId,
        data: payload,
      });
      await refetchPreview();
      setSaveSuccess(true);
      setIsEditing(false);
      setTimeout(() => setSaveSuccess(false), 5000);
    } catch (err: any) {
      setSaveError(err?.response?.data?.detail || "Failed to save prescription edits");
    }
  };

  const handleSignReport = async () => {
    setSaveError(null);
    try {
      await updateMutation.mutateAsync({
        id: reportId,
        data: { status: "signed" },
      });
      await refetchPreview();
      setSaveSuccess(true);
      setTimeout(() => setSaveSuccess(false), 5000);
    } catch (err: any) {
      setSaveError(err?.response?.data?.detail || "Failed to finalize report status");
    }
  };

  const reportTypeLabels: Record<string, string> = {
    full: "Full Clinical Report & Rx",
    prescription: "Medical Prescription (Rx)",
    prescription_only: "Medical Prescription (Rx)",
    diet: "Diet & Nutrition Plan",
    diet_only: "Diet & Nutrition Plan",
    care: "Care Instructions",
    care_only: "Care Instructions",
  };

  if (isLoading) {
    return (
      <div className="space-y-6">
        <Skeleton className="h-28 w-full rounded-xl" />
        <Skeleton className="h-[540px] w-full rounded-xl" />
      </div>
    );
  }

  if (!report) {
    return (
      <Card className="p-12 text-center border-dashed">
        <FileText className="h-10 w-10 text-muted-foreground mx-auto mb-3 opacity-45" aria-hidden="true" />
        <h2 className="text-lg font-semibold text-foreground">Report document not found</h2>
        <p className="text-sm text-muted-foreground mt-1 mb-5">
          This report may have expired or been deleted.
        </p>
        <Button asChild variant="default">
          <Link href="/reports">Back to Reports</Link>
        </Button>
      </Card>
    );
  }

  return (
    <div className="max-w-6xl mx-auto space-y-6 pb-16">
      {saveSuccess && (
        <div className="p-4 rounded-lg bg-[#ECFDF3] border border-[#ABEFC6] flex items-center justify-between text-[#067647] text-xs font-medium">
          <div className="flex items-center gap-2.5">
            <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span>Prescription changes saved and recompiled into the letterhead preview and PDF.</span>
          </div>
          <Button size="sm" variant="ghost" onClick={() => setSaveSuccess(false)}>
            <X className="h-4 w-4" aria-hidden="true" />
          </Button>
        </div>
      )}

      {saveError && (
        <div role="alert" className="p-3.5 rounded-lg bg-destructive/10 border border-destructive/25 text-destructive text-xs font-medium">
          {saveError}
        </div>
      )}

      {/* Header Banner */}
      <div className="p-5 md:p-6 rounded-xl border border-border bg-card shadow-paper flex flex-col lg:flex-row lg:items-center justify-between gap-4">
        <div className="flex items-start sm:items-center gap-3.5 min-w-0">
          <Button variant="outline" size="iconSm" asChild aria-label="Back to reports" className="shrink-0">
            <Link href="/reports">
              <ArrowLeft className="h-4 w-4" aria-hidden="true" />
            </Link>
          </Button>

          <div className="flex items-center gap-3.5 min-w-0">
            <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-accent text-primary">
              <FileText className="h-5 w-5" aria-hidden="true" />
            </div>
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <h1 className="text-xl md:text-2xl font-bold tracking-tight text-foreground font-mono tabular-nums">
                  {report.report_number}
                </h1>
                <Badge
                  variant={report.status === "signed" || report.status === "completed" ? "success" : "outline"}
                  className="text-[11px] capitalize"
                >
                  <ShieldCheck className="h-3 w-3 mr-1" aria-hidden="true" />
                  {report.status}
                </Badge>
              </div>
              <p className="text-xs text-muted-foreground mt-0.5 tabular-nums truncate">
                {report.patient_name ? (
                  <>
                    <span className="font-semibold text-foreground">{report.patient_name}</span>
                    {report.patient_id_code ? ` (${report.patient_id_code})` : ""} •{" "}
                  </>
                ) : null}
                {reportTypeLabels[report.report_type] || report.report_type} • Issued{" "}
                {formatDateTime(report.created_at)}
              </p>
            </div>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2 shrink-0">
          <Button
            variant={isEditing ? "default" : "outline"}
            size="sm"
            onClick={() => setIsEditing(!isEditing)}
            className="h-9 font-semibold"
          >
            {isEditing ? (
              <>
                <Eye className="mr-1.5 h-4 w-4" aria-hidden="true" />
                View Preview
              </>
            ) : (
              <>
                <Edit3 className="mr-1.5 h-4 w-4 text-primary" aria-hidden="true" />
                Edit Report &amp; Rx
              </>
            )}
          </Button>

          {report.status !== "signed" && !isEditing && (
            <Button
              variant="outline"
              size="sm"
              onClick={handleSignReport}
              disabled={updateMutation.isPending}
              className="h-9 font-semibold border-primary/40 text-primary hover:bg-accent"
            >
              <CheckCircle2 className="mr-1.5 h-4 w-4" aria-hidden="true" />
              Sign &amp; Finalize
            </Button>
          )}

          <Button
            variant="default"
            size="sm"
            onClick={() =>
              downloadMutation.mutate({ id: reportId, reportNumber: report.report_number })
            }
            disabled={downloadMutation.isPending || isEditing}
            className="h-9 font-semibold"
          >
            {downloadMutation.isPending ? (
              <Loader2 className="mr-1.5 h-4 w-4 animate-spin" aria-hidden="true" />
            ) : (
              <Download className="mr-1.5 h-4 w-4" aria-hidden="true" />
            )}
            Download PDF
          </Button>

          <div className="flex items-center gap-1 pl-1 border-l border-border">
            <Button
              variant="outline"
              size="iconSm"
              onClick={handlePrint}
              disabled={!previewHtml || isEditing}
              className="h-9 w-9"
              title="Print Letterhead"
              aria-label="Print report"
            >
              <Printer className="h-4 w-4" aria-hidden="true" />
            </Button>

            <Button
              variant="outline"
              size="iconSm"
              onClick={() =>
                exportMutation.mutate({ id: reportId, reportNumber: report.report_number })
              }
              disabled={!previewHtml || exportMutation.isPending || isEditing}
              className="h-9 w-9"
              title="Export Standalone HTML"
              aria-label="Export HTML"
            >
              {exportMutation.isPending ? (
                <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
              ) : (
                <FileCode className="h-4 w-4" aria-hidden="true" />
              )}
            </Button>

            <Dialog open={deleteDialogOpen} onOpenChange={setDeleteDialogOpen}>
              <DialogTrigger asChild>
                <Button
                  variant="outline"
                  size="iconSm"
                  className="h-9 w-9 text-destructive hover:bg-destructive/10"
                  aria-label="Delete report"
                  title="Delete report"
                >
                  <Trash2 className="h-4 w-4" aria-hidden="true" />
                </Button>
              </DialogTrigger>
              <DialogContent>
                <DialogHeader>
                  <DialogTitle>Delete Report Record?</DialogTitle>
                  <DialogDescription>
                    Permanently remove report {report.report_number}? This action cannot be undone.
                  </DialogDescription>
                </DialogHeader>
                <DialogFooter className="gap-2">
                  <Button variant="outline" onClick={() => setDeleteDialogOpen(false)}>
                    Cancel
                  </Button>
                  <Button
                    variant="destructive"
                    onClick={handleDelete}
                    disabled={deleteMutation.isPending}
                  >
                    {deleteMutation.isPending && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                    Delete
                  </Button>
                </DialogFooter>
              </DialogContent>
            </Dialog>
          </div>
        </div>
      </div>

      {isEditing ? (
        /* ============================================================== */
        /* PRESCRIPTION & REPORT EDITOR                                   */
        /* ============================================================== */
        <div className="space-y-6">
          <div className="p-4 rounded-xl border border-primary/25 bg-accent/40 flex flex-col sm:flex-row sm:items-center justify-between gap-4">
            <div>
              <p className="text-xs font-semibold uppercase tracking-wider text-primary">
                Editing Clinical Prescription
              </p>
              <p className="text-xs text-muted-foreground mt-0.5">
                Adjust diagnosis, vitals, tablet dosage/frequency, or bilingual instructions.
              </p>
            </div>
            <div className="flex items-center gap-2.5">
              <Button variant="outline" size="sm" onClick={() => setIsEditing(false)}>
                Cancel
              </Button>
              <Button
                variant="default"
                size="sm"
                onClick={handleSaveReport}
                disabled={updateMutation.isPending}
                className="font-semibold"
              >
                {updateMutation.isPending ? (
                  <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Save className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
                )}
                Save &amp; Update Rx
              </Button>
            </div>
          </div>

          {/* Assessment */}
          <Card className="p-6 space-y-4">
            <div className="flex items-center gap-2 border-b border-border pb-3">
              <Stethoscope className="h-4 w-4 text-primary" aria-hidden="true" />
              <h2 className="text-sm font-bold text-foreground">
                Assessment &amp; Vitals
              </h2>
            </div>

            <div className="grid gap-4 md:grid-cols-3">
              <div className="md:col-span-2 space-y-1.5">
                <label className="text-xs font-semibold text-muted-foreground">
                  Provisional Diagnosis
                </label>
                <Input
                  value={formData.diagnosis || ""}
                  onChange={(e) => setFormData({ ...formData, diagnosis: e.target.value })}
                  placeholder="Enter clinical diagnosis"
                />
              </div>
              <div className="space-y-1.5">
                <label className="text-xs font-semibold text-muted-foreground">
                  ICD-10 Code
                </label>
                <Input
                  value={formData.icd_code || ""}
                  onChange={(e) => setFormData({ ...formData, icd_code: e.target.value })}
                  placeholder="e.g. J06.9"
                  className="font-mono"
                />
              </div>
            </div>

            <div className="space-y-1.5">
              <label className="text-xs font-semibold text-muted-foreground">
                Recorded Vitals
              </label>
              <Input
                value={formData.vitals || ""}
                onChange={(e) => setFormData({ ...formData, vitals: e.target.value })}
                placeholder="BP: 120/80 • Pulse: 74 bpm • SpO2: 99% • Temp: 98.4°F"
                className="font-mono text-xs"
              />
            </div>

            <div className="space-y-1.5">
              <label className="text-xs font-semibold text-muted-foreground">
                Clinical Notes &amp; Findings
              </label>
              <textarea
                value={formData.clinical_notes || ""}
                onChange={(e) => setFormData({ ...formData, clinical_notes: e.target.value })}
                rows={3}
                className="w-full p-3 rounded-lg bg-background border border-input text-sm leading-relaxed text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              />
            </div>
          </Card>

          {/* Medications */}
          <Card className="p-6 space-y-5">
            <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 border-b border-border pb-3">
              <div className="flex items-center gap-2">
                <Pill className="h-4 w-4 text-primary" aria-hidden="true" />
                <h2 className="text-sm font-bold text-foreground">
                  Medications (Rx)
                </h2>
                <Badge variant="outline" className="font-mono text-xs tabular-nums">
                  {(formData.medications || []).length}
                </Badge>
              </div>
              <Button size="sm" variant="outline" onClick={handleAddMedication}>
                <Plus className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
                Add Medication
              </Button>
            </div>

            {/* Doctor-triggered OPD Preset Bar */}
            <div className="p-4 rounded-lg bg-muted/40 border border-border space-y-3">
              <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                <span className="text-xs font-semibold text-muted-foreground">
                  Quick Clinic Presets (click to add)
                </span>
                <div className="relative w-full sm:w-56">
                  <Search className="absolute left-2.5 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-muted-foreground" aria-hidden="true" />
                  <Input
                    value={presetSearch}
                    onChange={(e) => setPresetSearch(e.target.value)}
                    placeholder="Filter presets..."
                    className="pl-8 h-8 text-xs bg-card"
                  />
                </div>
              </div>

              <div className="flex flex-wrap gap-1.5">
                {PRESET_CATEGORIES.map((cat) => (
                  <button
                    key={cat}
                    type="button"
                    onClick={() => setSelectedCategory(cat)}
                    className={cn(
                      "px-2.5 py-1 rounded-md text-xs font-medium transition-colors",
                      selectedCategory === cat
                        ? "bg-primary text-primary-foreground"
                        : "bg-card border border-border text-muted-foreground hover:text-foreground"
                    )}
                  >
                    {cat}
                  </button>
                ))}
              </div>

              <div className="flex flex-wrap gap-2">
                {filteredPresets.map((preset, idx) => (
                  <button
                    key={idx}
                    type="button"
                    onClick={() => handleAddPreset(preset)}
                    className="text-xs px-2.5 py-1.5 rounded-md border border-border bg-card hover:border-primary/50 hover:bg-accent/40 text-foreground font-medium transition-colors"
                  >
                    {preset.chipLabel}{" "}
                    <span className="text-[10px] text-muted-foreground font-mono">
                      ({preset.frequency.split(" ")[0]})
                    </span>
                  </button>
                ))}
              </div>
            </div>

            {/* Medication Rows */}
            <div className="space-y-4">
              {(formData.medications || []).length === 0 ? (
                <div className="p-8 text-center rounded-lg border border-dashed border-border space-y-3">
                  <Pill className="h-7 w-7 text-muted-foreground mx-auto opacity-45" aria-hidden="true" />
                  <p className="text-sm font-medium text-foreground">
                    No medications currently listed
                  </p>
                  <p className="text-xs text-muted-foreground">
                    Click a clinic preset above or add a custom medication below.
                  </p>
                  <Button size="sm" variant="default" onClick={handleAddMedication}>
                    <Plus className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
                    Add Medication
                  </Button>
                </div>
              ) : (
                (formData.medications || []).map((med, idx) => (
                  <div
                    key={med.id || idx}
                    className="p-4 rounded-lg border border-border bg-background space-y-3"
                  >
                    <div className="flex items-center justify-between gap-2 flex-wrap">
                      <div className="flex items-center gap-2 flex-wrap">
                        <span className="font-mono text-xs font-bold text-primary">
                          #{idx + 1}
                        </span>
                        <span className="text-xs font-semibold text-foreground">
                          {med.name || "New Medication"}
                        </span>
                        {(() => {
                          const slots = resolveMedicationSlots(med);
                          return (
                            <span className="inline-flex items-center gap-1 ml-1" title="Morning / Afternoon / Evening / Night">
                              {(
                                [
                                  ["M", "Morning", slots.morning],
                                  ["A", "Afternoon", slots.afternoon],
                                  ["E", "Evening", slots.evening],
                                  ["N", "At Night", slots.night],
                                ] as const
                              ).map(([code, title, active]) => (
                                <span
                                  key={code}
                                  title={title}
                                  className={cn(
                                    "px-1.5 py-0.5 rounded font-mono text-[10px] font-bold border",
                                    active
                                      ? "bg-primary text-primary-foreground border-primary"
                                      : "bg-muted/40 text-muted-foreground border-border"
                                  )}
                                >
                                  {code}
                                </span>
                              ))}
                              {slots.night && (
                                <span className="px-1.5 py-0.5 rounded bg-primary/10 text-primary text-[10px] font-semibold">
                                  Night Box
                                </span>
                              )}
                            </span>
                          );
                        })()}
                      </div>

                      <div className="flex items-center gap-1">
                        <Button
                          size="iconSm"
                          variant="ghost"
                          disabled={idx === 0}
                          onClick={() => handleMoveMedication(idx, "up")}
                          aria-label="Move up"
                        >
                          <ChevronUp className="h-4 w-4" aria-hidden="true" />
                        </Button>
                        <Button
                          size="iconSm"
                          variant="ghost"
                          disabled={idx === (formData.medications || []).length - 1}
                          onClick={() => handleMoveMedication(idx, "down")}
                          aria-label="Move down"
                        >
                          <ChevronDown className="h-4 w-4" aria-hidden="true" />
                        </Button>
                        <Button
                          size="iconSm"
                          variant="ghost"
                          onClick={() => handleDuplicateMedication(idx)}
                          aria-label="Duplicate"
                        >
                          <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                        </Button>
                        <Button
                          size="iconSm"
                          variant="ghost"
                          onClick={() => handleRemoveMedication(idx)}
                          className="text-destructive hover:bg-destructive/10"
                          aria-label="Remove medication"
                        >
                          <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                        </Button>
                      </div>
                    </div>

                    <div className="grid gap-3 sm:grid-cols-2 md:grid-cols-3">
                      <div className="space-y-1">
                        <span className="text-[11px] font-medium text-muted-foreground">Medicine Name &amp; Strength</span>
                        <Input
                          value={med.name}
                          onChange={(e) => handleUpdateMedication(idx, "name", e.target.value)}
                          placeholder="e.g. Tab. Paracetamol 500mg"
                          className="h-9 text-xs font-semibold"
                        />
                      </div>
                      <div className="space-y-1">
                        <span className="text-[11px] font-medium text-muted-foreground">Generic Composition</span>
                        <Input
                          value={med.generic || ""}
                          onChange={(e) => handleUpdateMedication(idx, "generic", e.target.value)}
                          placeholder="Generic molecule"
                          className="h-9 text-xs"
                        />
                      </div>
                      <div className="space-y-1">
                        <span className="text-[11px] font-medium text-muted-foreground">Dose</span>
                        <Input
                          value={med.dosage || ""}
                          onChange={(e) => handleUpdateMedication(idx, "dosage", e.target.value)}
                          placeholder="1 Tablet"
                          className="h-9 text-xs"
                        />
                      </div>
                      <div className="space-y-1">
                        <span className="text-[11px] font-medium text-muted-foreground">Frequency</span>
                        <Input
                          value={med.frequency || ""}
                          onChange={(e) => handleUpdateMedication(idx, "frequency", e.target.value)}
                          placeholder="BD [ 1 - 0 - 1 ]"
                          className="h-9 text-xs font-mono"
                        />
                      </div>
                      <div className="space-y-1">
                        <span className="text-[11px] font-medium text-muted-foreground">Meal Timing</span>
                        <Input
                          value={med.timing || ""}
                          onChange={(e) => handleUpdateMedication(idx, "timing", e.target.value)}
                          placeholder="After Meals"
                          className="h-9 text-xs"
                        />
                      </div>
                      <div className="space-y-1">
                        <span className="text-[11px] font-medium text-muted-foreground">Duration</span>
                        <Input
                          value={med.duration || ""}
                          onChange={(e) => handleUpdateMedication(idx, "duration", e.target.value)}
                          placeholder="5 Days"
                          className="h-9 text-xs"
                        />
                      </div>
                    </div>

                    <div className="grid gap-3 sm:grid-cols-2">
                      <div className="space-y-1">
                        <span className="text-[11px] font-medium text-muted-foreground">Hindi Name</span>
                        <Input
                          value={med.hindi_name || ""}
                          onChange={(e) => handleUpdateMedication(idx, "hindi_name", e.target.value)}
                          className="h-8 text-xs"
                        />
                      </div>
                      <div className="space-y-1">
                        <span className="text-[11px] font-medium text-muted-foreground">Hindi Instruction</span>
                        <Input
                          value={med.timing_hindi || med.instructions_hindi || ""}
                          onChange={(e) => handleUpdateMedication(idx, "timing_hindi", e.target.value)}
                          className="h-8 text-xs"
                        />
                      </div>
                    </div>

                    {/* Quick Pill Selectors */}
                    <div className="pt-2 border-t border-border space-y-1.5 text-[11px]">
                      <div className="flex flex-wrap items-center gap-1">
                        <span className="text-muted-foreground font-medium mr-1">Dose:</span>
                        {DOSAGE_PILLS.map((d) => (
                          <button
                            key={d}
                            type="button"
                            onClick={() => handleUpdateMedication(idx, "dosage", d)}
                            className={cn(
                              "px-2 py-0.5 rounded border text-[10px]",
                              med.dosage === d
                                ? "bg-primary text-primary-foreground border-primary font-semibold"
                                : "border-border text-muted-foreground hover:bg-muted"
                            )}
                          >
                            {d}
                          </button>
                        ))}
                      </div>
                      <div className="flex flex-wrap items-center gap-1">
                        <span className="text-muted-foreground font-medium mr-1">Freq:</span>
                        {FREQUENCY_PILLS.map((f) => (
                          <button
                            key={f.code}
                            type="button"
                            onClick={() => {
                              handleUpdateMedication(idx, "frequency", f.code);
                              handleUpdateMedication(idx, "times_per_day", f.times);
                            }}
                            className={cn(
                              "px-2 py-0.5 rounded border font-mono text-[10px]",
                              med.frequency === f.code
                                ? "bg-primary text-primary-foreground border-primary font-semibold"
                                : "border-border text-muted-foreground hover:bg-muted"
                            )}
                          >
                            {f.label}
                          </button>
                        ))}
                      </div>
                      <div className="flex flex-wrap items-center gap-1">
                        <span className="text-muted-foreground font-medium mr-1">Timing:</span>
                        {TIMING_PILLS.map((t) => (
                          <button
                            key={t.label}
                            type="button"
                            onClick={() => {
                              handleUpdateMedication(idx, "timing", t.label);
                              handleUpdateMedication(idx, "timing_hindi", t.hindi);
                            }}
                            className={cn(
                              "px-2 py-0.5 rounded border text-[10px]",
                              med.timing === t.label
                                ? "bg-primary text-primary-foreground border-primary font-semibold"
                                : "border-border text-muted-foreground hover:bg-muted"
                            )}
                          >
                            {t.label}
                          </button>
                        ))}
                      </div>
                      <div className="flex flex-wrap items-center gap-1">
                        <span className="text-muted-foreground font-medium mr-1">Duration:</span>
                        {DURATION_PILLS.map((d) => (
                          <button
                            key={d}
                            type="button"
                            onClick={() => handleUpdateMedication(idx, "duration", d)}
                            className={cn(
                              "px-2 py-0.5 rounded border text-[10px]",
                              med.duration === d
                                ? "bg-primary text-primary-foreground border-primary font-semibold"
                                : "border-border text-muted-foreground hover:bg-muted"
                            )}
                          >
                            {d}
                          </button>
                        ))}
                      </div>
                    </div>
                  </div>
                ))
              )}
            </div>

            {(formData.medications || []).length > 0 && (
              <div className="pt-2 border-t border-border/70">
                <p className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground mb-2">
                  Live Daily Schedule Boxes (Morning / Afternoon / Evening / At Night)
                </p>
                <div className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
                  {(
                    [
                      ["morning", "Morning"],
                      ["afternoon", "Afternoon"],
                      ["evening", "Evening"],
                      ["night", "At Night"],
                    ] as const
                  ).map(([slotKey, slotTitle]) => {
                    const slotMeds = (formData.medications || []).filter((m) => resolveMedicationSlots(m)[slotKey]);
                    return (
                      <div
                        key={slotKey}
                        className={cn(
                          "rounded-lg border p-2.5 text-xs space-y-1.5",
                          slotKey === "night" && slotMeds.length > 0
                            ? "border-primary bg-primary/5"
                            : "border-border bg-background/70"
                        )}
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-bold text-foreground">{slotTitle}</span>
                          <span className="font-mono text-[10px] px-1.5 py-0.5 rounded bg-muted text-muted-foreground">
                            {slotMeds.length}
                          </span>
                        </div>
                        {slotMeds.length > 0 ? (
                          <ul className="space-y-1">
                            {slotMeds.map((sm, sIdx) => (
                              <li key={sm.id || sIdx} className="text-[11px] leading-snug">
                                <span className="font-semibold text-foreground">{sm.name || "Medication"}</span>
                                {sm.dosage ? <span className="text-muted-foreground"> • {sm.dosage}</span> : null}
                                {sm.timing ? <span className="text-primary block text-[10px]">{sm.timing}</span> : null}
                              </li>
                            ))}
                          </ul>
                        ) : (
                          <p className="text-[11px] italic text-muted-foreground">No tablet scheduled</p>
                        )}
                      </div>
                    );
                  })}
                </div>
              </div>
            )}
          </Card>

          {/* Investigations, Follow-up, Diet, Care */}
          <div className="grid gap-5 md:grid-cols-2">
            <Card className="p-5 space-y-2.5">
              <h3 className="text-sm font-bold text-foreground">Advised Investigations</h3>
              <textarea
                value={formData.investigations || ""}
                onChange={(e) => setFormData({ ...formData, investigations: e.target.value })}
                rows={3}
                className="w-full p-3 rounded-lg bg-background border border-input text-xs leading-relaxed"
              />
            </Card>
            <Card className="p-5 space-y-2.5">
              <h3 className="text-sm font-bold text-foreground">Follow-Up Advice</h3>
              <textarea
                value={formData.follow_up || ""}
                onChange={(e) => setFormData({ ...formData, follow_up: e.target.value })}
                rows={3}
                className="w-full p-3 rounded-lg bg-background border border-input text-xs leading-relaxed"
              />
            </Card>
            <Card className="p-5 space-y-2.5">
              <h3 className="text-sm font-bold text-foreground flex items-center gap-1.5">
                <Apple className="h-4 w-4 text-primary" aria-hidden="true" />
                Dietary Advice
              </h3>
              <textarea
                value={formData.dietary_advice || ""}
                onChange={(e) => setFormData({ ...formData, dietary_advice: e.target.value })}
                rows={4}
                className="w-full p-3 rounded-lg bg-background border border-input text-xs leading-relaxed"
              />
            </Card>
            <Card className="p-5 space-y-2.5">
              <h3 className="text-sm font-bold text-foreground flex items-center gap-1.5">
                <ShieldCheck className="h-4 w-4 text-primary" aria-hidden="true" />
                Home Care Instructions
              </h3>
              <textarea
                value={formData.care_instructions || ""}
                onChange={(e) => setFormData({ ...formData, care_instructions: e.target.value })}
                rows={4}
                className="w-full p-3 rounded-lg bg-background border border-input text-xs leading-relaxed"
              />
            </Card>
          </div>

          <Card className="p-5 border-[#FECDCA] bg-[#FEF3F2] dark:border-red-900/60 dark:bg-red-950/30 space-y-2">
            <h3 className="text-sm font-bold text-[#B42318] dark:text-red-300 flex items-center gap-1.5">
              <AlertTriangle className="h-4 w-4" aria-hidden="true" />
              Emergency Warning Signs (Red Flags)
            </h3>
            <textarea
              value={formData.red_flags || ""}
              onChange={(e) => setFormData({ ...formData, red_flags: e.target.value })}
              rows={2}
              className="w-full p-3 rounded-lg bg-card border border-[#FECDCA] text-xs leading-relaxed text-foreground"
            />
          </Card>

          <div className="flex justify-end gap-3">
            <Button variant="outline" onClick={() => setIsEditing(false)}>
              Cancel
            </Button>
            <Button onClick={handleSaveReport} disabled={updateMutation.isPending} className="font-semibold px-6">
              {updateMutation.isPending ? (
                <Loader2 className="mr-2 h-4 w-4 animate-spin" />
              ) : (
                <Save className="mr-2 h-4 w-4" aria-hidden="true" />
              )}
              Save &amp; Update Report
            </Button>
          </div>
        </div>
      ) : (
        /* ============================================================== */
        /* OFFICIAL LETTERHEAD PREVIEW                                    */
        /* ============================================================== */
        <div className="space-y-5">
          <div className="grid gap-4 md:grid-cols-3">
            <Card className="p-4 flex items-center justify-between gap-3">
              <div className="flex items-center gap-3 min-w-0">
                <Calendar className="h-4 w-4 text-primary shrink-0" aria-hidden="true" />
                <div className="min-w-0">
                  <p className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                    Consultation
                  </p>
                  <p className="text-xs font-semibold text-foreground tabular-nums truncate">
                    {formatDateTime(report.created_at)}
                  </p>
                </div>
              </div>
              {report.patient_id && (
                <Button variant="ghost" size="sm" asChild className="text-xs shrink-0">
                  <Link href={`/recording?patient=${report.patient_id}&visit=${report.visit_id}`}>
                    Visit Notes
                  </Link>
                </Button>
              )}
            </Card>
            <Card className="p-4 flex items-center justify-between gap-3">
              <div className="flex items-center gap-3 min-w-0">
                <FileText className="h-4 w-4 text-primary shrink-0" aria-hidden="true" />
                <div className="min-w-0">
                  <p className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                    Patient Chart
                  </p>
                  <p className="text-xs font-semibold text-foreground truncate">
                    {report.patient_name || reportTypeLabels[report.report_type] || report.report_type}
                  </p>
                </div>
              </div>
              {report.patient_id && (
                <Button variant="ghost" size="sm" asChild className="text-xs shrink-0">
                  <Link href={`/patients/${report.patient_id}`}>Chart</Link>
                </Button>
              )}
            </Card>
            <Card className="p-4 flex items-center justify-between gap-3">
              <div className="flex items-center gap-3">
                <ShieldCheck className="h-4 w-4 text-primary shrink-0" aria-hidden="true" />
                <div>
                  <p className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                    Verification Gateway
                  </p>
                  <p className="text-xs font-semibold text-foreground">Public QR Record</p>
                </div>
              </div>
              <Button variant="ghost" size="sm" asChild className="text-xs">
                <Link href={`/verify/${report.report_number}`}>
                  Verify <ExternalLink className="ml-1 h-3 w-3" aria-hidden="true" />
                </Link>
              </Button>
            </Card>
          </div>

          <Card className="overflow-hidden">
            <div className="flex flex-wrap items-center justify-between p-4 border-b border-border bg-muted/40 gap-2">
              <span className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
                Clinical Letterhead Preview
              </span>
              <div className="flex flex-wrap items-center gap-2">
                <Button variant="outline" size="sm" onClick={handlePrint} className="text-xs">
                  <Printer className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
                  Print
                </Button>
                <Button
                  variant="default"
                  size="sm"
                  onClick={() => setIsEditing(true)}
                  className="text-xs font-semibold"
                >
                  <Edit3 className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
                  Edit Prescription
                </Button>
              </div>
            </div>

            <CardContent className="p-0">
              {previewLoading ? (
                <div className="flex flex-col items-center justify-center py-20 space-y-3">
                  <Loader2 className="h-7 w-7 text-primary animate-spin" />
                  <p className="text-xs text-muted-foreground font-medium">
                    Rendering clinic letterhead...
                  </p>
                </div>
              ) : previewHtml ? (
                <div className="bg-[#EDEAE1] dark:bg-muted/30 p-2 sm:p-5">
                  <iframe
                    id="prescription-preview-iframe"
                    srcDoc={previewHtml}
                    style={{ height: `${iframeHeight}px` }}
                    onLoad={(e) => {
                      try {
                        const doc = e.currentTarget.contentDocument;
                        const h = doc?.documentElement?.scrollHeight || doc?.body?.scrollHeight;
                        if (h && h > 200) {
                          setIframeHeight(Math.max(520, h + 28));
                        }
                      } catch {
                        // keep fallback height
                      }
                    }}
                    className="w-full min-h-[520px] border-0 rounded-md"
                    title="Prescription Document Preview"
                  />
                </div>
              ) : (
                <div className="p-16 text-center space-y-3">
                  <FileText className="h-10 w-10 text-muted-foreground mx-auto opacity-45" aria-hidden="true" />
                  <p className="font-semibold text-sm text-foreground">Preview unavailable</p>
                  <Button
                    onClick={() =>
                      downloadMutation.mutate({ id: reportId, reportNumber: report.report_number })
                    }
                    variant="default"
                  >
                    <Download className="mr-2 h-4 w-4" aria-hidden="true" />
                    Download PDF
                  </Button>
                </div>
              )}
            </CardContent>
          </Card>
        </div>
      )}
    </div>
  );
}
