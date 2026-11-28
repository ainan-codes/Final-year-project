"use client";

import { useState, useEffect } from "react";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";
import { useAuthStore } from "@/stores/authStore";
import { useUIStore } from "@/stores/uiStore";
import { useAuth } from "@/hooks/useAuth";
import { authApi } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Card } from "@/components/ui/card";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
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
import { Badge } from "@/components/ui/badge";
import {
  Loader2,
  User,
  Lock,
  Palette,
  Mic,
  ShieldCheck,
  CheckCircle2,
  AlertCircle,
} from "lucide-react";
import { getInitials } from "@/lib/utils";

const profileSchema = z.object({
  name: z.string().min(2, "Name must be at least 2 characters"),
  email: z.string().email("Invalid email").optional(),
  phone: z.string().optional(),
  hospital_name: z.string().optional(),
  hospital_address: z.string().optional(),
  qualification: z.string().optional(),
  registration_number: z.string().optional(),
  department: z.string().optional(),
});

const passwordSchema = z
  .object({
    currentPassword: z.string().min(1, "Current password is required"),
    newPassword: z
      .string()
      .min(8, "Password must be at least 8 characters")
      .regex(
        /^(?=.*[a-z])(?=.*[A-Z])(?=.*\d)(?=.*[!@#$%^&*(),.?":{}|<>])/,
        "Include uppercase, lowercase, number, and special character"
      ),
    confirmPassword: z.string(),
  })
  .refine((data) => data.newPassword === data.confirmPassword, {
    message: "Passwords do not match",
    path: ["confirmPassword"],
  });

type ProfileFormValues = z.infer<typeof profileSchema>;
type PasswordFormValues = z.infer<typeof passwordSchema>;

export default function SettingsPage() {
  const { user, updateUser } = useAuthStore();
  const { theme, setTheme } = useUIStore();
  const { changePassword, isChangingPassword, changePasswordError } = useAuth();

  const [profileSaving, setProfileSaving] = useState(false);
  const [profileSuccess, setProfileSuccess] = useState(false);
  const [profileError, setProfileError] = useState<string | null>(null);
  const [passwordSuccess, setPasswordSuccess] = useState(false);
  const [defaultLanguage, setDefaultLanguage] = useState("hi");

  useEffect(() => {
    try {
      const savedLang = localStorage.getItem("medilab-default-language");
      if (savedLang) setDefaultLanguage(savedLang);
    } catch {
      // ignore storage errors
    }
  }, []);

  const profileForm = useForm<ProfileFormValues>({
    resolver: zodResolver(profileSchema),
    defaultValues: {
      name: user?.name || "",
      email: user?.email || "",
      phone: user?.phone || "",
      hospital_name: user?.hospital_name || "",
      hospital_address: user?.hospital_address || "",
      qualification: user?.qualification || "",
      registration_number: user?.registration_number || "",
      department: user?.department || "",
    },
  });

  useEffect(() => {
    if (user) {
      profileForm.reset({
        name: user.name || "",
        email: user.email || "",
        phone: user.phone || "",
        hospital_name: user.hospital_name || "",
        hospital_address: user.hospital_address || "",
        qualification: user.qualification || "",
        registration_number: user.registration_number || "",
        department: user.department || "",
      });
    }
  }, [user, profileForm]);

  const passwordForm = useForm<PasswordFormValues>({
    resolver: zodResolver(passwordSchema),
    defaultValues: {
      currentPassword: "",
      newPassword: "",
      confirmPassword: "",
    },
  });

  const onProfileSubmit = async (data: ProfileFormValues) => {
    setProfileSaving(true);
    setProfileError(null);
    setProfileSuccess(false);
    try {
      const updated = await authApi.updateProfile({
        name: data.name.trim(),
        phone: data.phone?.trim() || undefined,
        hospital_name: data.hospital_name?.trim() || undefined,
        hospital_address: data.hospital_address?.trim() || undefined,
        qualification: data.qualification?.trim() || undefined,
        registration_number: data.registration_number?.trim() || undefined,
        department: data.department?.trim() || undefined,
      });
      updateUser(updated);
      setProfileSuccess(true);
      setTimeout(() => setProfileSuccess(false), 4000);
    } catch (err: any) {
      setProfileError(err?.response?.data?.detail || err?.message || "Failed to save profile");
    } finally {
      setProfileSaving(false);
    }
  };

  const onPasswordSubmit = async (data: PasswordFormValues) => {
    setPasswordSuccess(false);
    try {
      await authApi.changePassword(data.currentPassword, data.newPassword);
      passwordForm.reset();
      setPasswordSuccess(true);
      setTimeout(() => setPasswordSuccess(false), 4000);
    } catch {
      // handled by mutation hook or error banner if used
      changePassword({
        currentPassword: data.currentPassword,
        newPassword: data.newPassword,
      });
    }
  };

  const handleLanguageChange = (lang: string) => {
    setDefaultLanguage(lang);
    try {
      localStorage.setItem("medilab-default-language", lang);
    } catch {
      // ignore
    }
  };

  return (
    <div className="max-w-4xl mx-auto space-y-6 pb-16">
      <div className="p-6 rounded-xl bg-card border border-border shadow-paper">
        <p className="text-xs font-semibold uppercase tracking-wider text-primary">
          Clinician Preferences
        </p>
        <h1 className="text-2xl font-bold tracking-tight text-foreground mt-0.5">
          Clinic &amp; Account Settings
        </h1>
        <p className="text-sm text-muted-foreground mt-0.5">
          Manage letterhead credentials, default consultation language, security, and display theme
        </p>
      </div>

      <Tabs defaultValue="profile" className="space-y-5">
        <TabsList className="p-1 bg-card border border-border h-auto flex-wrap justify-start">
          <TabsTrigger value="profile" className="px-4 py-2 font-semibold text-xs gap-2">
            <User className="h-3.5 w-3.5" aria-hidden="true" />
            Clinician Profile
          </TabsTrigger>
          <TabsTrigger value="speech" className="px-4 py-2 font-semibold text-xs gap-2">
            <Mic className="h-3.5 w-3.5" aria-hidden="true" />
            Consultation Audio
          </TabsTrigger>
          <TabsTrigger value="security" className="px-4 py-2 font-semibold text-xs gap-2">
            <Lock className="h-3.5 w-3.5" aria-hidden="true" />
            Password &amp; Access
          </TabsTrigger>
          <TabsTrigger value="appearance" className="px-4 py-2 font-semibold text-xs gap-2">
            <Palette className="h-3.5 w-3.5" aria-hidden="true" />
            Display Theme
          </TabsTrigger>
        </TabsList>

        {/* Profile Tab */}
        <TabsContent value="profile">
          <Card className="p-6 md:p-7 space-y-6">
            <div className="flex items-center gap-4 pb-5 border-b border-border">
              <div className="flex h-16 w-16 shrink-0 items-center justify-center rounded-xl bg-primary text-primary-foreground text-xl font-bold">
                {user?.name ? getInitials(user.name) : "DR"}
              </div>
              <div className="space-y-1">
                <h2 className="font-bold text-lg text-foreground">{user?.name || "Clinician"}</h2>
                <p className="text-xs text-muted-foreground">
                  {user?.hospital_name || "OPD Clinic"}
                  {user?.qualification ? ` • ${user.qualification}` : ""}
                </p>
                <Badge variant="success" className="text-[11px]">
                  <ShieldCheck className="h-3 w-3 mr-1" aria-hidden="true" />
                  Letterhead Signature Active
                </Badge>
              </div>
            </div>

            {profileSuccess && (
              <div className="p-3 rounded-lg bg-[#ECFDF3] border border-[#ABEFC6] text-[#067647] text-xs font-medium flex items-center gap-2">
                <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
                Profile saved. Future printed reports and letterheads will use these updated details.
              </div>
            )}

            {profileError && (
              <div role="alert" className="p-3 rounded-lg bg-destructive/10 border border-destructive/20 text-destructive text-xs font-medium flex items-center gap-2">
                <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
                {profileError}
              </div>
            )}

            <Form {...profileForm}>
              <form onSubmit={profileForm.handleSubmit(onProfileSubmit)} className="space-y-4">
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                  <FormField
                    control={profileForm.control}
                    name="name"
                    render={({ field }) => (
                      <FormItem>
                        <FormLabel className="text-xs font-semibold">Doctor Full Name</FormLabel>
                        <FormControl>
                          <Input placeholder="Dr. Rajesh Sharma" {...field} className="h-10" />
                        </FormControl>
                        <FormMessage />
                      </FormItem>
                    )}
                  />
                  <FormField
                    control={profileForm.control}
                    name="qualification"
                    render={({ field }) => (
                      <FormItem>
                        <FormLabel className="text-xs font-semibold">Qualifications</FormLabel>
                        <FormControl>
                          <Input placeholder="MBBS, MD (Medicine)" {...field} className="h-10" />
                        </FormControl>
                        <FormMessage />
                      </FormItem>
                    )}
                  />
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                  <FormField
                    control={profileForm.control}
                    name="registration_number"
                    render={({ field }) => (
                      <FormItem>
                        <FormLabel className="text-xs font-semibold">Medical Registration No.</FormLabel>
                        <FormControl>
                          <Input placeholder="DMC-74192" {...field} className="h-10 font-mono" />
                        </FormControl>
                        <FormMessage />
                      </FormItem>
                    )}
                  />
                  <FormField
                    control={profileForm.control}
                    name="department"
                    render={({ field }) => (
                      <FormItem>
                        <FormLabel className="text-xs font-semibold">Department</FormLabel>
                        <FormControl>
                          <Input placeholder="General Medicine" {...field} className="h-10" />
                        </FormControl>
                        <FormMessage />
                      </FormItem>
                    )}
                  />
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                  <FormField
                    control={profileForm.control}
                    name="hospital_name"
                    render={({ field }) => (
                      <FormItem>
                        <FormLabel className="text-xs font-semibold">Clinic / Hospital Name</FormLabel>
                        <FormControl>
                          <Input placeholder="City Multispecialty Clinic" {...field} className="h-10" />
                        </FormControl>
                        <FormDescription className="text-xs">
                          Printed at the top of generated prescriptions.
                        </FormDescription>
                        <FormMessage />
                      </FormItem>
                    )}
                  />
                  <FormField
                    control={profileForm.control}
                    name="phone"
                    render={({ field }) => (
                      <FormItem>
                        <FormLabel className="text-xs font-semibold">Clinic Contact Number</FormLabel>
                        <FormControl>
                          <Input placeholder="+91 98765 43210" {...field} className="h-10 font-mono" />
                        </FormControl>
                        <FormMessage />
                      </FormItem>
                    )}
                  />
                </div>

                <FormField
                  control={profileForm.control}
                  name="hospital_address"
                  render={({ field }) => (
                    <FormItem>
                      <FormLabel className="text-xs font-semibold">Clinic Address</FormLabel>
                      <FormControl>
                        <Input placeholder="Street, City, PIN" {...field} className="h-10" />
                      </FormControl>
                      <FormMessage />
                    </FormItem>
                  )}
                />

                <FormField
                  control={profileForm.control}
                  name="email"
                  render={({ field }) => (
                    <FormItem>
                      <FormLabel className="text-xs font-semibold">Login Email</FormLabel>
                      <FormControl>
                        <Input disabled {...field} className="h-10 bg-muted/50 cursor-not-allowed" />
                      </FormControl>
                      <FormMessage />
                    </FormItem>
                  )}
                />

                <div className="flex justify-end pt-2">
                  <Button type="submit" disabled={profileSaving} className="font-semibold px-6">
                    {profileSaving && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                    Save Profile Changes
                  </Button>
                </div>
              </form>
            </Form>
          </Card>
        </TabsContent>

        {/* Consultation Audio Tab */}
        <TabsContent value="speech">
          <Card className="p-6 md:p-7 space-y-5">
            <div>
              <h2 className="font-bold text-base text-foreground">Default Speech Capture Preferences</h2>
              <p className="text-xs text-muted-foreground mt-0.5">
                Configure your default consultation language when opening the recording workspace
              </p>
            </div>

            <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 p-4 rounded-lg border border-border bg-background">
              <div>
                <p className="text-sm font-semibold text-foreground">Default Consultation Language</p>
                <p className="text-xs text-muted-foreground">
                  Pre-selected automatically in the Consultation view
                </p>
              </div>
              <Select value={defaultLanguage} onValueChange={handleLanguageChange}>
                <SelectTrigger className="w-56 h-10 text-xs">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="en">English (Standard)</SelectItem>
                  <SelectItem value="hinglish">Hindi + English (Hinglish)</SelectItem>
                  <SelectItem value="hi">Hindi (हिन्दी)</SelectItem>
                  <SelectItem value="auto">Auto-Detect (Multilingual)</SelectItem>
                  <SelectItem value="ta">Tamil (தமிழ்)</SelectItem>
                  <SelectItem value="te">Telugu (తెలుగు)</SelectItem>
                  <SelectItem value="bn">Bengali (বাংলা)</SelectItem>
                  <SelectItem value="mr">Marathi (मराठी)</SelectItem>
                  <SelectItem value="gu">Gujarati (ગુજરાતી)</SelectItem>
                  <SelectItem value="kn">Kannada (ಕನ್ನಡ)</SelectItem>
                  <SelectItem value="ml">Malayalam (മലയാളം)</SelectItem>
                  <SelectItem value="pa">Punjabi (ਪੰਜਾਬੀ)</SelectItem>
                </SelectContent>
              </Select>
            </div>

            <div className="flex items-center justify-between p-4 rounded-lg border border-border bg-background">
              <div>
                <p className="text-sm font-semibold text-foreground">Strict Spoken-Only Extraction</p>
                <p className="text-xs text-muted-foreground">
                  Only documents diagnoses, vitals, and medications explicitly stated during the visit
                </p>
              </div>
              <Badge variant="success">Enforced</Badge>
            </div>
          </Card>
        </TabsContent>

        {/* Security Tab */}
        <TabsContent value="security">
          <Card className="p-6 md:p-7 space-y-5">
            <div>
              <h2 className="font-bold text-base text-foreground">Update Account Password</h2>
              <p className="text-xs text-muted-foreground mt-0.5">
                Protect clinician login access to patient charts
              </p>
            </div>

            {passwordSuccess && (
              <div className="p-3 rounded-lg bg-[#ECFDF3] border border-[#ABEFC6] text-[#067647] text-xs font-medium flex items-center gap-2">
                <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
                Password updated successfully.
              </div>
            )}

            <Form {...passwordForm}>
              <form onSubmit={passwordForm.handleSubmit(onPasswordSubmit)} className="space-y-4 max-w-md">
                {changePasswordError && (
                  <div role="alert" className="p-3 rounded-lg bg-destructive/10 text-destructive text-xs font-medium">
                    {changePasswordError.message || "Failed to update password"}
                  </div>
                )}

                <FormField
                  control={passwordForm.control}
                  name="currentPassword"
                  render={({ field }) => (
                    <FormItem>
                      <FormLabel className="text-xs font-semibold">Current Password</FormLabel>
                      <FormControl>
                        <Input type="password" {...field} className="h-10" />
                      </FormControl>
                      <FormMessage />
                    </FormItem>
                  )}
                />
                <FormField
                  control={passwordForm.control}
                  name="newPassword"
                  render={({ field }) => (
                    <FormItem>
                      <FormLabel className="text-xs font-semibold">New Password</FormLabel>
                      <FormControl>
                        <Input type="password" {...field} className="h-10" />
                      </FormControl>
                      <FormDescription className="text-xs">
                        Min 8 chars with uppercase, lowercase, number, and special character.
                      </FormDescription>
                      <FormMessage />
                    </FormItem>
                  )}
                />
                <FormField
                  control={passwordForm.control}
                  name="confirmPassword"
                  render={({ field }) => (
                    <FormItem>
                      <FormLabel className="text-xs font-semibold">Confirm New Password</FormLabel>
                      <FormControl>
                        <Input type="password" {...field} className="h-10" />
                      </FormControl>
                      <FormMessage />
                    </FormItem>
                  )}
                />

                <Button type="submit" disabled={isChangingPassword} className="font-semibold">
                  {isChangingPassword && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                  Update Password
                </Button>
              </form>
            </Form>
          </Card>
        </TabsContent>

        {/* Appearance Tab */}
        <TabsContent value="appearance">
          <Card className="p-6 md:p-7 space-y-5">
            <div>
              <h2 className="font-bold text-base text-foreground">Workspace Display Theme</h2>
              <p className="text-xs text-muted-foreground mt-0.5">
                Persists across sessions for daytime OPD or night-shift lighting
              </p>
            </div>

            <div className="grid gap-4 sm:grid-cols-3">
              {[
                {
                  id: "light" as const,
                  title: "Daylight Paper",
                  desc: "Warm alabaster paper to reduce fluorescent glare",
                  preview: <div className="h-14 bg-[#F6F5F0] border border-[#E0DDD4] rounded-lg mb-3" />,
                },
                {
                  id: "dark" as const,
                  title: "Night Shift",
                  desc: "Low-glare charcoal canvas for dim rooms",
                  preview: <div className="h-14 bg-[#181B18] border border-[#2C302B] rounded-lg mb-3" />,
                },
                {
                  id: "system" as const,
                  title: "System Default",
                  desc: "Matches your operating system preference",
                  preview: (
                    <div className="flex h-14 rounded-lg border border-border overflow-hidden mb-3">
                      <div className="w-1/2 bg-[#F6F5F0]" />
                      <div className="w-1/2 bg-[#181B18]" />
                    </div>
                  ),
                },
              ].map((opt) => (
                <button
                  key={opt.id}
                  type="button"
                  onClick={() => setTheme(opt.id)}
                  className={`p-4 rounded-xl border text-left transition-colors ${theme === opt.id
                    ? "border-primary ring-2 ring-primary/20 bg-accent/40"
                    : "border-border bg-card hover:border-primary/40"
                    }`}
                >
                  {opt.preview}
                  <p className="font-semibold text-sm text-foreground">{opt.title}</p>
                  <p className="text-[11px] text-muted-foreground mt-0.5">{opt.desc}</p>
                </button>
              ))}
            </div>
          </Card>
        </TabsContent>
      </Tabs>
    </div>
  );
}
