"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useUIStore } from "@/stores/uiStore";
import { cn } from "@/lib/utils";
import { Logo } from "@/components/brand/Logo";
import { Button } from "@/components/ui/button";
import {
  LayoutDashboard,
  Users,
  Mic,
  FileText,
  Settings,
  ChevronLeft,
  X,
  BarChart3,
  Stethoscope,
} from "lucide-react";

interface NavItem {
  title: string;
  href: string;
  icon: React.ComponentType<{ className?: string }>;
}

const navItems: NavItem[] = [
  {
    title: "Overview",
    href: "/dashboard",
    icon: LayoutDashboard,
  },
  {
    title: "Consultation",
    href: "/recording",
    icon: Stethoscope,
  },
  {
    title: "Patients",
    href: "/patients",
    icon: Users,
  },
  {
    title: "Reports & Rx",
    href: "/reports",
    icon: FileText,
  },
  {
    title: "Practice Metrics",
    href: "/analytics",
    icon: BarChart3,
  },
  {
    title: "Settings",
    href: "/settings",
    icon: Settings,
  },
];

export function Sidebar() {
  const pathname = usePathname();
  const { sidebarOpen, sidebarCollapsed, setSidebarOpen, setSidebarCollapsed } =
    useUIStore();

  return (
    <>
      {/* Mobile overlay */}
      {sidebarOpen && (
        <div
          className="fixed inset-0 z-40 bg-black/40 md:hidden transition-opacity"
          onClick={() => setSidebarOpen(false)}
          aria-hidden="true"
        />
      )}

      {/* Sidebar */}
      <aside
        aria-label="Clinical Navigation"
        className={cn(
          "fixed inset-y-0 left-0 z-50 flex flex-col border-r border-border bg-card transition-all duration-200 md:relative md:z-20",
          sidebarOpen ? "translate-x-0" : "-translate-x-full md:translate-x-0",
          sidebarCollapsed ? "w-20" : "w-64"
        )}
      >
        {/* Brand Header */}
        <div className="flex h-16 items-center justify-between border-b border-border px-4">
          <Logo
            size="sm"
            href="/dashboard"
            collapsed={sidebarCollapsed}
            subtitle="OPD Charting"
          />

          {/* Close for mobile */}
          <Button
            variant="ghost"
            size="iconSm"
            className="md:hidden"
            onClick={() => setSidebarOpen(false)}
            aria-label="Close navigation menu"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </Button>

          {/* Collapse toggle for desktop */}
          <Button
            variant="ghost"
            size="iconSm"
            className="hidden md:flex text-muted-foreground hover:text-foreground"
            onClick={() => setSidebarCollapsed(!sidebarCollapsed)}
            title={sidebarCollapsed ? "Expand sidebar" : "Collapse sidebar"}
            aria-label={sidebarCollapsed ? "Expand sidebar" : "Collapse sidebar"}
          >
            <ChevronLeft
              aria-hidden="true"
              className={cn(
                "h-4 w-4 transition-transform duration-150",
                sidebarCollapsed && "rotate-180"
              )}
            />
          </Button>
        </div>

        {/* Quick Action Button */}
        <div className="p-3">
          <Button
            variant="default"
            asChild
            className={cn(
              "w-full justify-center transition-colors font-semibold",
              sidebarCollapsed ? "px-0 h-10 w-10 mx-auto" : "h-10"
            )}
          >
            <Link
              href="/recording"
              onClick={() => setSidebarOpen(false)}
              aria-label="Start new patient consultation"
            >
              <Mic className="h-4 w-4 shrink-0" aria-hidden="true" />
              {!sidebarCollapsed && <span className="ml-2">Start Consultation</span>}
            </Link>
          </Button>
        </div>

        {/* Navigation Items */}
        <nav className="flex-1 space-y-1 px-3 py-2 overflow-y-auto">
          {!sidebarCollapsed && (
            <p className="px-3 pb-1.5 text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
              Clinic Desk
            </p>
          )}

          {navItems.map((item) => {
            const isActive =
              pathname === item.href ||
              (item.href !== "/dashboard" && pathname.startsWith(`${item.href}`));

            return (
              <Link
                key={item.href}
                href={item.href}
                onClick={() => setSidebarOpen(false)}
                className={cn(
                  "group flex items-center gap-3 rounded-lg px-3 py-2.5 text-sm font-medium transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                  isActive
                    ? "bg-primary text-primary-foreground font-semibold"
                    : "text-muted-foreground hover:bg-accent hover:text-accent-foreground",
                  sidebarCollapsed && "justify-center px-0 h-10 w-10 mx-auto"
                )}
                title={sidebarCollapsed ? item.title : undefined}
              >
                <item.icon
                  aria-hidden="true"
                  className={cn(
                    "h-4 w-4 shrink-0",
                    isActive
                      ? "text-primary-foreground"
                      : "text-muted-foreground group-hover:text-accent-foreground"
                  )}
                />

                {!sidebarCollapsed && (
                  <span className="truncate">{item.title}</span>
                )}
              </Link>
            );
          })}
        </nav>

        {/* Grounded Footer Note */}
        <div className="border-t border-border p-3 bg-muted/30">
          <div
            className={cn(
              "flex items-center gap-2 rounded-lg px-2 py-1.5 text-muted-foreground",
              sidebarCollapsed ? "justify-center px-1" : "justify-between"
            )}
          >
            <div className="flex items-center gap-2 min-w-0">
              <span className="inline-flex rounded-full h-2 w-2 bg-emerald-600 dark:bg-emerald-400 shrink-0" />
              {!sidebarCollapsed && (
                <span className="text-xs font-medium text-foreground truncate">
                  Local Clinic Mode
                </span>
              )}
            </div>
            {!sidebarCollapsed && (
              <span className="text-[10px] font-mono text-muted-foreground">
                v0.1
              </span>
            )}
          </div>
        </div>
      </aside>
    </>
  );
}
