"use client";

import { Suspense } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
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
import {
  Loader2,
  CheckCircle2,
  Mail,
  Lock,
  ArrowRight,
  Stethoscope,
  UserCheck,
  ShieldCheck,
} from "lucide-react";

const loginSchema = z.object({
  username: z.string().min(1, "Email is required").email("Enter a valid email address"),
  password: z.string().min(1, "Password is required"),
});

type LoginFormValues = z.infer<typeof loginSchema>;

function LoginForm() {
  const searchParams = useSearchParams();
  const registered = searchParams.get("registered");
  const { login, isLoggingIn, loginError } = useAuth();

  const form = useForm<LoginFormValues>({
    resolver: zodResolver(loginSchema),
    defaultValues: {
      username: "",
      password: "",
    },
  });

  const onSubmit = (data: LoginFormValues) => {
    login({
      username: data.username.trim().toLowerCase(),
      password: data.password,
    });
  };

  const handleDemoLogin = () => {
    form.setValue("username", "doctor@hospital.com");
    form.setValue("password", "DoctorPass123!");
    login({
      username: "doctor@hospital.com",
      password: "DoctorPass123!",
    });
  };

  return (
    <div className="w-full max-w-4xl grid md:grid-cols-2 rounded-xl border border-border bg-card shadow-paper overflow-hidden">
      {/* Left Clinical Heritage Panel */}
      <div className="hidden md:flex flex-col justify-between p-9 bg-primary text-primary-foreground">
        <div className="space-y-3">
          <div className="inline-flex items-center gap-1.5 rounded-md border border-primary-foreground/25 bg-primary-foreground/10 px-2.5 py-1 text-xs font-medium">
            <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Clinician Workspace</span>
          </div>
          <h1 className="text-2xl font-bold tracking-tight leading-snug">
            Focused consultations.
            <br />
            Clear patient records.
          </h1>
          <p className="text-sm opacity-90 leading-relaxed">
            Access your outpatient patient queue, voice consultation notes, and verified prescription generator.
          </p>
        </div>

        <div className="p-4 rounded-lg bg-primary-foreground/10 border border-primary-foreground/15 space-y-2">
          <p className="text-xs leading-relaxed opacity-95">
            &ldquo;Having bilingual dosage advice and clean clinic letterheads ready right after talking with the patient saves hours every week.&rdquo;
          </p>
          <div className="flex items-center gap-2 pt-1 text-xs font-semibold">
            <Stethoscope className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Outpatient General Medicine</span>
          </div>
        </div>
      </div>

      {/* Right Login Form */}
      <div className="p-8 sm:p-10 flex flex-col justify-center space-y-6">
        <div>
          <h2 className="text-2xl font-bold text-foreground">Doctor Sign In</h2>
          <p className="text-xs text-muted-foreground mt-1">
            Sign in to access your patient registry and consultation workspace
          </p>
        </div>

        {registered && (
          <div className="p-3 rounded-lg bg-accent border border-primary/25 text-accent-foreground text-xs font-medium flex items-center gap-2">
            <CheckCircle2 className="h-4 w-4 shrink-0 text-primary" aria-hidden="true" />
            Account created successfully. Sign in below to continue.
          </div>
        )}

        <Button
          type="button"
          variant="outline"
          onClick={handleDemoLogin}
          disabled={isLoggingIn}
          className="w-full border-dashed border-primary/50 text-primary hover:bg-accent font-semibold h-10 text-xs"
        >
          <UserCheck className="mr-2 h-4 w-4" aria-hidden="true" />
          Use Demo Doctor Account
        </Button>

        <div className="relative flex items-center justify-center">
          <div className="absolute inset-0 flex items-center">
            <span className="w-full border-t border-border" />
          </div>
          <span className="relative bg-card px-3 text-[11px] uppercase tracking-wider text-muted-foreground">
            Or email &amp; password
          </span>
        </div>

        <Form {...form}>
          <form onSubmit={form.handleSubmit(onSubmit)} noValidate className="space-y-4">
            {loginError && (
              <div
                role="alert"
                className="p-3 rounded-lg bg-destructive/10 border border-destructive/20 text-destructive text-xs font-medium"
              >
                {loginError.message || "Incorrect email or password"}
              </div>
            )}

            <FormField
              control={form.control}
              name="username"
              render={({ field }) => (
                <FormItem>
                  <FormLabel className="text-xs font-semibold text-foreground">
                    Clinician Email
                  </FormLabel>
                  <div className="relative">
                    <Mail className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-muted-foreground" aria-hidden="true" />
                    <FormControl>
                      <Input
                        type="email"
                        placeholder="doctor@hospital.com"
                        autoComplete="email"
                        {...field}
                        className="pl-9 h-10"
                      />
                    </FormControl>
                  </div>
                  <FormMessage />
                </FormItem>
              )}
            />

            <FormField
              control={form.control}
              name="password"
              render={({ field }) => (
                <FormItem>
                  <FormLabel className="text-xs font-semibold text-foreground">
                    Password
                  </FormLabel>
                  <div className="relative">
                    <Lock className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-muted-foreground" aria-hidden="true" />
                    <FormControl>
                      <Input
                        type="password"
                        placeholder="••••••••"
                        autoComplete="current-password"
                        {...field}
                        className="pl-9 h-10"
                      />
                    </FormControl>
                  </div>
                  <FormMessage />
                </FormItem>
              )}
            />

            <Button
              type="submit"
              variant="default"
              className="w-full font-semibold h-10"
              disabled={isLoggingIn}
            >
              {isLoggingIn ? (
                <Loader2 className="mr-2 h-4 w-4 animate-spin" aria-hidden="true" />
              ) : (
                <ArrowRight className="mr-2 h-4 w-4" aria-hidden="true" />
              )}
              Sign In
            </Button>
          </form>
        </Form>

        <p className="text-center text-xs text-muted-foreground">
          New clinician?{" "}
          <Link href="/register" className="text-primary font-semibold hover:underline">
            Create Account
          </Link>
        </p>
      </div>
    </div>
  );
}

export default function LoginPage() {
  return (
    <Suspense fallback={<div className="p-8 text-sm text-muted-foreground">Loading sign in...</div>}>
      <LoginForm />
    </Suspense>
  );
}
