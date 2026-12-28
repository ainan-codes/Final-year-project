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
} from "lucide-react";

interface NavItem {
  title: string;
  href: string;
  icon: React.ComponentType<{ className?: string }>;
}

const navItems: NavItem[] = [
  {
    title: "Home",
    href: "/dashboard",
    icon: LayoutDashboard,
  },
  {
    title: "Patients",
    href: "/patients",
    icon: Users,
  },
  {
    title: "Reports",
    href: "/reports",
    icon: FileText,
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
            subtitle="Clinic workspace"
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
              pathname.startsWith("/recording") && "ring-2 ring-primary/30 ring-offset-2 ring-offset-card",
              sidebarCollapsed ? "px-0 h-10 w-10 mx-auto" : "h-10"
            )}
          >
            <Link
              href="/recording"
              onClick={() => setSidebarOpen(false)}
              aria-label="Start new patient consultation"
              aria-current={pathname.startsWith("/recording") ? "page" : undefined}
            >
              <Mic className="h-4 w-4 shrink-0" aria-hidden="true" />
              {!sidebarCollapsed && <span className="ml-2">Start Consultation</span>}
            </Link>
          </Button>
        </div>

        {/* Navigation Items */}
        <nav aria-label="Clinic pages" className="flex-1 space-y-1 px-3 py-2 overflow-y-auto">
          {navItems.map((item) => {
            const isActive =
              pathname === item.href ||
              (item.href !== "/dashboard" && pathname.startsWith(`${item.href}`));

            return (
              <Link
                key={item.href}
                href={item.href}
                aria-current={isActive ? "page" : undefined}
                onClick={() => setSidebarOpen(false)}
                className={cn(
                  "group flex items-center gap-3 rounded-lg px-3 py-2.5 text-sm font-medium transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                  isActive
                    ? "bg-primary text-primary-foreground font-semibold"
                    : "text-muted-foreground hover:bg-muted/50 hover:text-foreground",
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
                      : "text-muted-foreground group-hover:text-foreground"
                  )}
                />

                {!sidebarCollapsed && (
                  <span className="truncate">{item.title}</span>
                )}
              </Link>
            );
          })}
        </nav>

      </aside>
    </>
  );
}
