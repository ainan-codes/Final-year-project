"use client";

import { useRouter, useSearchParams } from "next/navigation";
import Link from "next/link";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";
import { useCreatePatient, useCheckDuplicatePatient } from "@/hooks/usePatients";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Card } from "@/components/ui/card";
import {
  Form,
  FormControl,
  FormDescription,
  FormField,
  FormItem,
  FormLabel,
  FormMessage,
} from "@/components/ui/form";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  ArrowLeft,
  Loader2,
  AlertCircle,
  UserPlus,
  ShieldCheck,
  Heart,
  Home,
} from "lucide-react";
import { useState } from "react";
import type { PatientCreate } from "@/types";

const patientSchema = z.object({
  first_name: z.string().min(1, "First name is required"),
  last_name: z.string().min(1, "Last name is required"),
  phone_primary: z
    .string()
    .min(10, "Phone must be at least 10 digits")
    .regex(/^[\d\s+-]+$/, "Invalid phone format"),
  date_of_birth: z.string().optional(),
  gender: z.enum(["male", "female", "other"]).optional(),
  blood_group: z.string().optional(),
  email: z.string().email("Invalid email").optional().or(z.literal("")),
  address_line1: z.string().optional(),
  address_city: z.string().optional(),
  address_state: z.string().optional(),
  address_postal_code: z.string().optional(),
  emergency_name: z.string().optional(),
  emergency_relation: z.string().optional(),
  emergency_phone: z.string().optional(),
  allergies: z.string().optional(),
  chronic_conditions: z.string().optional(),
  current_medications: z.string().optional(),
});

type PatientFormValues = z.infer<typeof patientSchema>;

const bloodGroups = ["A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-"];

export default function NewPatientPage() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const returnUrl = searchParams.get("return");
  const [duplicateWarning, setDuplicateWarning] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);

  const createMutation = useCreatePatient();
  const checkDuplicateMutation = useCheckDuplicatePatient();

  const form = useForm<PatientFormValues>({
    resolver: zodResolver(patientSchema),
    defaultValues: {
      first_name: "",
      last_name: "",
      phone_primary: "",
      date_of_birth: "",
      gender: undefined,
      blood_group: "",
      email: "",
      address_line1: "",
      address_city: "",
      address_state: "",
      address_postal_code: "",
      emergency_name: "",
      emergency_relation: "",
      emergency_phone: "",
      allergies: "",
      chronic_conditions: "",
      current_medications: "",
    },
  });

  const handlePhoneBlur = async (phone: string) => {
    if (phone && phone.replace(/\D/g, "").length >= 10) {
      try {
        const result = await checkDuplicateMutation.mutateAsync(phone);
        if (result?.is_duplicate) {
          setDuplicateWarning("A patient with this mobile number is already registered.");
        } else {
          setDuplicateWarning(null);
        }
      } catch {
        // ignore check error
      }
    }
  };

  const onSubmit = async (data: PatientFormValues) => {
    setFormError(null);
    try {
      const patientData: PatientCreate = {
        first_name: data.first_name.trim(),
        last_name: data.last_name.trim(),
        phone_primary: data.phone_primary.replace(/\s+/g, ""),
        date_of_birth: data.date_of_birth || undefined,
        gender: data.gender,
        blood_group: data.blood_group || undefined,
        email: data.email?.trim() || undefined,
        address:
          data.address_line1 || data.address_city
            ? {
                line1: data.address_line1,
                city: data.address_city,
                state: data.address_state,
                postal_code: data.address_postal_code,
                country: "India",
              }
            : undefined,
        emergency_contact:
          data.emergency_name && data.emergency_phone
            ? {
                name: data.emergency_name,
                relation: data.emergency_relation,
                phone: data.emergency_phone.replace(/\s+/g, ""),
              }
            : undefined,
        allergies: data.allergies
          ? data.allergies.split(",").map((s) => s.trim()).filter(Boolean)
          : undefined,
        chronic_conditions: data.chronic_conditions
          ? data.chronic_conditions.split(",").map((s) => s.trim()).filter(Boolean)
          : undefined,
        current_medications: data.current_medications
          ? data.current_medications.split(",").map((s) => s.trim()).filter(Boolean)
          : undefined,
      };

      const patient = await createMutation.mutateAsync(patientData);

      if (returnUrl) {
        router.push(`${returnUrl}?patient=${patient.id}`);
      } else {
        router.push(`/patients/${patient.id}`);
      }
    } catch (err: any) {
      const detail = err?.response?.data?.detail;
      const msg = Array.isArray(detail)
        ? detail.map((d: any) => d.msg || JSON.stringify(d)).join(", ")
        : detail || err?.message || "Failed to create patient";
      setFormError(msg);
    }
  };

  return (
    <div className="max-w-4xl mx-auto space-y-6 pb-16">
      <div className="flex items-center justify-between p-6 rounded-xl bg-card border border-border shadow-paper">
        <div className="flex items-center gap-4">
          <Button variant="outline" size="iconSm" asChild aria-label="Back to patients">
            <Link href="/patients">
              <ArrowLeft className="h-4 w-4" aria-hidden="true" />
            </Link>
          </Button>
          <div>
            <h1 className="text-2xl font-bold tracking-tight text-foreground">
              Register New Patient
            </h1>
            <p className="text-xs text-muted-foreground mt-0.5">
              Create an outpatient chart for consultations and prescriptions
            </p>
          </div>
        </div>

        <div className="hidden sm:flex items-center gap-2 text-xs font-medium text-muted-foreground">
          <ShieldCheck className="h-4 w-4 text-primary" aria-hidden="true" />
          <span>Local Clinic Chart</span>
        </div>
      </div>

      <Form {...form}>
        <form onSubmit={form.handleSubmit(onSubmit)} className="space-y-6">
          {/* Card 1: Core Demographics */}
          <Card className="p-6 md:p-7 space-y-5">
            <div className="flex items-center gap-2.5 pb-3 border-b border-border">
              <div className="h-8 w-8 rounded-lg bg-accent text-primary flex items-center justify-center">
                <UserPlus className="h-4 w-4" aria-hidden="true" />
              </div>
              <h2 className="text-base font-semibold text-foreground">
                Primary Identity &amp; Demographics
              </h2>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              <FormField
                control={form.control}
                name="first_name"
                render={({ field }) => (
                  <FormItem>
                    <FormLabel className="text-xs font-semibold">First Name *</FormLabel>
                    <FormControl>
                      <Input placeholder="e.g. Ramesh" {...field} className="h-10" />
                    </FormControl>
                    <FormMessage />
                  </FormItem>
                )}
              />
              <FormField
                control={form.control}
                name="last_name"
                render={({ field }) => (
                  <FormItem>
                    <FormLabel className="text-xs font-semibold">Last Name *</FormLabel>
                    <FormControl>
                      <Input placeholder="e.g. Verma" {...field} className="h-10" />
                    </FormControl>
                    <FormMessage />
                  </FormItem>
                )}
              />
            </div>

            <FormField
              control={form.control}
              name="phone_primary"
              render={({ field }) => (
                <FormItem>
                  <FormLabel className="text-xs font-semibold">Primary Phone Number *</FormLabel>
                  <FormControl>
                    <Input
                      type="tel"
                      placeholder="9876543210"
                      {...field}
                      onBlur={() => handlePhoneBlur(field.value)}
                      className="h-10 font-mono"
                    />
                  </FormControl>
                  {duplicateWarning && (
                    <div className="flex items-center gap-2 text-xs font-medium text-[#B54708] bg-[#FFFAEB] p-2.5 rounded-lg border border-[#FEDF89]">
                      <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
                      <span>{duplicateWarning}</span>
                    </div>
                  )}
                  <FormMessage />
                </FormItem>
              )}
            />

            <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
              <FormField
                control={form.control}
                name="date_of_birth"
                render={({ field }) => (
                  <FormItem>
                    <FormLabel className="text-xs font-semibold">Date of Birth</FormLabel>
                    <FormControl>
                      <Input type="date" {...field} className="h-10" />
                    </FormControl>
                    <FormMessage />
                  </FormItem>
                )}
              />
              <FormField
                control={form.control}
                name="gender"
                render={({ field }) => (
                  <FormItem>
                    <FormLabel className="text-xs font-semibold">Gender</FormLabel>
                    <Select onValueChange={field.onChange} defaultValue={field.value}>
                      <FormControl>
                        <SelectTrigger className="h-10 text-xs">
                          <SelectValue placeholder="Select gender" />
                        </SelectTrigger>
                      </FormControl>
                      <SelectContent>
                        <SelectItem value="male">Male</SelectItem>
                        <SelectItem value="female">Female</SelectItem>
                        <SelectItem value="other">Other</SelectItem>
                      </SelectContent>
                    </Select>
                    <FormMessage />
                  </FormItem>
                )}
              />
              <FormField
                control={form.control}
                name="blood_group"
                render={({ field }) => (
                  <FormItem>
                    <FormLabel className="text-xs font-semibold">Blood Group</FormLabel>
                    <Select onValueChange={field.onChange} defaultValue={field.value}>
                      <FormControl>
                        <SelectTrigger className="h-10 text-xs">
                          <SelectValue placeholder="Select blood group" />
                        </SelectTrigger>
                      </FormControl>
                      <SelectContent>
                        {bloodGroups.map((bg) => (
                          <SelectItem key={bg} value={bg}>
                            {bg}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                    <FormMessage />
                  </FormItem>
                )}
              />
            </div>

            <FormField
              control={form.control}
              name="email"
              render={({ field }) => (
                <FormItem>
                  <FormLabel className="text-xs font-semibold">Email Address (Optional)</FormLabel>
                  <FormControl>
                    <Input type="email" placeholder="patient@email.com" {...field} className="h-10" />
                  </FormControl>
                  <FormMessage />
                </FormItem>
              )}
            />
          </Card>

          {/* Card 2: Contact & Emergency */}
          <Card className="p-6 md:p-7 space-y-5">
            <div className="flex items-center gap-2.5 pb-3 border-b border-border">
              <div className="h-8 w-8 rounded-lg bg-secondary text-foreground flex items-center justify-center">
                <Home className="h-4 w-4" aria-hidden="true" />
              </div>
              <h2 className="text-base font-semibold text-foreground">
                Residential &amp; Emergency Contact
              </h2>
            </div>

            <FormField
              control={form.control}
              name="address_line1"
              render={({ field }) => (
                <FormItem>
                  <FormLabel className="text-xs font-semibold">Street Address</FormLabel>
                  <FormControl>
                    <Input placeholder="House / Flat No., Street, Locality" {...field} className="h-10" />
                  </FormControl>
                  <FormMessage />
                </FormItem>
              )}
            />

            <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
              <FormField
                control={form.control}
                name="address_city"
                render={({ field }) => (
                  <FormItem>
                    <FormLabel className="text-xs font-semibold">City</FormLabel>
                    <FormControl>
                      <Input placeholder="e.g. Delhi" {...field} className="h-10" />
                    </FormControl>
                    <FormMessage />
                  </FormItem>
                )}
              />
              <FormField
                control={form.control}
                name="address_state"
                render={({ field }) => (
                  <FormItem>
                    <FormLabel className="text-xs font-semibold">State</FormLabel>
                    <FormControl>
                      <Input placeholder="e.g. Delhi" {...field} className="h-10" />
                    </FormControl>
                    <FormMessage />
                  </FormItem>
                )}
              />
              <FormField
                control={form.control}
                name="address_postal_code"
                render={({ field }) => (
                  <FormItem>
                    <FormLabel className="text-xs font-semibold">PIN Code</FormLabel>
                    <FormControl>
                      <Input placeholder="110001" {...field} className="h-10 font-mono" />
                    </FormControl>
                    <FormMessage />
                  </FormItem>
                )}
              />
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 pt-3 border-t border-border">
              <FormField
                control={form.control}
                name="emergency_name"
                render={({ field }) => (
                  <FormItem>
                    <FormLabel className="text-xs font-semibold">Emergency Contact Name</FormLabel>
                    <FormControl>
                      <Input placeholder="e.g. Sunita Verma" {...field} className="h-10" />
                    </FormControl>
                    <FormMessage />
                  </FormItem>
                )}
              />
              <FormField
                control={form.control}
                name="emergency_relation"
                render={({ field }) => (
                  <FormItem>
                    <FormLabel className="text-xs font-semibold">Relationship</FormLabel>
                    <FormControl>
                      <Input placeholder="Spouse / Parent" {...field} className="h-10" />
                    </FormControl>
                    <FormMessage />
                  </FormItem>
                )}
              />
              <FormField
                control={form.control}
                name="emergency_phone"
                render={({ field }) => (
                  <FormItem>
                    <FormLabel className="text-xs font-semibold">Emergency Phone</FormLabel>
                    <FormControl>
                      <Input type="tel" placeholder="9876500000" {...field} className="h-10 font-mono" />
                    </FormControl>
                    <FormMessage />
                  </FormItem>
                )}
              />
            </div>
          </Card>

          {/* Card 3: Clinical Background & Allergies */}
          <Card className="p-6 md:p-7 space-y-5">
            <div className="flex items-center gap-2.5 pb-3 border-b border-border">
              <div className="h-8 w-8 rounded-lg bg-[#FFFAEB] text-[#B54708] border border-[#FEDF89] flex items-center justify-center">
                <Heart className="h-4 w-4" aria-hidden="true" />
              </div>
              <h2 className="text-base font-semibold text-foreground">
                Allergies, Chronic History &amp; Active Regimen
              </h2>
            </div>

            <FormField
              control={form.control}
              name="allergies"
              render={({ field }) => (
                <FormItem>
                  <FormLabel className="text-xs font-semibold">Known Allergies (Comma separated)</FormLabel>
                  <FormControl>
                    <Input placeholder="e.g. Penicillin, Sulfa drugs" {...field} className="h-10" />
                  </FormControl>
                  <FormDescription className="text-xs">
                    Displayed in a high-contrast safety alert banner during consultations.
                  </FormDescription>
                  <FormMessage />
                </FormItem>
              )}
            />

            <FormField
              control={form.control}
              name="chronic_conditions"
              render={({ field }) => (
                <FormItem>
                  <FormLabel className="text-xs font-semibold">Chronic Conditions (Comma separated)</FormLabel>
                  <FormControl>
                    <Input placeholder="e.g. Type 2 Diabetes, Hypertension" {...field} className="h-10" />
                  </FormControl>
                  <FormMessage />
                </FormItem>
              )}
            />

            <FormField
              control={form.control}
              name="current_medications"
              render={({ field }) => (
                <FormItem>
                  <FormLabel className="text-xs font-semibold">Current Regular Medications</FormLabel>
                  <FormControl>
                    <Input placeholder="e.g. Metformin 500mg, Telmisartan 40mg" {...field} className="h-10" />
                  </FormControl>
                  <FormMessage />
                </FormItem>
              )}
            />
          </Card>

          {formError && (
            <div
              role="alert"
              className="p-4 rounded-lg bg-destructive/10 border border-destructive/25 text-destructive text-sm flex items-center gap-3"
            >
              <AlertCircle className="h-5 w-5 shrink-0" aria-hidden="true" />
              <span>{formError}</span>
            </div>
          )}

          <div className="flex items-center justify-end gap-3 pt-2">
            <Button type="button" variant="outline" asChild className="h-10">
              <Link href="/patients">Cancel</Link>
            </Button>

            <Button
              type="submit"
              variant="default"
              disabled={createMutation.isPending}
              className="font-semibold h-10 px-6"
            >
              {createMutation.isPending ? (
                <>
                  <Loader2 className="mr-2 h-4 w-4 animate-spin" aria-hidden="true" />
                  Saving...
                </>
              ) : (
                <>
                  <UserPlus className="mr-2 h-4 w-4" aria-hidden="true" />
                  Save Patient Record
                </>
              )}
            </Button>
          </div>
        </form>
      </Form>
    </div>
  );
}
