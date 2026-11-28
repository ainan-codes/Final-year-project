"use client";

import { useParams } from "next/navigation";
import Link from "next/link";
import { reportsApi } from "@/lib/api";
import { useEffect, useState } from "react";
import { Card } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  CheckCircle2,
  ShieldCheck,
  AlertTriangle,
  Loader2,
  XCircle,
} from "lucide-react";
import { formatDate } from "@/lib/utils";
import { Logo } from "@/components/brand/Logo";

export default function VerifyReportPage() {
  const params = useParams();
  const reportNumber = params.report_number as string;
  const [verificationData, setVerificationData] = useState<any>(null);
  const [errorState, setErrorState] = useState<"not_found" | "network" | null>(null);
  const [hasChecked, setHasChecked] = useState(false);

  useEffect(() => {
    if (!reportNumber) return;
    let active = true;
    setHasChecked(false);
    setErrorState(null);

    reportsApi
      .verify(reportNumber)
      .then((data) => {
        if (!active) return;
        setVerificationData(data);
        setHasChecked(true);
      })
      .catch((err: any) => {
        if (!active) return;
        const statusCode = err?.response?.status;
        if (statusCode === 404 || statusCode === 400) {
          setErrorState("not_found");
        } else {
          setErrorState("network");
        }
        setVerificationData(null);
        setHasChecked(true);
      });

    return () => {
      active = false;
    };
  }, [reportNumber]);

  return (
    <div className="min-h-screen bg-background text-foreground flex flex-col justify-between p-4 sm:p-8">
      <header className="max-w-lg mx-auto w-full flex items-center justify-between pb-6">
        <Logo size="sm" href="/" subtitle="Document Verification" />
        <Badge variant="outline" className="text-xs">
          Public Verification
        </Badge>
      </header>

      <main className="max-w-lg mx-auto w-full">
        {!hasChecked ? (
          <Card className="p-12 text-center space-y-3">
            <Loader2 className="h-8 w-8 text-primary animate-spin mx-auto" aria-hidden="true" />
            <p className="text-sm font-medium text-muted-foreground">
              Verifying report record and SHA-256 signature...
            </p>
          </Card>
        ) : verificationData?.valid ? (
          <Card className="p-6 sm:p-8 text-center space-y-6">
            <div className="flex h-16 w-16 items-center justify-center rounded-xl bg-[#ECFDF3] text-[#067647] border border-[#ABEFC6] mx-auto">
              <CheckCircle2 className="h-8 w-8" aria-hidden="true" />
            </div>

            <div className="space-y-1.5">
              <Badge variant="success" className="text-xs font-semibold py-1 px-3">
                <ShieldCheck className="h-3.5 w-3.5 mr-1" aria-hidden="true" />
                Verified Authentic Record
              </Badge>
              <h1 className="text-2xl font-bold text-foreground pt-1">
                Prescription Verified
              </h1>
              <p className="text-xs text-muted-foreground">
                This clinical document matches the signed record issued through MediLab.
              </p>
            </div>

            <dl className="p-4 rounded-lg bg-muted/40 border border-border text-left space-y-2.5 text-xs">
              <div className="flex justify-between items-center gap-3">
                <dt className="text-muted-foreground">Report Number</dt>
                <dd className="font-mono font-semibold text-foreground tabular-nums">
                  {verificationData.report_number}
                </dd>
              </div>
              {verificationData.patient_name && (
                <div className="flex justify-between items-center gap-3">
                  <dt className="text-muted-foreground">Patient</dt>
                  <dd className="font-semibold text-foreground">
                    {verificationData.patient_name}
                    {verificationData.patient_id_code ? ` (${verificationData.patient_id_code})` : ""}
                  </dd>
                </div>
              )}
              {verificationData.doctor_name && (
                <div className="flex justify-between items-center gap-3">
                  <dt className="text-muted-foreground">Issuing Clinician</dt>
                  <dd className="font-semibold text-foreground">{verificationData.doctor_name}</dd>
                </div>
              )}
              {(verificationData.hospital_name || verificationData.clinic_name) && (
                <div className="flex justify-between items-center gap-3">
                  <dt className="text-muted-foreground">Clinic</dt>
                  <dd className="font-medium text-foreground">
                    {verificationData.hospital_name || verificationData.clinic_name}
                  </dd>
                </div>
              )}
              {verificationData.diagnosis && (
                <div className="flex justify-between items-center gap-3">
                  <dt className="text-muted-foreground">Diagnosis</dt>
                  <dd className="font-medium text-foreground">{verificationData.diagnosis}</dd>
                </div>
              )}
              {verificationData.report_type && (
                <div className="flex justify-between items-center gap-3">
                  <dt className="text-muted-foreground">Document Type</dt>
                  <dd className="font-medium text-foreground capitalize">
                    {String(verificationData.report_type).replace(/_/g, " ")}
                  </dd>
                </div>
              )}
              <div className="flex justify-between items-center gap-3">
                <dt className="text-muted-foreground">Date Issued</dt>
                <dd className="font-medium text-foreground tabular-nums">
                  {formatDate(verificationData.generated_at)}
                </dd>
              </div>
              {(verificationData.checksum || verificationData.checksum_sha256) && (
                <div className="pt-2 border-t border-border">
                  <dt className="text-muted-foreground mb-1">SHA-256 Checksum</dt>
                  <dd className="font-mono text-[10px] break-all text-foreground/80">
                    {verificationData.checksum || verificationData.checksum_sha256}
                  </dd>
                </div>
              )}
            </dl>

            <Button asChild variant="outline" className="w-full">
              <Link href="/">Return to MediLab</Link>
            </Button>
          </Card>
        ) : (
          <Card className="p-8 text-center space-y-4 border-destructive/40">
            <div className="flex h-14 w-14 items-center justify-center rounded-xl bg-destructive/10 text-destructive mx-auto">
              {errorState === "not_found" ? (
                <XCircle className="h-7 w-7" aria-hidden="true" />
              ) : (
                <AlertTriangle className="h-7 w-7" aria-hidden="true" />
              )}
            </div>
            <h1 className="text-xl font-bold text-foreground">
              {errorState === "not_found"
                ? "Record Not Found or Invalid"
                : "Verification Service Unavailable"}
            </h1>
            <p className="text-xs text-muted-foreground leading-relaxed">
              {errorState === "not_found"
                ? `No valid clinical report matched identifier "${reportNumber}". Please confirm the QR code or report number.`
                : `Unable to reach the verification server to check "${reportNumber}". Make sure the clinic server is running.`}
            </p>
            <Button asChild variant="outline" className="w-full">
              <Link href="/">Back to Home</Link>
            </Button>
          </Card>
        )}
      </main>

      <footer className="text-center text-xs text-muted-foreground py-6">
        &copy; {new Date().getFullYear()} MediLab Clinical Verification Gateway
      </footer>
    </div>
  );
}
