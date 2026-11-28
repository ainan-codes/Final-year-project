"use client";

import Link from "next/link";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";
import { useAuth } from "@/hooks/useAuth";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Form,
  FormControl,
  FormField,
  FormItem,
  FormLabel,
  FormMessage,
} from "@/components/ui/form";
import { Loader2, ArrowRight, ShieldCheck } from "lucide-react";

const registerSchema = z
  .object({
    name: z.string().min(2, "Name must be at least 2 characters"),
    email: z.string().email("Invalid email address"),
    password: z
      .string()
      .min(8, "Password must be at least 8 characters")
      .regex(
        /^(?=.*[a-z])(?=.*[A-Z])(?=.*\d)(?=.*[!@#$%^&*(),.?":{}|<>])/,
        "Include uppercase, lowercase, number, and special character"
      ),
    confirmPassword: z.string(),
    phone: z.string().optional(),
    hospital_name: z.string().optional(),
    qualification: z.string().optional(),
  })
  .refine((data) => data.password === data.confirmPassword, {
    message: "Passwords do not match",
    path: ["confirmPassword"],
  });

type RegisterFormValues = z.infer<typeof registerSchema>;

export default function RegisterPage() {
  const { register, isRegistering, registerError } = useAuth();

  const form = useForm<RegisterFormValues>({
    resolver: zodResolver(registerSchema),
    defaultValues: {
      name: "",
      email: "",
      password: "",
      confirmPassword: "",
      phone: "",
      hospital_name: "",
      qualification: "",
    },
  });

  const onSubmit = (data: RegisterFormValues) => {
    const { confirmPassword: _confirmPassword, ...registerData } = data;
    register({
      ...registerData,
      email: registerData.email.trim().toLowerCase(),
      phone: registerData.phone?.trim() || undefined,
      hospital_name: registerData.hospital_name?.trim() || undefined,
      qualification: registerData.qualification?.trim() || undefined,
    });
  };

  return (
    <div className="w-full max-w-4xl grid md:grid-cols-2 rounded-xl border border-border bg-card shadow-paper overflow-hidden my-6">
      {/* Left Panel */}
      <div className="hidden md:flex flex-col justify-between p-9 bg-primary text-primary-foreground">
        <div className="space-y-3">
          <div className="inline-flex items-center gap-1.5 rounded-md border border-primary-foreground/25 bg-primary-foreground/10 px-2.5 py-1 text-xs font-medium">
            <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Clinic Onboarding</span>
          </div>
          <h1 className="text-2xl font-bold tracking-tight leading-snug">
            Set up your outpatient documentation desk.
          </h1>
          <p className="text-sm opacity-90 leading-relaxed">
            Your clinic name and qualifications automatically populate printed prescriptions, patient care notes, and QR verification records.
          </p>
        </div>

        <div className="p-4 rounded-lg bg-primary-foreground/10 border border-primary-foreground/15 space-y-1.5 text-xs">
          <p className="font-semibold">Local-First Privacy</p>
          <p className="opacity-90 leading-relaxed">
            Patient records and audio transcription stay inside your local clinic database and encrypted storage.
          </p>
        </div>
      </div>

      {/* Right Registration Form */}
      <div className="p-8 sm:p-10 flex flex-col justify-center space-y-5">
        <div>
          <h2 className="text-2xl font-bold text-foreground">Register Doctor Account</h2>
          <p className="text-xs text-muted-foreground mt-0.5">
            Create your clinician account for MediLab
          </p>
        </div>

        <Form {...form}>
          <form onSubmit={form.handleSubmit(onSubmit)} noValidate className="space-y-3.5">
            {registerError && (
              <div
                role="alert"
                className="p-3 rounded-lg bg-destructive/10 border border-destructive/20 text-destructive text-xs font-medium"
              >
                {registerError.message || "Registration failed. Please verify your details."}
              </div>
            )}

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <FormField
                control={form.control}
                name="name"
                render={({ field }) => (
                  <FormItem>
                    <FormLabel className="text-xs font-semibold text-foreground">Doctor Full Name *</FormLabel>
                    <FormControl>
                      <Input placeholder="Dr. Rajesh Sharma" {...field} className="h-10" />
                    </FormControl>
                    <FormMessage />
                  </FormItem>
                )}
              />

              <FormField
                control={form.control}
                name="qualification"
                render={({ field }) => (
                  <FormItem>
                    <FormLabel className="text-xs font-semibold text-foreground">Qualification</FormLabel>
                    <FormControl>
                      <Input placeholder="MBBS, MD" {...field} className="h-10" />
                    </FormControl>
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
                  <FormLabel className="text-xs font-semibold text-foreground">Email Address *</FormLabel>
                  <FormControl>
                    <Input
                      type="email"
                      placeholder="doctor@hospital.com"
                      autoComplete="email"
                      {...field}
                      className="h-10"
                    />
                  </FormControl>
                  <FormMessage />
                </FormItem>
              )}
            />

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <FormField
                control={form.control}
                name="password"
                render={({ field }) => (
                  <FormItem>
                    <FormLabel className="text-xs font-semibold text-foreground">Password *</FormLabel>
                    <FormControl>
                      <Input
                        type="password"
                        autoComplete="new-password"
                        placeholder="••••••••"
                        {...field}
                        className="h-10"
                      />
                    </FormControl>
                    <FormMessage />
                  </FormItem>
                )}
              />

              <FormField
                control={form.control}
                name="confirmPassword"
                render={({ field }) => (
                  <FormItem>
                    <FormLabel className="text-xs font-semibold text-foreground">Confirm *</FormLabel>
                    <FormControl>
                      <Input
                        type="password"
                        autoComplete="new-password"
                        placeholder="••••••••"
                        {...field}
                        className="h-10"
                      />
                    </FormControl>
                    <FormMessage />
                  </FormItem>
                )}
              />
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <FormField
                control={form.control}
                name="hospital_name"
                render={({ field }) => (
                  <FormItem>
                    <FormLabel className="text-xs font-semibold text-foreground">Hospital / Clinic</FormLabel>
                    <FormControl>
                      <Input placeholder="City OPD Clinic" {...field} className="h-10" />
                    </FormControl>
                    <FormMessage />
                  </FormItem>
                )}
              />

              <FormField
                control={form.control}
                name="phone"
                render={({ field }) => (
                  <FormItem>
                    <FormLabel className="text-xs font-semibold text-foreground">Mobile Phone</FormLabel>
                    <FormControl>
                      <Input placeholder="+91 98765 43210" {...field} className="h-10 font-mono" />
                    </FormControl>
                    <FormMessage />
                  </FormItem>
                )}
              />
            </div>

            <Button
              type="submit"
              variant="default"
              className="w-full font-semibold h-10 mt-2"
              disabled={isRegistering}
            >
              {isRegistering ? (
                <Loader2 className="mr-2 h-4 w-4 animate-spin" aria-hidden="true" />
              ) : (
                <ArrowRight className="mr-2 h-4 w-4" aria-hidden="true" />
              )}
              Create Account
            </Button>
          </form>
        </Form>

        <p className="text-center text-xs text-muted-foreground">
          Already registered?{" "}
          <Link href="/login" className="text-primary font-semibold hover:underline">
            Sign In
          </Link>
        </p>
      </div>
    </div>
  );
}
