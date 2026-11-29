"use client";

import { useState, useEffect } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { useAuthStore } from "@/stores/authStore";
import { useUIStore } from "@/stores/uiStore";
import { useAuth } from "@/hooks/useAuth";
import { usePatientSearch } from "@/hooks/usePatients";
import { useReports } from "@/hooks/useReports";
import { useDebounce } from "@/hooks/useDebounce";
import { recordingApi } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  Menu,
  User,
  Settings,
  LogOut,
  Bell,
  ChevronDown,
  Search,
  Plus,
  Mic,
  Sun,
  Moon,
  FileText,
  Users,
  BarChart3,
  Stethoscope,
  ArrowRight,
  Cpu,
} from "lucide-react";
import { getInitials, formatPhone, formatDateTime } from "@/lib/utils";

export function Header() {
  const router = useRouter();
  const pathname = usePathname();
  const { user } = useAuthStore();
  const { toggleSidebar, theme, setTheme } = useUIStore();
  const { logout } = useAuth();

  const [globalSearch, setGlobalSearch] = useState("");
  const [commandOpen, setCommandOpen] = useState(false);
  const [paletteQuery, setPaletteQuery] = useState("");
  const debouncedPaletteQuery = useDebounce(paletteQuery, 200);

  const { data: engineStatus } = useQuery({
    queryKey: ["recording", "engine-status"],
    queryFn: () => recordingApi.getEngineStatus(),
    staleTime: 60_000,
    retry: false,
  });

  const { data: palettePatients } = usePatientSearch(debouncedPaletteQuery);
  const { data: recentReports } = useReports({ limit: 4 });

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setCommandOpen((open) => !open);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  const handleSearchSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (globalSearch.trim()) {
      router.push(`/patients?search=${encodeURIComponent(globalSearch.trim())}`);
    }
  };

  const toggleLightDark = () => {
    if (theme === "dark") {
      setTheme("light");
    } else {
      setTheme("dark");
    }
  };

  const navigateAndClose = (href: string) => {
    setCommandOpen(false);
    setPaletteQuery("");
    router.push(href);
  };

  const recentReportCount = recentReports?.results?.length ?? 0;

  return (
    <>
      <header className="sticky top-0 z-30 flex h-16 items-center justify-between gap-4 border-b border-border bg-card px-4 md:px-8">
        {/* Left: Mobile toggle & Global Search */}
        <div className="flex items-center gap-3 min-w-0">
          <Button
            variant="outline"
            size="iconSm"
            className="md:hidden"
            onClick={toggleSidebar}
            aria-label="Toggle navigation menu"
          >
            <Menu className="h-4 w-4" aria-hidden="true" />
          </Button>

          <form
            onSubmit={handleSearchSubmit}
            className="relative hidden sm:flex items-center w-64 md:w-88 lg:w-96"
          >
            <Search
              className="absolute left-3 h-4 w-4 text-muted-foreground pointer-events-none"
              aria-hidden="true"
            />
            <Input
              value={globalSearch}
              onChange={(e) => setGlobalSearch(e.target.value)}
              placeholder="Search patients, phone, or ID..."
              className="pl-9 pr-14 h-9 bg-background text-sm"
              aria-label="Search patients"
            />
            <button
              type="button"
              onClick={() => setCommandOpen(true)}
              className="absolute right-2 hidden lg:inline-flex items-center gap-0.5 rounded border border-border bg-card px-1.5 py-0.5 text-[10px] font-mono text-muted-foreground hover:text-foreground hover:border-primary/40 transition-colors"
              title="Open Quick Navigation (Ctrl+K)"
              aria-label="Open quick navigation shortcut"
            >
              ⌘K
            </button>
          </form>
        </div>

        {/* Right Controls */}
        <div className="flex items-center gap-2.5">
          {/* Live Engine Status Indicator */}
          <div
            className="hidden xl:flex items-center gap-2 rounded-md border border-border bg-background px-2.5 py-1 text-xs font-medium text-muted-foreground whitespace-nowrap shrink-0"
            title={
              engineStatus
                ? `STT: ${engineStatus.stt_engine} (${engineStatus.stt_model}, ${engineStatus.device})${
                    engineStatus.local_model ? ` • Offline STT: ${engineStatus.local_model}` : ""
                  } • LLM: ${engineStatus.extractor_engine || "deterministic"}${
                    engineStatus.fallback_chain?.length
                      ? ` • Cascade: ${engineStatus.fallback_chain.join(" -> ")}`
                      : ""
                  }`
                : "Backend speech & clinical AI status"
            }
          >
            <span
              className={`h-2 w-2 rounded-full ${
                engineStatus?.model_loaded ||
                engineStatus?.offline_ready ||
                engineStatus?.device === "cloud"
                  ? "bg-emerald-600 dark:bg-emerald-400"
                  : engineStatus
                  ? "bg-amber-500"
                  : "bg-stone-400"
              }`}
            />
            <Cpu className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
            <span className="font-mono text-[11px] text-foreground">
              {engineStatus
                ? `Whisper ${engineStatus.stt_model} (${engineStatus.device.toUpperCase()}) • ${
                    engineStatus.ollama_available && engineStatus.ollama_model
                      ? `Ollama ${engineStatus.ollama_model}`
                      : engineStatus.extractor_engine?.startsWith("groq-")
                      ? "Groq LLM"
                      : engineStatus.extractor_engine?.startsWith("gemini-")
                      ? "Gemini LLM"
                      : "Local Rules"
                  }`
                : "Local Demo Mode"}
            </span>
          </div>

          <Button
            variant="outline"
            size="sm"
            asChild
            className="hidden sm:flex gap-1.5 text-xs h-9"
          >
            <Link href="/patients/new">
              <Plus className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
              <span>New Patient</span>
            </Link>
          </Button>

          {!pathname.startsWith("/recording") && (
            <Button variant="outline" size="sm" asChild className="gap-1.5 text-xs h-9 font-semibold border-primary/35 text-primary hover:bg-accent">
              <Link href="/recording">
                <Mic className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Consultation</span>
              </Link>
            </Button>
          )}

          {/* Theme Toggle */}
          <Button
            variant="outline"
            size="iconSm"
            onClick={toggleLightDark}
            className="h-9 w-9"
            aria-label={theme === "dark" ? "Switch to Daylight Clinic theme" : "Switch to Night Shift theme"}
            title={theme === "dark" ? "Daylight Clinic theme" : "Night Shift theme"}
          >
            {theme === "dark" ? (
              <Sun className="h-4 w-4 text-foreground" aria-hidden="true" />
            ) : (
              <Moon className="h-4 w-4 text-muted-foreground" aria-hidden="true" />
            )}
          </Button>

          {/* Recent Activity Dropdown */}
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button
                variant="outline"
                size="iconSm"
                className="relative h-9 w-9"
                aria-label="Recent clinical activity"
              >
                <Bell className="h-4 w-4 text-muted-foreground" aria-hidden="true" />
                {recentReportCount > 0 && (
                  <span className="absolute -top-1 -right-1 flex h-4 min-w-4 px-1 items-center justify-center rounded-full bg-primary text-[10px] font-mono font-semibold text-primary-foreground">
                    {recentReportCount}
                  </span>
                )}
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="w-80 p-2">
              <div className="flex items-center justify-between px-2.5 py-2 border-b border-border">
                <span className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
                  Recent Reports
                </span>
                <Badge variant="outline" className="text-[10px] font-mono">
                  {recentReportCount}
                </Badge>
              </div>
              <div className="py-1 space-y-1">
                {recentReportCount === 0 ? (
                  <p className="px-3 py-4 text-xs text-muted-foreground text-center">
                    No generated reports yet. Start a consultation to create one.
                  </p>
                ) : (
                  recentReports?.results?.slice(0, 4).map((rep) => (
                    <DropdownMenuItem key={rep.id} asChild className="cursor-pointer rounded-md">
                      <Link href={`/reports/${rep.id}`} className="flex flex-col items-start gap-0.5 p-2">
                        <div className="flex items-center justify-between w-full">
                          <span className="text-xs font-mono font-semibold text-foreground">
                            {rep.report_number}
                          </span>
                          <Badge variant="outline" className="text-[10px]">
                            {rep.status}
                          </Badge>
                        </div>
                        <span className="text-[11px] text-muted-foreground truncate w-full">
                          {rep.diagnosis || rep.report_type} • {formatDateTime(rep.created_at)}
                        </span>
                      </Link>
                    </DropdownMenuItem>
                  ))
                )}
              </div>
            </DropdownMenuContent>
          </DropdownMenu>

          {/* Doctor Account Menu */}
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <button
                type="button"
                className="flex items-center gap-2 rounded-lg border border-border bg-background p-1 pr-2.5 hover:bg-muted/60 transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                <div className="flex h-7 w-7 items-center justify-center rounded-md bg-primary text-primary-foreground text-xs font-semibold">
                  {user?.name ? getInitials(user.name) : "DR"}
                </div>
                <div className="hidden flex-col items-start text-left md:flex">
                  <span className="text-xs font-semibold leading-tight text-foreground truncate max-w-[130px]">
                    {user?.name || "Clinician"}
                  </span>
                  <span className="text-[10px] text-muted-foreground truncate max-w-[130px]">
                    {user?.hospital_name || "OPD Clinic"}
                  </span>
                </div>
                <ChevronDown className="h-3.5 w-3.5 text-muted-foreground" aria-hidden="true" />
              </button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="w-60 p-2">
              <DropdownMenuLabel className="p-2">
                <div className="flex flex-col space-y-0.5">
                  <p className="text-xs font-semibold text-foreground">{user?.name || "Clinician"}</p>
                  <p className="text-[11px] text-muted-foreground truncate">{user?.email}</p>
                  {user?.qualification && (
                    <Badge variant="clinical" className="text-[10px] w-fit mt-1">
                      {user.qualification}
                    </Badge>
                  )}
                </div>
              </DropdownMenuLabel>
              <DropdownMenuSeparator />
              <DropdownMenuItem asChild className="cursor-pointer">
                <Link href="/settings" className="flex items-center text-xs font-medium">
                  <Settings className="mr-2 h-4 w-4 text-muted-foreground" aria-hidden="true" />
                  Clinic &amp; Account Settings
                </Link>
              </DropdownMenuItem>
              <DropdownMenuItem asChild className="cursor-pointer">
                <Link href="/patients" className="flex items-center text-xs font-medium">
                  <User className="mr-2 h-4 w-4 text-muted-foreground" aria-hidden="true" />
                  Patient Registry
                </Link>
              </DropdownMenuItem>
              <DropdownMenuSeparator />
              <DropdownMenuItem
                onClick={logout}
                className="cursor-pointer text-xs font-medium text-destructive focus:text-destructive"
              >
                <LogOut className="mr-2 h-4 w-4" aria-hidden="true" />
                Sign Out
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      </header>

      {/* Global Command Palette (Ctrl+K / Cmd+K) */}
      <Dialog open={commandOpen} onOpenChange={setCommandOpen}>
        <DialogContent className="p-0 overflow-hidden max-w-lg">
          <DialogHeader className="px-4 pt-4 pb-3 border-b border-border">
            <DialogTitle className="text-sm font-semibold flex items-center gap-2">
              <Search className="h-4 w-4 text-primary" aria-hidden="true" />
              Quick Clinical Navigation &amp; Patient Lookup
            </DialogTitle>
          </DialogHeader>
          <div className="p-4 space-y-4">
            <Input
              value={paletteQuery}
              onChange={(e) => setPaletteQuery(e.target.value)}
              placeholder="Type patient name, phone, or EHR ID..."
              autoFocus
              className="h-10"
            />

            {debouncedPaletteQuery.length >= 2 && (
              <div className="space-y-1.5">
                <p className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                  Matching Patients
                </p>
                {palettePatients?.results?.length ? (
                  <div className="space-y-1 max-h-44 overflow-y-auto">
                    {palettePatients.results.map((p) => (
                      <button
                        key={p.id}
                        type="button"
                        onClick={() => navigateAndClose(`/patients/${p.id}`)}
                        className="w-full flex items-center justify-between p-2.5 rounded-lg border border-border bg-background hover:bg-accent text-left transition-colors"
                      >
                        <div>
                          <p className="text-xs font-semibold text-foreground">
                            {p.first_name} {p.last_name}
                          </p>
                          <p className="text-[11px] font-mono text-muted-foreground">
                            {p.patient_id} • {formatPhone(p.phone_primary)}
                          </p>
                        </div>
                        <ArrowRight className="h-3.5 w-3.5 text-muted-foreground" aria-hidden="true" />
                      </button>
                    ))}
                  </div>
                ) : (
                  <p className="text-xs text-muted-foreground py-2">
                    No matching patients found.
                  </p>
                )}
              </div>
            )}

            <div className="space-y-1.5">
              <p className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                Quick Actions
              </p>
              <div className="grid grid-cols-2 gap-2">
                {[
                  { label: "Start Consultation", href: "/recording", icon: Stethoscope },
                  { label: "Register Patient", href: "/patients/new", icon: Plus },
                  { label: "Patient Registry", href: "/patients", icon: Users },
                  { label: "Reports & Rx", href: "/reports", icon: FileText },
                  { label: "Practice Metrics", href: "/analytics", icon: BarChart3 },
                  { label: "Clinic Settings", href: "/settings", icon: Settings },
                ].map((action) => (
                  <button
                    key={action.href}
                    type="button"
                    onClick={() => navigateAndClose(action.href)}
                    className="flex items-center gap-2 p-2.5 rounded-lg border border-border bg-card hover:bg-accent text-xs font-medium text-foreground transition-colors text-left"
                  >
                    <action.icon className="h-3.5 w-3.5 text-primary shrink-0" aria-hidden="true" />
                    <span>{action.label}</span>
                  </button>
                ))}
              </div>
            </div>
          </div>
        </DialogContent>
      </Dialog>
    </>
  );
}
