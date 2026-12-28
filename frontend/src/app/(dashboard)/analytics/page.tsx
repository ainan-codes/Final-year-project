"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { analyticsApi } from "@/lib/api";
import { queryKeys } from "@/lib/queryClient";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { LoadError } from "@/components/ui/list-navigation";
import { Skeleton } from "@/components/ui/skeleton";
import {
  BarChart3,
  Languages,
  Users,
  FileText,
  Activity,
  Stethoscope,
  Table,
} from "lucide-react";

const LANGUAGE_SWATCHES = [
  "bg-[#1C4E41] dark:bg-[#6EB69E]",
  "bg-[#3B6E5F] dark:bg-[#50927D]",
  "bg-[#698F82] dark:bg-[#3A6D5C]",
  "bg-[#99B2A9] dark:bg-[#2E5548]",
  "bg-[#C9D2CE] dark:bg-[#234036]",
];

const LANGUAGE_NAMES: Record<string, string> = {
  en: "English",
  hi: "Hindi",
  hinglish: "Hinglish",
  auto: "Auto-Detect",
  mr: "Marathi",
  ta: "Tamil",
  te: "Telugu",
  bn: "Bengali",
  gu: "Gujarati",
  kn: "Kannada",
  ml: "Malayalam",
  pa: "Punjabi",
  ur: "Urdu",
};

export default function AnalyticsPage() {
  const [timeRange, setTimeRange] = useState<"7d" | "30d" | "90d" | "all">("30d");
  const [showDataTable, setShowDataTable] = useState(false);

  const { data: summary, isLoading, isError, refetch } = useQuery({
    queryKey: queryKeys.analytics.summary(timeRange),
    queryFn: () => analyticsApi.getSummary(timeRange),
    retry: false,
  });

  const daily = summary?.visits_by_day || [];
  const maxDailyCount = Math.max(1, ...daily.map((d) => Math.max(d.visits, d.reports || 0)));

  const rawLanguages = summary?.language_distribution || [];
  const totalLangCount = Math.max(
    1,
    rawLanguages.reduce((sum, item) => sum + (item.count || 0), 0)
  );
  const languages = rawLanguages.map((item) => ({
    language: LANGUAGE_NAMES[item.language] || item.language,
    count: item.count,
    percentage: item.percentage ?? Math.round((item.count / totalLangCount) * 100),
  }));

  const rawDiagnoses = summary?.top_diagnoses || [];
  const maxDiagCount = Math.max(1, ...rawDiagnoses.map((d) => d.count || 0));
  const totalDiagCount = Math.max(
    1,
    rawDiagnoses.reduce((sum, d) => sum + (d.count || 0), 0)
  );
  const topDiagnoses = rawDiagnoses.map((d) => ({
    diagnosis: d.diagnosis,
    count: d.count,
    percentage: d.percentage ?? Math.round((d.count / totalDiagCount) * 100),
    barPercent: Math.round((d.count / maxDiagCount) * 100),
  }));

  const topMedications = summary?.top_medications || [];
  const maxMedCount = Math.max(1, ...topMedications.map((m) => m.count || 0));

  if (isError) return <LoadError label="practice metrics" retry={refetch} />;

  return (
    <div className="space-y-6 pb-16" role="region" aria-label="Practice Metrics">
      {/* Header */}
      <div className="p-6 rounded-xl bg-card border border-border shadow-paper flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <p className="text-xs font-semibold uppercase tracking-wider text-primary">
            Clinic Activity
          </p>
          <h1 className="text-2xl font-bold tracking-tight text-foreground mt-0.5">
            Practice Metrics
          </h1>
          <p className="text-sm text-muted-foreground mt-0.5">
            Recorded consultations, patient volume, and language breakdown from your clinic database
          </p>
        </div>

        <div className="flex items-center gap-1.5 bg-muted/60 p-1 rounded-lg border border-border">
          {(["7d", "30d", "90d", "all"] as const).map((range) => (
            <button
              key={range}
              type="button"
              onClick={() => setTimeRange(range)}
              className={`px-3 py-1.5 rounded-md text-xs font-semibold transition-colors ${
                timeRange === range
                  ? "bg-primary text-primary-foreground"
                  : "text-muted-foreground hover:text-foreground"
              }`}
            >
              {range === "7d"
                ? "7 Days"
                : range === "30d"
                ? "30 Days"
                : range === "90d"
                ? "90 Days"
                : "All Time"}
            </button>
          ))}
        </div>
      </div>

      {/* KPI Row */}
      {isLoading ? (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {[...Array(4)].map((_, i) => (
            <Skeleton key={i} className="h-28 rounded-xl" />
          ))}
        </div>
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <Card className="p-5">
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
                Registered Patients
              </span>
              <Users className="h-4 w-4 text-primary" aria-hidden="true" />
            </div>
            <p className="text-3xl font-bold font-mono tabular-nums text-foreground mt-2">
              {summary?.total_patients ?? 0}
            </p>
            <p className="text-xs text-muted-foreground mt-1 tabular-nums">
              {summary?.active_patients ?? summary?.total_patients ?? 0} active charts
            </p>
          </Card>

          <Card className="p-5">
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
                Consultations
              </span>
              <Stethoscope className="h-4 w-4 text-primary" aria-hidden="true" />
            </div>
            <p className="text-3xl font-bold font-mono tabular-nums text-foreground mt-2">
              {summary?.period_visits ?? 0}
            </p>
            <p className="text-xs text-muted-foreground mt-1 tabular-nums">
              {summary?.today_visits ?? 0} today • {summary?.completed_visits ?? 0} completed
            </p>
          </Card>

          <Card className="p-5">
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
                Reports Issued
              </span>
              <FileText className="h-4 w-4 text-primary" aria-hidden="true" />
            </div>
            <p className="text-3xl font-bold font-mono tabular-nums text-foreground mt-2">
              {summary?.total_reports ?? 0}
            </p>
            <p className="text-xs text-muted-foreground mt-1 tabular-nums">
              {summary?.signed_reports ?? 0} digitally signed
            </p>
          </Card>

          <Card className="p-5">
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
                Avg Recording
              </span>
              <Activity className="h-4 w-4 text-primary" aria-hidden="true" />
            </div>
            <p className="text-3xl font-bold font-mono tabular-nums text-foreground mt-2">
              {summary?.avg_consultation_minutes ?? 0}m
            </p>
            <p className="text-xs text-muted-foreground mt-1 tabular-nums">
              Across {summary?.total_recordings ?? 0} audio recordings
            </p>
          </Card>
        </div>
      )}

      {/* Charts */}
      <div className="grid gap-6 lg:grid-cols-12">
        {/* Daily Volume */}
        <Card className="lg:col-span-7 p-6 space-y-5">
          <div className="flex items-center justify-between gap-3">
            <div>
              <div className="flex items-center gap-2">
                <BarChart3 className="h-4 w-4 text-primary" aria-hidden="true" />
                <h2 className="text-base font-bold text-foreground">
                  Consultation Volume
                </h2>
              </div>
              <p className="text-xs text-muted-foreground mt-0.5">
                Patient visits recorded over the selected window
              </p>
            </div>

            <Button
              variant="outline"
              size="sm"
              onClick={() => setShowDataTable(!showDataTable)}
              className="text-xs"
            >
              <Table className="h-3.5 w-3.5 mr-1.5" aria-hidden="true" />
              {showDataTable ? "Hide Table" : "Data Table"}
            </Button>
          </div>

          {daily.length === 0 ? (
            <div className="h-52 flex items-center justify-center rounded-lg border border-dashed border-border text-xs text-muted-foreground">
              No consultation activity logged in this time range yet.
            </div>
          ) : (
            <div className="h-56 flex items-end justify-between gap-2 pt-6 pb-2 px-3 bg-muted/30 rounded-lg border border-border">
              {daily.map((d, i) => {
                const heightPercent = Math.max(4, Math.round((d.visits / maxDailyCount) * 100));
                const shortLabel = d.date.slice(5);
                return (
                  <div
                    key={i}
                    className="flex-1 flex flex-col items-center gap-1.5 h-full justify-end group"
                    title={`${d.date}: ${d.visits} visits, ${d.reports || 0} reports`}
                  >
                    <span className="text-[11px] font-mono font-semibold text-foreground tabular-nums">
                      {d.visits}
                    </span>
                    <div
                      className="w-full max-w-[34px] rounded-t-md bg-primary transition-all duration-150 group-hover:bg-primary/85"
                      style={{ height: `${heightPercent}%` }}
                    />
                    <span className="text-[11px] font-mono text-muted-foreground truncate max-w-full">
                      {shortLabel}
                    </span>
                  </div>
                );
              })}
            </div>
          )}

          {showDataTable && daily.length > 0 && (
            <div className="overflow-x-auto border border-border rounded-lg">
              <table className="w-full text-left text-xs font-mono">
                <thead className="bg-muted/50 text-muted-foreground uppercase text-[10px]">
                  <tr>
                    <th className="py-2 px-3">Date</th>
                    <th className="py-2 px-3">Consultations</th>
                    <th className="py-2 px-3">Reports</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {daily.map((row, i) => (
                    <tr key={i}>
                      <td className="py-2 px-3 font-semibold">{row.date}</td>
                      <td className="py-2 px-3 tabular-nums">{row.visits}</td>
                      <td className="py-2 px-3 tabular-nums">{row.reports || 0}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>

        {/* Language Breakdown */}
        <Card className="lg:col-span-5 p-6 space-y-5">
          <div>
            <div className="flex items-center gap-2">
              <Languages className="h-4 w-4 text-primary" aria-hidden="true" />
              <h2 className="text-base font-bold text-foreground">
                Consultation Languages
              </h2>
            </div>
            <p className="text-xs text-muted-foreground mt-0.5">
              Distribution of speech languages used across recordings
            </p>
          </div>

          {languages.length === 0 ? (
            <div className="h-44 flex items-center justify-center rounded-lg border border-dashed border-border text-xs text-muted-foreground">
              Recordings will appear here once sessions are saved.
            </div>
          ) : (
            <div className="space-y-4">
              <div className="h-5 w-full rounded-md overflow-hidden flex bg-muted border border-border">
                {languages.map((l, i) => (
                  <div
                    key={i}
                    className={LANGUAGE_SWATCHES[i % LANGUAGE_SWATCHES.length]}
                    style={{ width: `${Math.min(100, Math.max(0, l.percentage))}%` }}
                    title={`${l.language}: ${l.percentage}% (${l.count})`}
                  />
                ))}
              </div>

              <div className="space-y-2.5">
                {languages.map((l, i) => (
                  <div key={i} className="flex items-center justify-between text-xs">
                    <div className="flex items-center gap-2">
                      <span
                        className={`h-3 w-3 rounded-sm ${
                          LANGUAGE_SWATCHES[i % LANGUAGE_SWATCHES.length]
                        }`}
                        aria-hidden="true"
                      />
                      <span className="font-medium text-foreground capitalize">{l.language}</span>
                    </div>
                    <div className="flex items-center gap-2 font-mono tabular-nums">
                      <span className="text-muted-foreground">{l.count}</span>
                      <span className="font-semibold text-foreground">{l.percentage}%</span>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}
        </Card>
      </div>

      {/* Top Diagnoses & Medications */}
      <div className="grid gap-6 lg:grid-cols-2">
        <Card className="p-6 space-y-4">
          <div>
            <h2 className="text-base font-bold text-foreground">Recorded Diagnoses</h2>
            <p className="text-xs text-muted-foreground mt-0.5">
              Most frequent provisional diagnoses from saved visits
            </p>
          </div>

          {topDiagnoses.length === 0 ? (
            <p className="text-xs text-muted-foreground py-4">
              No diagnoses recorded yet. Complete a consultation and save a visit note to populate metrics.
            </p>
          ) : (
            <div className="space-y-3">
              {topDiagnoses.map((item, idx) => (
                <div key={idx} className="space-y-1">
                  <div className="flex justify-between items-center text-xs">
                    <span className="font-semibold text-foreground">{item.diagnosis}</span>
                    <span className="font-mono tabular-nums text-muted-foreground">
                      <strong className="text-foreground">{item.count}</strong> ({item.percentage}%)
                    </span>
                  </div>
                  <div
                    className="h-2.5 w-full rounded-full bg-muted overflow-hidden"
                    role="progressbar"
                    aria-valuenow={Math.min(100, item.barPercent)}
                    aria-valuemin={0}
                    aria-valuemax={100}
                  >
                    <div
                      className="h-full rounded-full bg-primary transition-all duration-200"
                      style={{ width: `${Math.min(100, Math.max(4, item.barPercent))}%` }}
                    />
                  </div>
                </div>
              ))}
            </div>
          )}
        </Card>

        <Card className="p-6 space-y-4">
          <div>
            <h2 className="text-base font-bold text-foreground">Frequently Prescribed Medications</h2>
            <p className="text-xs text-muted-foreground mt-0.5">
              Most commonly prescribed drugs across finalized prescriptions
            </p>
          </div>

          {topMedications.length === 0 ? (
            <p className="text-xs text-muted-foreground py-4">
              No prescriptions logged yet. Save or finalize a prescription to view frequency metrics.
            </p>
          ) : (
            <div className="space-y-3">
              {topMedications.map((med, idx) => {
                const barWidth = Math.round((med.count / maxMedCount) * 100);
                return (
                  <div key={idx} className="space-y-1">
                    <div className="flex justify-between items-center text-xs">
                      <span className="font-semibold text-foreground">{med.name}</span>
                      <span className="font-mono tabular-nums font-semibold text-foreground">
                        {med.count} Rx
                      </span>
                    </div>
                    <div className="h-2.5 w-full rounded-full bg-muted overflow-hidden">
                      <div
                        className="h-full rounded-full bg-primary/80 transition-all duration-200"
                        style={{ width: `${Math.min(100, Math.max(6, barWidth))}%` }}
                      />
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </Card>
      </div>
    </div>
  );
}
