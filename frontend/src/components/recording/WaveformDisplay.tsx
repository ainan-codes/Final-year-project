"use client";

import { useEffect, useState, useRef } from "react";
import { cn } from "@/lib/utils";

interface WaveformDisplayProps {
  audioLevel: number;
  isRecording: boolean;
  isPaused?: boolean;
  barCount?: number;
  className?: string;
}

export function WaveformDisplay({
  audioLevel,
  isRecording,
  isPaused = false,
  barCount = 24,
  className,
}: WaveformDisplayProps) {
  const [bars, setBars] = useState<number[]>(() => new Array(barCount).fill(8));
  const animationRef = useRef<number>();
  const previousLevelsRef = useRef<number[]>(new Array(barCount).fill(8));

  useEffect(() => {
    const animate = () => {
      const newBars = previousLevelsRef.current.map((prevHeight, i) => {
        if (!isRecording || isPaused) {
          return prevHeight > 8 ? prevHeight * 0.88 : 8;
        }
        const center = barCount / 2;
        const distanceFromCenter = Math.abs(i - center);
        const positionFactor = 1 - distanceFromCenter / center;
        const waveMod = 0.75 + 0.35 * Math.sin(Date.now() / 160 + i * 0.45);
        const targetHeight = Math.max(
          8,
          8 + Math.max(audioLevel, 0.12) * 44 * positionFactor * waveMod
        );
        return prevHeight + (targetHeight - prevHeight) * 0.3;
      });

      previousLevelsRef.current = newBars;
      setBars(newBars);
      animationRef.current = requestAnimationFrame(animate);
    };

    animationRef.current = requestAnimationFrame(animate);
    return () => {
      if (animationRef.current) cancelAnimationFrame(animationRef.current);
    };
  }, [audioLevel, isRecording, isPaused, barCount]);

  return (
    <div
      className={cn(
        "flex items-center justify-center gap-1 h-20 bg-muted/40 border border-border rounded-lg px-4",
        className
      )}
      role="img"
      aria-label={
        isRecording
          ? isPaused
            ? "Recording paused"
            : "Recording in progress"
          : "Ready to record"
      }
    >
      {bars.map((height, i) => (
        <div
          key={i}
          className={cn(
            "w-1.5 rounded-full transition-colors duration-150",
            isRecording && !isPaused
              ? "bg-primary"
              : isPaused
              ? "bg-muted-foreground/50"
              : "bg-muted-foreground/30"
          )}
          style={{
            height: `${Math.min(height, 56)}px`,
          }}
        />
      ))}
    </div>
  );
}

export function StaticWaveform({ className }: { className?: string }) {
  const bars = [12, 18, 28, 36, 22, 42, 30, 16, 26, 40, 34, 20, 32, 44, 28, 18, 30, 38, 24, 16, 22, 18, 14, 10];
  return (
    <div
      className={cn(
        "flex items-center justify-center gap-1 h-16 bg-muted/30 border border-border rounded-lg px-4",
        className
      )}
      aria-hidden="true"
    >
      {bars.map((height, i) => (
        <div
          key={i}
          className="w-1.5 rounded-full bg-primary/40"
          style={{ height: `${height}px` }}
        />
      ))}
    </div>
  );
}
