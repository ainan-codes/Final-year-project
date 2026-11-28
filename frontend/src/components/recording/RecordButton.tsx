"use client";

import { cn } from "@/lib/utils";
import { Mic, Square, Pause, Play, Loader2 } from "lucide-react";

type RecordingStatus =
  | "idle"
  | "connecting"
  | "recording"
  | "paused"
  | "processing"
  | "completed"
  | "error";

interface RecordButtonProps {
  status: RecordingStatus;
  onStart: () => void;
  onStop: () => void;
  onPause: () => void;
  onResume: () => void;
  disabled?: boolean;
  size?: "sm" | "md" | "lg";
}

const sizeClasses = {
  sm: {
    main: "w-14 h-14 min-w-[56px] min-h-[56px]",
    mainIcon: "h-6 w-6",
    secondary: "w-12 h-12 min-w-[48px] min-h-[48px]",
    secondaryIcon: "h-5 w-5",
    gap: "gap-4",
  },
  md: {
    main: "w-20 h-20 min-w-[80px] min-h-[80px]",
    mainIcon: "h-8 w-8",
    secondary: "w-14 h-14 min-w-[56px] min-h-[56px]",
    secondaryIcon: "h-6 w-6",
    gap: "gap-5",
  },
  lg: {
    main: "w-24 h-24 min-w-[96px] min-h-[96px]",
    mainIcon: "h-10 w-10",
    secondary: "w-16 h-16 min-w-[64px] min-h-[64px]",
    secondaryIcon: "h-7 w-7",
    gap: "gap-6",
  },
};

export function RecordButton({
  status,
  onStart,
  onStop,
  onPause,
  onResume,
  disabled = false,
  size = "md",
}: RecordButtonProps) {
  const isRecording = status === "recording";
  const isPaused = status === "paused";
  const isConnecting = status === "connecting";
  const isProcessing = status === "processing";
  const isActive = isRecording || isPaused;
  const sizes = sizeClasses[size];

  const handleMainClick = () => {
    if (disabled || isConnecting || isProcessing) return;

    if (isActive) {
      onStop();
    } else {
      onStart();
    }
  };

  const handleSecondaryClick = () => {
    if (disabled || isConnecting || isProcessing) return;

    if (isPaused) {
      onResume();
    } else if (isRecording) {
      onPause();
    }
  };

  return (
    <div
      className={cn("flex items-center justify-center select-none", sizes.gap)}
      role="group"
      aria-label="Audio recording controls"
    >
      {isActive && (
        <div className="flex flex-col items-center gap-1.5">
          <button
            type="button"
            onClick={handleSecondaryClick}
            disabled={disabled}
            className={cn(
              "rounded-xl bg-card border border-border text-foreground flex items-center justify-center shadow-paper transition-colors",
              "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2",
              "touch-manipulation",
              sizes.secondary,
              !disabled && "hover:bg-accent"
            )}
            aria-label={isPaused ? "Resume recording" : "Pause recording"}
            title={isPaused ? "Resume" : "Pause"}
          >
            {isPaused ? (
              <Play className={cn(sizes.secondaryIcon, "text-primary ml-0.5")} aria-hidden="true" />
            ) : (
              <Pause className={cn(sizes.secondaryIcon, "text-foreground")} aria-hidden="true" />
            )}
          </button>
          <span className="text-[11px] font-medium text-muted-foreground">
            {isPaused ? "Resume" : "Pause"}
          </span>
        </div>
      )}

      <div className="flex flex-col items-center gap-1.5">
        <button
          type="button"
          onClick={handleMainClick}
          disabled={disabled || isConnecting || isProcessing}
          className={cn(
            "relative rounded-full flex items-center justify-center shadow-paper transition-colors",
            "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2",
            "disabled:opacity-50 disabled:cursor-not-allowed touch-manipulation",
            sizes.main,
            isActive
              ? "bg-destructive text-destructive-foreground hover:bg-destructive/90"
              : "bg-primary text-primary-foreground hover:bg-primary/90"
          )}
          aria-label={
            isConnecting
              ? "Connecting microphone"
              : isProcessing
              ? "Processing recording"
              : isActive
              ? "Stop consultation recording"
              : "Start consultation recording"
          }
        >
          {isConnecting || isProcessing ? (
            <Loader2 className={cn(sizes.mainIcon, "animate-spin")} aria-hidden="true" />
          ) : isActive ? (
            <Square className={cn(sizes.mainIcon, "fill-current")} aria-hidden="true" />
          ) : (
            <Mic className={sizes.mainIcon} aria-hidden="true" />
          )}
        </button>
        <span className="text-[11px] font-medium text-muted-foreground">
          {isConnecting
            ? "Connecting..."
            : isProcessing
            ? "Transcribing..."
            : isActive
            ? "Stop"
            : "Record"}
        </span>
      </div>
    </div>
  );
}
