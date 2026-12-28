"use client";

import { useState, useEffect } from "react";
import { useParams, useRouter } from "next/navigation";
import { ListNavigation, LoadError } from "@/components/ui/list-navigation";
import Link from "next/link";
import {
  usePatient,
  usePatientHistory,
  useUpdatePatient,
  useDeletePatient,
} from "@/hooks/usePatients";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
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
  Edit,
  Trash2,
  Mic,
  Phone,
  User,
  Heart,
  Pill,
  AlertTriangle,
  FileText,
  Loader2,
  ShieldAlert,
  Droplet,
} from "lucide-react";
import { formatDate, formatPhone, calculateAge, getInitials } from "@/lib/utils";
import type { Visit } from "@/types";

export default function PatientDetailPage() {
  const params = useParams();
  const router = useRouter();
  const patientId = params.id as string;

  const [deleteDialogOpen, setDeleteDialogOpen] = useState(false);
  const [editDialogOpen, setEditDialogOpen] = useState(false);

  const [editFirstName, setEditFirstName] = useState("");
  const [editLastName, setEditLastName] = useState("");
  const [editEmail, setEditEmail] = useState("");
  const [editBloodGroup, setEditBloodGroup] = useState("");
  const [editAllergies, setEditAllergies] = useState("");
  const [editChronic, setEditChronic] = useState("");
  const [editMeds, setEditMeds] = useState("");

  const { data: patient, isLoading, isError, refetch } = usePatient(patientId);
  const [historyOffset, setHistoryOffset] = useState(0);
  const historyPage = usePatientHistory(patientId, historyOffset, 20);
  const history = historyPage.data?.results;
  const historyLoading = historyPage.isLoading;
  const updateMutation = useUpdatePatient();
  const deleteMutation = useDeletePatient();

  useEffect(() => {
    if (patient && editDialogOpen) {
      setEditFirstName(patient.first_name || "");
      setEditLastName(patient.last_name || "");
      setEditEmail(patient.email || "");
      setEditBloodGroup(patient.blood_group || "");
      setEditAllergies((patient.allergies || []).join(", "));
      setEditChronic((patient.chronic_conditions || []).join(", "));
      setEditMeds((patient.current_medications || []).join(", "));
    }
  }, [patient, editDialogOpen]);

  const handleSaveEdit = async (e: React.FormEvent) => {
    e.preventDefault();
    await updateMutation.mutateAsync({
      id: patientId,
      data: {
        first_name: editFirstName.trim(),
        last_name: editLastName.trim(),
        email: editEmail.trim() || undefined,
        blood_group: editBloodGroup.trim() || undefined,
        allergies: editAllergies.split(",").map((s) => s.trim()).filter(Boolean),
        chronic_conditions: editChronic.split(",").map((s) => s.trim()).filter(Boolean),
        current_medications: editMeds.split(",").map((s) => s.trim()).filter(Boolean),
      },
    });
    setEditDialogOpen(false);
  };

  const handleDelete = async () => {
    await deleteMutation.mutateAsync(patientId);
    router.push("/patients");
  };

  if (isLoading) {
    return (
      <div className="space-y-6" role="status" aria-busy="true">
        <Skeleton className="h-28 w-full rounded-xl" />
        <div className="grid gap-6 md:grid-cols-3">
          <Skeleton className="h-60 rounded-xl" />
          <Skeleton className="h-60 rounded-xl md:col-span-2" />
        </div>
      </div>
    );
  }

  if (isError) return <LoadError label="patient chart" retry={refetch} />;
  if (!patient) {
    return (
      <Card className="p-12 text-center border-dashed" role="alert">
        <User className="h-10 w-10 text-muted-foreground mx-auto mb-3 opacity-50" aria-hidden="true" />
        <h2 className="text-lg font-semibold text-foreground">Patient record not found</h2>
        <p className="text-sm text-muted-foreground mt-1 mb-5">
          The requested chart may have been archived or does not exist.
        </p>
        <Button asChild variant="default">
          <Link href="/patients">Return to Patient Registry</Link>
        </Button>
      </Card>
    );
  }

  const age = patient.date_of_birth ? calculateAge(patient.date_of_birth) : null;
  const fullAddress = patient.address
    ? [
        patient.address.line1,
        patient.address.line2,
        patient.address.city,
        patient.address.state,
        patient.address.postal_code,
        patient.address.country,
      ]
        .filter(Boolean)
        .join(", ")
    : null;

  return (
    <div className="space-y-6 pb-12">
      {/* Patient Hero Banner */}
      <section
        aria-labelledby="patient-heading"
        className="p-6 rounded-xl border border-border bg-card shadow-paper flex flex-col md:flex-row md:items-center justify-between gap-5"
      >
        <div className="flex items-start md:items-center gap-4">
          <Button
            variant="outline"
            size="iconSm"
            asChild
            aria-label="Back to patient registry"
          >
            <Link href="/patients">
              <ArrowLeft className="h-4 w-4" aria-hidden="true" />
            </Link>
          </Button>

          <div className="flex items-center gap-4">
            <div
              className="flex h-14 w-14 shrink-0 items-center justify-center rounded-xl bg-accent text-primary text-lg font-bold select-none"
              aria-hidden="true"
            >
              {getInitials(`${patient.first_name} ${patient.last_name}`)}
            </div>
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <h1 id="patient-heading" className="text-2xl font-bold tracking-tight text-foreground">
                  {patient.first_name} {patient.last_name}
                </h1>
                <Badge variant={patient.status === "active" ? "success" : "secondary"}>
                  {patient.status}
                </Badge>
                {patient.blood_group && (
                  <Badge variant="destructive" className="font-mono">
                    <Droplet className="h-3 w-3" aria-hidden="true" />
                    {patient.blood_group}
                  </Badge>
                )}
              </div>
              <p className="text-xs text-muted-foreground font-mono mt-1 tabular-nums">
                ID: <span className="font-semibold text-foreground">{patient.patient_id}</span> • Registered{" "}
                {formatDate(patient.created_at)}
              </p>
            </div>
          </div>
        </div>

        {/* Actions */}
        <div className="flex flex-wrap items-center gap-2.5">
          <Button variant="default" asChild className="h-10 font-semibold">
            <Link href={`/recording?patient=${patient.id}`}>
              <Mic className="mr-2 h-4 w-4" aria-hidden="true" />
              New Consultation
            </Link>
          </Button>

          <Dialog open={editDialogOpen} onOpenChange={setEditDialogOpen}>
            <DialogTrigger asChild>
              <Button variant="outline" className="h-10">
                <Edit className="mr-2 h-4 w-4" aria-hidden="true" />
                Edit Chart
              </Button>
            </DialogTrigger>
            <DialogContent className="max-w-lg">
              <DialogHeader>
                <DialogTitle>Edit Patient Chart</DialogTitle>
                <DialogDescription>
                  Update patient demographics, allergies, or active medication list.
                </DialogDescription>
              </DialogHeader>
              <form onSubmit={handleSaveEdit} className="space-y-4">
                <div className="grid grid-cols-2 gap-3">
                  <div className="space-y-1.5">
                    <Label className="text-xs font-semibold">First Name</Label>
                    <Input value={editFirstName} onChange={(e) => setEditFirstName(e.target.value)} required />
                  </div>
                  <div className="space-y-1.5">
                    <Label className="text-xs font-semibold">Last Name</Label>
                    <Input value={editLastName} onChange={(e) => setEditLastName(e.target.value)} required />
                  </div>
                </div>
                <div className="grid grid-cols-2 gap-3">
                  <div className="space-y-1.5">
                    <Label className="text-xs font-semibold">Email</Label>
                    <Input type="email" value={editEmail} onChange={(e) => setEditEmail(e.target.value)} />
                  </div>
                  <div className="space-y-1.5">
                    <Label className="text-xs font-semibold">Blood Group</Label>
                    <Input value={editBloodGroup} onChange={(e) => setEditBloodGroup(e.target.value)} placeholder="e.g. O+" />
                  </div>
                </div>
                <div className="space-y-1.5">
                  <Label className="text-xs font-semibold">Known Allergies (comma separated)</Label>
                  <Input value={editAllergies} onChange={(e) => setEditAllergies(e.target.value)} />
                </div>
                <div className="space-y-1.5">
                  <Label className="text-xs font-semibold">Chronic Conditions (comma separated)</Label>
                  <Input value={editChronic} onChange={(e) => setEditChronic(e.target.value)} />
                </div>
                <div className="space-y-1.5">
                  <Label className="text-xs font-semibold">Current Medications (comma separated)</Label>
                  <Input value={editMeds} onChange={(e) => setEditMeds(e.target.value)} />
                </div>
                <DialogFooter>
                  <Button type="button" variant="outline" onClick={() => setEditDialogOpen(false)}>
                    Cancel
                  </Button>
                  <Button type="submit" disabled={updateMutation.isPending}>
                    {updateMutation.isPending && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                    Save Changes
                  </Button>
                </DialogFooter>
              </form>
            </DialogContent>
          </Dialog>

          <Dialog open={deleteDialogOpen} onOpenChange={setDeleteDialogOpen}>
            <DialogTrigger asChild>
              <Button
                variant="outline"
                size="icon"
                className="h-10 w-10 text-destructive hover:bg-destructive/10"
                aria-label={`Archive ${patient.first_name} ${patient.last_name}`}
              >
                <Trash2 className="h-4 w-4" aria-hidden="true" />
              </Button>
            </DialogTrigger>
            <DialogContent role="alertdialog">
              <DialogHeader>
                <DialogTitle>Archive Patient Record?</DialogTitle>
                <DialogDescription>
                  Archiving {patient.first_name} {patient.last_name} hides them from active queues while preserving visit logs.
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
                  Archive
                </Button>
              </DialogFooter>
            </DialogContent>
          </Dialog>
        </div>
      </section>

      {/* High-visibility Allergy Alert Strip when allergies exist */}
      {patient.allergies && patient.allergies.length > 0 && (
        <div
          role="alert"
          className="p-3.5 rounded-lg border border-[#FECDCA] bg-[#FEF3F2] text-[#B42318] dark:border-red-900/60 dark:bg-red-950/40 dark:text-red-300 flex flex-wrap items-center gap-2 text-xs font-semibold"
        >
          <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden="true" />
          <span>Known Drug / Environmental Allergies:</span>
          {patient.allergies.map((a, i) => (
            <Badge key={i} variant="destructive" className="text-[11px]">
              {a}
            </Badge>
          ))}
        </div>
      )}

      <Tabs defaultValue="overview" className="space-y-5">
        <TabsList className="bg-card border border-border p-1 h-auto">
          <TabsTrigger value="overview" className="px-4 py-2 text-xs font-semibold">
            Overview &amp; Contact
          </TabsTrigger>
          <TabsTrigger value="history" className="px-4 py-2 text-xs font-semibold">
            Visit History ({historyPage.data?.total ?? "…"})
          </TabsTrigger>
          <Button asChild variant="ghost" size="sm"><Link href={`/reports?patient_id=${patient.id}`}>Patient reports</Link></Button>
          <TabsTrigger value="medical" className="px-4 py-2 text-xs font-semibold">
            Conditions &amp; Regimen
          </TabsTrigger>
        </TabsList>

        <TabsContent value="overview">
          <div className="grid gap-5 md:grid-cols-3">
            <Card className="p-5 space-y-4">
              <div className="flex items-center gap-2">
                <User className="h-4 w-4 text-primary" aria-hidden="true" />
                <h2 className="font-semibold text-xs uppercase tracking-wider text-muted-foreground">
                  Demographics
                </h2>
              </div>
              <dl className="space-y-3 text-sm">
                <div>
                  <dt className="text-xs text-muted-foreground">Age / DOB</dt>
                  <dd className="font-semibold text-foreground tabular-nums">
                    {age !== null ? `${age} years` : "Not recorded"}{" "}
                    {patient.date_of_birth && `(${formatDate(patient.date_of_birth)})`}
                  </dd>
                </div>
                <div>
                  <dt className="text-xs text-muted-foreground">Gender</dt>
                  <dd className="font-semibold text-foreground capitalize">{patient.gender || "—"}</dd>
                </div>
                <div>
                  <dt className="text-xs text-muted-foreground">Blood Group</dt>
                  <dd className="font-semibold text-foreground font-mono">{patient.blood_group || "Unknown"}</dd>
                </div>
              </dl>
            </Card>

            <Card className="p-5 space-y-4">
              <div className="flex items-center gap-2">
                <Phone className="h-4 w-4 text-primary" aria-hidden="true" />
                <h2 className="font-semibold text-xs uppercase tracking-wider text-muted-foreground">
                  Contact Information
                </h2>
              </div>
              <dl className="space-y-3 text-sm">
                <div>
                  <dt className="text-xs text-muted-foreground">Mobile</dt>
                  <dd className="font-semibold font-mono tabular-nums">
                    <a href={`tel:${patient.phone_primary}`} className="hover:text-primary">
                      {formatPhone(patient.phone_primary)}
                    </a>
                  </dd>
                </div>
                {patient.email && (
                  <div>
                    <dt className="text-xs text-muted-foreground">Email</dt>
                    <dd className="font-medium truncate">{patient.email}</dd>
                  </div>
                )}
                {fullAddress && (
                  <div>
                    <dt className="text-xs text-muted-foreground">Address</dt>
                    <dd className="text-xs leading-relaxed text-foreground">{fullAddress}</dd>
                  </div>
                )}
              </dl>
            </Card>

            <Card className="p-5 space-y-4">
              <div className="flex items-center gap-2">
                <ShieldAlert className="h-4 w-4 text-destructive" aria-hidden="true" />
                <h2 className="font-semibold text-xs uppercase tracking-wider text-muted-foreground">
                  Emergency Contact
                </h2>
              </div>
              {patient.emergency_contact ? (
                <dl className="space-y-3 text-sm">
                  <div>
                    <dt className="text-xs text-muted-foreground">Name</dt>
                    <dd className="font-semibold">{patient.emergency_contact.name}</dd>
                  </div>
                  <div>
                    <dt className="text-xs text-muted-foreground">Relation</dt>
                    <dd className="capitalize">{patient.emergency_contact.relation || "Next of kin"}</dd>
                  </div>
                  <div>
                    <dt className="text-xs text-muted-foreground">Phone</dt>
                    <dd className="font-mono font-semibold tabular-nums">
                      {formatPhone(patient.emergency_contact.phone)}
                    </dd>
                  </div>
                </dl>
              ) : (
                <p className="text-xs text-muted-foreground">No emergency contact recorded.</p>
              )}
            </Card>
          </div>
        </TabsContent>

        <TabsContent value="history">
          <Card className="p-6">
            <div className="flex items-center justify-between pb-4 border-b border-border">
              <div>
                <h2 className="font-semibold text-base text-foreground">Clinical Visit History</h2>
                <p className="text-xs text-muted-foreground">Chronological outpatient encounters</p>
              </div>
              <Button size="sm" variant="default" asChild>
                <Link href={`/recording?patient=${patient.id}`}>
                  <Mic className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
                  Start Consultation
                </Link>
              </Button>
            </div>

            {historyPage.isError ? <LoadError label="visit history" retry={historyPage.refetch} /> : historyLoading ? (
              <div className="space-y-3 pt-4">
                {[...Array(3)].map((_, i) => (
                  <Skeleton key={i} className="h-16 rounded-lg" />
                ))}
              </div>
            ) : !history || history.length === 0 ? (
              <div className="py-12 text-center">
                <FileText className="h-9 w-9 text-muted-foreground mx-auto mb-2 opacity-45" aria-hidden="true" />
                <p className="font-semibold text-sm text-foreground">No consultations yet</p>
                <p className="text-xs text-muted-foreground mt-1 mb-4">
                  Start an outpatient consultation to record symptoms and prescriptions.
                </p>
                <Button asChild size="sm">
                  <Link href={`/recording?patient=${patient.id}`}>Begin Consultation</Link>
                </Button>
              </div>
            ) : (
              <ul className="space-y-3 pt-4">
                {history.map((visit: Visit) => (
                  <li
                    key={visit.id}
                    className="p-4 rounded-lg border border-border bg-background flex flex-wrap items-center justify-between gap-3"
                  >
                    <div className="min-w-0">
                      <div className="flex items-center gap-2">
                        <span className="font-mono font-semibold text-sm text-foreground tabular-nums">
                          {visit.visit_number}
                        </span>
                        <Badge
                          variant={visit.status === "completed" ? "success" : "outline"}
                          className="text-[11px]"
                        >
                          {visit.status}
                        </Badge>
                      </div>
                      <p className="text-xs text-muted-foreground mt-1">
                        {formatDate(visit.visit_date)} •{" "}
                        {visit.diagnosis || visit.chief_complaint || "Outpatient visit"}
                      </p>
                    </div>
                    <div className="flex items-center gap-2 shrink-0">
                      <Button variant="outline" size="sm" asChild className="h-8 text-xs">
                        <Link href={`/recording?patient=${patient.id}&visit=${visit.id}`}>
                          <Mic className="mr-1.5 h-3.5 w-3.5 text-primary" aria-hidden="true" />
                          {visit.status === "in_progress" ? "Resume Visit" : "Open Notes"}
                        </Link>
                      </Button>
                      <Button variant="ghost" size="sm" asChild className="h-8 text-xs">
                        <Link href={`/reports?visit_id=${visit.id}`}>Reports &rarr;</Link>
                      </Button>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </Card>
          {historyPage.data && <ListNavigation skip={historyOffset} limit={20} total={historyPage.data.total} onChange={setHistoryOffset} />}
        </TabsContent>

        <TabsContent value="medical">
          <div className="grid gap-5 md:grid-cols-2">
            <Card className="p-5 space-y-3">
              <div className="flex items-center gap-2">
                <AlertTriangle className="h-4 w-4 text-destructive" aria-hidden="true" />
                <h2 className="font-semibold text-sm text-foreground">Known Allergies</h2>
              </div>
              {patient.allergies?.length ? (
                <div className="flex flex-wrap gap-2">
                  {patient.allergies.map((a, i) => (
                    <Badge key={i} variant="destructive">
                      {a}
                    </Badge>
                  ))}
                </div>
              ) : (
                <p className="text-xs text-muted-foreground">No allergies recorded.</p>
              )}
            </Card>

            <Card className="p-5 space-y-3">
              <div className="flex items-center gap-2">
                <Heart className="h-4 w-4 text-[#B54708]" aria-hidden="true" />
                <h2 className="font-semibold text-sm text-foreground">Chronic Conditions</h2>
              </div>
              {patient.chronic_conditions?.length ? (
                <div className="flex flex-wrap gap-2">
                  {patient.chronic_conditions.map((c, i) => (
                    <Badge key={i} variant="warning">
                      {c}
                    </Badge>
                  ))}
                </div>
              ) : (
                <p className="text-xs text-muted-foreground">No chronic conditions recorded.</p>
              )}
            </Card>

            <Card className="p-5 space-y-3 md:col-span-2">
              <div className="flex items-center gap-2">
                <Pill className="h-4 w-4 text-primary" aria-hidden="true" />
                <h2 className="font-semibold text-sm text-foreground">Active Medication Regimen</h2>
              </div>
              {patient.current_medications?.length ? (
                <ul className="grid gap-2 sm:grid-cols-2">
                  {patient.current_medications.map((m, i) => (
                    <li
                      key={i}
                      className="p-3 rounded-lg bg-muted/40 border border-border text-xs font-medium flex items-center gap-2"
                    >
                      <Pill className="h-3.5 w-3.5 text-primary shrink-0" aria-hidden="true" />
                      <span>{m}</span>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="text-xs text-muted-foreground">No regular medications recorded.</p>
              )}
            </Card>
          </div>
        </TabsContent>
      </Tabs>
    </div>
  );
}
