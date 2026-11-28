"use client";

import Link from "next/link";
import { cn } from "@/lib/utils";

interface LogoProps {
  size?: "sm" | "md" | "lg";
  showSubtitle?: boolean;
  subtitle?: string;
  href?: string | null;
  collapsed?: boolean;
  className?: string;
}

export function MedicalCrossIcon({ className }: { className?: string }) {
  return (
    <svg
      viewBox="0 0 40 40"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      className={cn("w-full h-full", className)}
      aria-hidden="true"
    >
      <rect
        width="40"
        height="40"
        rx="10"
        className="fill-[#1C4E41] dark:fill-[#6EB69E]"
      />
      {/* Classic understated clinical cross */}
      <rect
        x="17"
        y="9"
        width="6"
        height="22"
        rx="1.5"
        className="fill-[#F6F5F0] dark:fill-[#0D1A15]"
      />
      <rect
        x="9"
        y="17"
        width="22"
        height="6"
        rx="1.5"
        className="fill-[#F6F5F0] dark:fill-[#0D1A15]"
      />
    </svg>
  );
}

export function Logo({
  size = "md",
  showSubtitle = true,
  subtitle = "Clinical Chart & Rx",
  href = "/",
  collapsed = false,
  className,
}: LogoProps) {
  const iconSizes = {
    sm: "h-8 w-8",
    md: "h-10 w-10",
    lg: "h-12 w-12",
  };

  const textSizes = {
    sm: "text-base font-semibold",
    md: "text-lg font-bold",
    lg: "text-2xl font-bold",
  };

  const content = (
    <div className={cn("flex items-center gap-2.5 select-none", className)}>
      <div className={cn("shrink-0", iconSizes[size])}>
        <MedicalCrossIcon />
      </div>

      {!collapsed && (
        <div className="flex flex-col min-w-0">
          <span
            className={cn(
              "tracking-tight text-foreground leading-none",
              textSizes[size]
            )}
          >
            Medi<span className="text-primary">Lab</span>
          </span>

          {showSubtitle && subtitle && (
            <p className="text-[11px] font-medium text-muted-foreground truncate leading-tight mt-1">
              {subtitle}
            </p>
          )}
        </div>
      )}
    </div>
  );

  if (href) {
    return (
      <Link
        href={href}
        className="inline-flex focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring rounded-lg"
      >
        {content}
      </Link>
    );
  }

  return content;
}
