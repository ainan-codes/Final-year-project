"use client";

import { useState } from "react";
import { ListNavigation, LoadError } from "@/components/ui/list-navigation";
import { useSearchParams } from "next/navigation";
import Link from "next/link";
import { useReports, useDownloadReport } from "@/hooks/useReports";
import { useDebounce } from "@/hooks/useDebounce";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Card } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  FileText,
  Download,
  Eye,
  Calendar,
  Filter,
  Loader2,
  Mic,
  Search,
  CheckCircle2,
} from "lucide-react";
import { formatDate, formatDateTime } from "@/lib/utils";
import type { Report } from "@/types";

const REPORT_TYPE_LABELS: Record<string, string> = {
  full: "Full Clinical Report & Rx",
  prescription: "Medical Prescription (Rx)",
  prescription_only: "Medical Prescription (Rx)",
  diet: "Diet & Nutrition Plan",
  diet_only: "Diet & Nutrition Plan",
  care: "Care & Lifestyle Guide",
  care_only: "Care & Lifestyle Guide",
};

export default function ReportsPage() {
  const params = useSearchParams();
  const [search, setSearch] = useState("");
  const [reportType, setReportType] = useState<string>("all");
  const [statusFilter, setStatusFilter] = useState<string>("all");
  const [downloadingId, setDownloadingId] = useState<string | null>(null);
  const [skip, setSkip] = useState(0);
  const limit = 25;
  const debouncedSearch = useDebounce(search, 250);

  const { data, isLoading, isError, refetch } = useReports({
    visit_id: params.get("visit_id") || undefined,
    patient_id: params.get("patient_id") || undefined,
    report_type: reportType === "all" ? undefined : reportType,
    search: debouncedSearch || undefined,
    status: statusFilter !== "all" ? statusFilter : undefined,
    skip,
    limit,
  });
  const downloadMutation = useDownloadReport();

  const handleDownloadPdf = async (rep: Report) => {
    setDownloadingId(rep.id);
    try {
      await downloadMutation.mutateAsync({ id: rep.id, reportNumber: rep.report_number });
    } finally {
      setDownloadingId((cur) => (cur === rep.id ? null : cur));
    }
  };

  const filteredReports = data?.results || [];

  return (
    <div className="space-y-6 pb-12">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 p-6 rounded-xl bg-card border border-border shadow-paper">
        <div>
          <p className="text-xs font-semibold uppercase tracking-wider text-primary">
            Clinical Documents
          </p>
          <h1 className="text-2xl font-bold tracking-tight text-foreground mt-0.5">
            Reports &amp; Prescriptions
          </h1>
          <p className="text-sm text-muted-foreground mt-0.5">
            Review, edit, print, and download signed outpatient prescriptions and patient care guides
          </p>
        </div>

        <Button variant="default" asChild className="font-semibold">
          <Link href="/recording">
            <Mic className="mr-2 h-4 w-4" aria-hidden="true" />
            New Consultation
          </Link>
        </Button>
      </div>

      {/* Filters */}
      <div className="flex flex-col md:flex-row items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-3 w-full md:w-auto">
          <div className="relative w-full sm:w-64">
            <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-muted-foreground" aria-hidden="true" />
            <Input
              value={search}
              onChange={(e) => { setSkip(0); setSearch(e.target.value); }}
              placeholder="Search report # or diagnosis..."
              className="pl-9 h-10 bg-card"
              aria-label="Search reports"
            />
          </div>

          <Select value={reportType} onValueChange={(value) => { setSkip(0); setReportType(value); }}>
            <SelectTrigger className="w-48 h-10 bg-card text-xs font-medium">
              <Filter className="mr-2 h-3.5 w-3.5 text-muted-foreground" aria-hidden="true" />
              <SelectValue placeholder="Report Type" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">All Document Types</SelectItem>
              <SelectItem value="full">Full Clinical Summary</SelectItem>
              <SelectItem value="prescription">Prescriptions (Rx)</SelectItem>
              <SelectItem value="diet">Diet &amp; Nutrition</SelectItem>
              <SelectItem value="care">Care Instructions</SelectItem>
            </SelectContent>
          </Select>

          <Select value={statusFilter} onValueChange={(value) => { setSkip(0); setStatusFilter(value); }}>
            <SelectTrigger className="w-36 h-10 bg-card text-xs font-medium">
              <SelectValue placeholder="Status" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">All Status</SelectItem>
              <SelectItem value="completed">Completed</SelectItem>
              <SelectItem value="signed">Signed</SelectItem>
              <SelectItem value="draft">Draft</SelectItem>
              <SelectItem value="pending">Pending</SelectItem>
            </SelectContent>
          </Select>
        </div>

        {!isLoading && (
          <span className="text-xs font-medium text-muted-foreground tabular-nums">
            {data?.total ?? 0} documents
          </span>
        )}
      </div>

      {/* Grid */}
      {isError ? <LoadError label="reports" retry={refetch} /> : isLoading ? (
        <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
          {[...Array(6)].map((_, i) => (
            <Skeleton key={i} className="h-44 rounded-xl" />
          ))}
        </div>
      ) : filteredReports.length === 0 ? (
        <Card className="p-12 text-center border-dashed">
          <FileText className="h-10 w-10 text-muted-foreground mx-auto mb-3 opacity-45" aria-hidden="true" />
          <h3 className="text-base font-semibold text-foreground">No reports found</h3>
          <p className="text-sm text-muted-foreground max-w-sm mx-auto mt-1 mb-5">
            {reportType !== "all" || search
              ? "No clinical documents matched your current search or filter."
              : "Start a consultation to generate your first prescription and patient report."}
          </p>
          <Button asChild variant="default">
            <Link href="/recording">
              <Mic className="mr-2 h-4 w-4" aria-hidden="true" />
              Start Consultation
            </Link>
          </Button>
        </Card>
      ) : (
        <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
          {filteredReports.map((report) => (
            <Card
              key={report.id}
              className="p-5 hover:border-primary/40 flex flex-col justify-between"
            >
              <div>
                <div className="flex items-start justify-between gap-3">
                  <div className="flex items-center gap-3 min-w-0">
                    <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-accent text-primary">
                      <FileText className="h-5 w-5" aria-hidden="true" />
                    </div>
                    <div className="min-w-0">
                      <h2 className="font-mono font-semibold text-sm text-foreground truncate tabular-nums">
                        {report.report_number}
                      </h2>
                      <p className="text-xs text-muted-foreground truncate mt-0.5">
                        {REPORT_TYPE_LABELS[report.report_type] || report.report_type}
                      </p>
                    </div>
                  </div>

                  <Badge
                    variant={
                      report.status === "signed" ||
                      report.status === "completed" ||
                      report.status === "downloaded"
                        ? "success"
                        : "outline"
                    }
                    className="text-[10px] shrink-0"
                  >
                    <CheckCircle2 className="h-3 w-3 mr-1" aria-hidden="true" />
                    {report.status}
                  </Badge>
                </div>

                <div className="mt-4 pt-3 border-t border-border space-y-1.5 text-xs">
                  {report.patient_name && (
                    <p className="font-semibold text-foreground">{report.patient_name}</p>
                  )}
                  {report.diagnosis && (
                    <p className="text-muted-foreground line-clamp-2">{report.diagnosis}</p>
                  )}
                  <div className="flex items-center gap-1.5 text-muted-foreground tabular-nums pt-1">
                    <Calendar className="h-3.5 w-3.5 text-primary shrink-0" aria-hidden="true" />
                    <span>{formatDateTime(report.created_at)}</span>
                  </div>
                  {report.expires_at && (
                    <p className="text-[11px] text-muted-foreground tabular-nums">
                      Valid until {formatDate(report.expires_at)}
                    </p>
                  )}
                </div>
              </div>

              <div className="flex items-center justify-between gap-2 pt-4 mt-4 border-t border-border">
                <Button variant="ghost" size="sm" asChild className="text-xs h-8 px-2.5">
                  <Link href={`/reports/${report.id}`}>
                    <Eye className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
                    Open &amp; Edit
                  </Link>
                </Button>

                <Button
                  variant="default"
                  size="sm"
                  onClick={() => handleDownloadPdf(report)}
                  disabled={downloadingId === report.id}
                  className="text-xs font-semibold h-8 px-3"
                >
                  {downloadingId === report.id ? (
                    <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                  ) : (
                    <Download className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
                  )}
                  PDF
                </Button>
              </div>
            </Card>
          ))}
        </div>
      )}
      {data && <ListNavigation skip={skip} limit={limit} total={data.total} onChange={setSkip} />}
    </div>
  );
}
