"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { useAuthStore } from "@/stores/authStore";
import { usePatients } from "@/hooks/usePatients";
import { useReports } from "@/hooks/useReports";
import { LoadError } from "@/components/ui/list-navigation";
import { visitsApi, analyticsApi } from "@/lib/api";
import { queryKeys } from "@/lib/queryClient";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Users,
  Mic,
  FileText,
  Stethoscope,
  UserPlus,
  ArrowRight,
  Calendar,
  Eye,
  AlertTriangle,
  ClipboardList,
} from "lucide-react";
import { formatDate, getInitials, formatPhone, calculateAge } from "@/lib/utils";

interface MetricCardProps {
  title: string;
  value: string | number;
  icon: React.ComponentType<{ className?: string }>;
  subtitle: string;
  href: string;
}

function MetricCard({ title, value, icon: Icon, subtitle, href }: MetricCardProps) {
  return (
    <Link href={href} className="block rounded-lg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
      <Card className="p-5 hover:border-primary/40 hover:shadow-card-hover transition-all">
        <div className="flex items-start justify-between gap-3">
          <div className="space-y-1 min-w-0">
            <p className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
              {title}
            </p>
            <p className="text-3xl font-bold text-foreground font-mono tabular-nums">
              {value}
            </p>
            <p className="text-xs text-muted-foreground pt-0.5">{subtitle}</p>
          </div>
          <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-accent text-primary">
            <Icon className="h-5 w-5" aria-hidden="true" />
          </div>
        </div>
      </Card>
    </Link>
  );
}

export default function DashboardPage() {
  const { user } = useAuthStore();
  const { data: patientsData, isLoading: patientsLoading, isError: patientsError, refetch: reloadPatients } = usePatients({ limit: 6 });
  const { data: reportsData, isLoading: reportsLoading, isError: reportsError, refetch: reloadReports } = useReports({ limit: 6 });
  const openParams = { status: "in_progress" as const, limit: 6 };
  const open = useQuery({ queryKey: queryKeys.visits.list(openParams), queryFn: () => visitsApi.list(openParams), staleTime: 0 });
  const { data: summary, isError: summaryError, refetch: reloadSummary } = useQuery({
    queryKey: queryKeys.analytics.summary("7d"),
    queryFn: () => analyticsApi.getSummary("7d"),
    retry: false,
  });

  const totalPatients = summary?.total_patients ?? patientsData?.total ?? "…";
  const totalReports = reportsData?.total ?? "…";
  const totalVisits = summary?.total_visits ?? "…";
  const openVisits = open.data?.total ?? "…";

  const getGreeting = () => {
    const hour = new Date().getHours();
    if (hour < 12) return "Good morning";
    if (hour < 18) return "Good afternoon";
    return "Good evening";
  };

  return (
    <div className="space-y-6 pb-12">
      {/* Clinician Header */}
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-4 p-6 rounded-xl bg-card border border-border shadow-paper">
        <div className="space-y-1">
          <p className="text-xs font-semibold uppercase tracking-wider text-primary">
            Outpatient Desk • {formatDate(new Date())}
          </p>
          <h1 className="text-2xl font-bold tracking-tight text-foreground">
            {getGreeting()}, {user?.name || "Clinician"}
          </h1>
          <p className="text-sm text-muted-foreground">
            {user?.hospital_name ? `${user.hospital_name}` : "OPD Clinic"}
            {user?.qualification ? ` • ${user.qualification}` : ""}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <Button variant="outline" asChild className="h-10">
            <Link href="/patients/new">
              <UserPlus className="mr-2 h-4 w-4" aria-hidden="true" />
              Register Patient
            </Link>
          </Button>
          <Button variant="default" asChild className="h-10 font-semibold">
            <Link href="/recording">
              <Mic className="mr-2 h-4 w-4" aria-hidden="true" />
              Start Consultation
            </Link>
          </Button>
        </div>
      </div>

      {summaryError && <LoadError label="clinic metrics" retry={reloadSummary} />}
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <MetricCard
          title="Registered Patients"
          value={totalPatients}
          subtitle="Active outpatient charts"
          icon={Users}
          href="/patients"
        />
        <MetricCard
          title="Consultations Logged"
          value={totalVisits}
          subtitle="Recorded OPD encounters"
          icon={Stethoscope}
          href="/analytics"
        />
        <MetricCard
          title="Reports & Rx Issued"
          value={totalReports}
          subtitle="Printable clinical documents"
          icon={FileText}
          href="/reports"
        />
        <MetricCard
          title="In-Progress Visits"
          value={openVisits}
          subtitle="Open consultation charts"
          icon={ClipboardList}
          href="#open-visits"
        />
      </div>

      <section id="open-visits" className="space-y-3">
        <h2 className="text-base font-bold">Open consultations</h2>
        {open.isError ? <LoadError label="open consultations" retry={open.refetch} /> : open.isLoading ? <Skeleton className="h-16" /> :
          open.data?.results.length ? <Card className="divide-y">{open.data.results.map(visit => (
            <div key={visit.id} className="flex items-center justify-between gap-3 p-4">
              <div><span className="font-medium">{visit.chief_complaint || visit.visit_number}</span>
                <p className="text-xs text-muted-foreground">{visit.visit_number} · {formatDate(visit.visit_date)}</p></div>
              <Button asChild size="sm" variant="outline"><Link href={`/recording?patient=${visit.patient_id}&visit=${visit.id}`}>Resume visit</Link></Button>
            </div>
          ))}</Card> : <p className="text-sm text-muted-foreground">No visits in progress.</p>}
      </section>

      {/* Main Split Grid: Patients & Recent Reports */}
      <div className="grid gap-6 lg:grid-cols-12">
        {/* Recent Patients */}
        <div className="lg:col-span-7 min-w-0 space-y-3">
          <div className="flex items-center justify-between">
            <div>
              <h2 className="text-base font-bold text-foreground">Recent Patients</h2>
              <p className="text-xs text-muted-foreground">Select a chart to review history or start a visit</p>
            </div>
            <Button variant="ghost" size="sm" asChild className="text-xs font-semibold text-primary">
              <Link href="/patients">
                All Patients
                <ArrowRight className="ml-1 h-3.5 w-3.5" aria-hidden="true" />
              </Link>
            </Button>
          </div>

          {patientsError ? <LoadError label="recent patients" retry={reloadPatients} /> : patientsLoading ? (
            <div className="grid gap-3 sm:grid-cols-2">
              {[...Array(4)].map((_, i) => (
                <Skeleton key={i} className="h-28 rounded-xl" />
              ))}
            </div>
          ) : !patientsData?.results?.length ? (
            <Card className="p-8 text-center border-dashed">
              <Users className="h-8 w-8 text-muted-foreground mx-auto mb-2 opacity-45" aria-hidden="true" />
              <p className="text-sm font-semibold text-foreground">No patient records yet</p>
              <p className="text-xs text-muted-foreground mt-1 mb-4">
                Register a patient to begin charting consultations.
              </p>
              <Button size="sm" asChild>
                <Link href="/patients/new">Register First Patient</Link>
              </Button>
            </Card>
          ) : (
            <div className="grid gap-3 sm:grid-cols-2">
              {patientsData.results.slice(0, 6).map((patient) => {
                const age = patient.date_of_birth ? calculateAge(patient.date_of_birth) : null;
                return (
                  <Card
                    key={patient.id}
                    className="p-4 hover:border-primary/40 flex flex-col justify-between gap-3 min-w-0 overflow-hidden"
                  >
                    <div className="flex items-start justify-between gap-2 min-w-0">
                      <div className="flex items-center gap-3 min-w-0">
                        <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-accent text-primary text-xs font-semibold">
                          {getInitials(`${patient.first_name} ${patient.last_name}`)}
                        </div>
                        <div className="min-w-0">
                          <Link
                            href={`/patients/${patient.id}`}
                            className="font-semibold text-sm text-foreground hover:text-primary truncate block"
                          >
                            {patient.first_name} {patient.last_name}
                          </Link>
                          <p className="text-[11px] font-mono text-muted-foreground tabular-nums truncate">
                            {patient.patient_id}
                            {age !== null ? ` • ${age}y` : ""}
                            {patient.gender ? ` • ${patient.gender[0].toUpperCase()}` : ""}
                          </p>
                        </div>
                      </div>
                      {patient.allergies && patient.allergies.length > 0 && (
                        <Badge variant="destructive" className="text-[10px] shrink-0">
                          <AlertTriangle className="h-3 w-3" aria-hidden="true" />
                          Allergy
                        </Badge>
                      )}
                    </div>

                    <div className="flex flex-wrap items-center justify-between gap-2 pt-2.5 border-t border-border text-xs">
                      <span className="font-mono text-muted-foreground tabular-nums truncate">
                        {formatPhone(patient.phone_primary)}
                      </span>
                      <div className="flex items-center gap-1.5 shrink-0">
                        <Button size="sm" variant="ghost" asChild className="h-7 px-2 text-xs">
                          <Link href={`/patients/${patient.id}`}>Chart</Link>
                        </Button>
                        <Button size="sm" variant="default" asChild className="h-7 px-2.5 text-xs">
                          <Link href={`/recording?patient=${patient.id}`}>Consult</Link>
                        </Button>
                      </div>
                    </div>
                  </Card>
                );
              })}
            </div>
          )}
        </div>

        {/* Recent Prescriptions & Reports */}
        <div className="lg:col-span-5 min-w-0 space-y-3">
          <div className="flex items-center justify-between">
            <div>
              <h2 className="text-base font-bold text-foreground">Recent Reports &amp; Rx</h2>
              <p className="text-xs text-muted-foreground">Latest signed or draft prescriptions</p>
            </div>
            <Button variant="ghost" size="sm" asChild className="text-xs font-semibold text-primary">
              <Link href="/reports">
                All Reports
                <ArrowRight className="ml-1 h-3.5 w-3.5" aria-hidden="true" />
              </Link>
            </Button>
          </div>

          {reportsError ? <LoadError label="recent reports" retry={reloadReports} /> : reportsLoading ? (
            <div className="space-y-3">
              {[...Array(4)].map((_, i) => (
                <Skeleton key={i} className="h-20 rounded-xl" />
              ))}
            </div>
          ) : !reportsData?.results?.length ? (
            <Card className="p-8 text-center border-dashed">
              <FileText className="h-8 w-8 text-muted-foreground mx-auto mb-2 opacity-45" aria-hidden="true" />
              <p className="text-sm font-semibold text-foreground">No reports generated yet</p>
              <p className="text-xs text-muted-foreground mt-1 mb-4">
                Complete a consultation to synthesize a prescription report.
              </p>
              <Button size="sm" asChild>
                <Link href="/recording">Start Consultation</Link>
              </Button>
            </Card>
          ) : (
            <div className="space-y-2.5">
              {reportsData.results.slice(0, 5).map((report) => (
                <Card key={report.id} className="p-4 hover:border-primary/40">
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0 space-y-1">
                      <div className="flex items-center gap-2">
                        <Link
                          href={`/reports/${report.id}`}
                          className="font-mono font-semibold text-xs text-foreground hover:text-primary tabular-nums"
                        >
                          {report.report_number}
                        </Link>
                        <Badge
                          variant={
                            report.status === "signed" ||
                              report.status === "completed" ||
                              report.status === "downloaded"
                              ? "success"
                              : "outline"
                          }
                          className="text-[10px]"
                        >
                          {report.status}
                        </Badge>
                      </div>
                      <p className="text-xs font-medium text-foreground truncate">
                        {report.patient_name ? `${report.patient_name} — ` : ""}
                        {report.diagnosis || "Outpatient Prescription"}
                      </p>
                      <p className="text-[11px] text-muted-foreground flex items-center gap-1 tabular-nums">
                        <Calendar className="h-3 w-3" aria-hidden="true" />
                        {formatDate(report.created_at)}
                      </p>
                    </div>
                    <Button size="sm" variant="outline" asChild className="h-8 text-xs shrink-0">
                      <Link href={`/reports/${report.id}`}>
                        <Eye className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
                        Open
                      </Link>
                    </Button>
                  </div>
                </Card>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
