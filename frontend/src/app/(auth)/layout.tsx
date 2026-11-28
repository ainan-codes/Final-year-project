import { ShieldCheck } from "lucide-react";
import { Logo } from "@/components/brand/Logo";

export default function AuthLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <div className="min-h-screen bg-background text-foreground flex flex-col justify-between">
      <header className="px-6 h-16 flex items-center justify-between border-b border-border bg-card">
        <Logo size="sm" href="/" subtitle="Clinic Portal" />

        <div className="flex items-center gap-2 text-xs font-medium text-muted-foreground">
          <ShieldCheck className="h-4 w-4 text-primary" aria-hidden="true" />
          <span>Encrypted Clinical Session</span>
        </div>
      </header>

      <main className="flex-1 flex items-center justify-center p-4 sm:p-6">
        {children}
      </main>

      <footer className="py-4 px-6 text-center text-xs text-muted-foreground border-t border-border bg-card">
        &copy; {new Date().getFullYear()} MediLab Outpatient Charting &amp; Prescriptions
      </footer>
    </div>
  );
}
