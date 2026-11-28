"use client";

import { useEffect, useRef } from "react";
import { cn } from "@/lib/utils";

interface SmoothWaveformProps {
  isRecording: boolean;
  isPaused?: boolean;
  audioLevel?: number;
  className?: string;
  barCount?: number;
}

export function SmoothWaveform({
  isRecording,
  isPaused = false,
  audioLevel = 0,
  className,
  barCount = 44,
}: SmoothWaveformProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const animFrameId = useRef<number>();
  const audioLevelRef = useRef(audioLevel);

  useEffect(() => {
    audioLevelRef.current = audioLevel;
  }, [audioLevel]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const prefersReducedMotion = window.matchMedia(
      "(prefers-reduced-motion: reduce)"
    ).matches;

    let width = (canvas.width = (canvas.offsetWidth || 320) * (window.devicePixelRatio || 1));
    let height = (canvas.height = (canvas.offsetHeight || 96) * (window.devicePixelRatio || 1));

    const handleResize = () => {
      if (!canvas) return;
      width = canvas.width = (canvas.offsetWidth || 320) * (window.devicePixelRatio || 1);
      height = canvas.height = (canvas.offsetHeight || 96) * (window.devicePixelRatio || 1);
    };

    window.addEventListener("resize", handleResize);

    const currentHeights = new Float32Array(barCount).fill(6);

    const render = (time: number) => {
      const t = time / 1000;
      ctx.clearRect(0, 0, width, height);

      const dpr = window.devicePixelRatio || 1;
      const centerY = height / 2;
      const barSpacing = width / barCount;
      const barWidth = Math.max(2.5 * dpr, barSpacing * 0.5);

      const isDark = document.documentElement.classList.contains("dark");
      const activeColor = isDark ? "#6EB69E" : "#1C4E41";
      const mutedColor = isDark
        ? "rgba(165, 168, 159, 0.35)"
        : "rgba(90, 93, 85, 0.28)";

      const liveLevel = Math.min(1, Math.max(0, audioLevelRef.current));

      for (let i = 0; i < barCount; i++) {
        const xNorm = (i - barCount / 2) / (barCount / 2);
        const envelope = Math.exp(-2.6 * xNorm * xNorm);

        let targetH = 5 * dpr;

        if (isRecording && !isPaused) {
          if (prefersReducedMotion) {
            targetH = (10 + envelope * (14 + liveLevel * 44)) * dpr;
          } else {
            const waveA = Math.sin(t * 4.2 + i * 0.28) * 0.4;
            const waveB = Math.cos(t * 6.5 - i * 0.35) * 0.35;
            const mod = Math.abs(waveA + waveB);
            const amplitudeBoost = liveLevel > 0.02 ? 0.35 + liveLevel * 1.4 : 0.75;
            targetH = (6 + envelope * mod * 64 * amplitudeBoost) * dpr;
          }
        } else if (isPaused) {
          targetH = (5 + envelope * 8) * dpr;
        } else {
          targetH = (4 + envelope * 4) * dpr;
        }

        currentHeights[i] += (targetH - currentHeights[i]) * 0.22;
        const curH = currentHeights[i];

        const xPos = i * barSpacing + (barSpacing - barWidth) / 2;
        const yTop = centerY - curH / 2;
        const radius = barWidth / 2;

        ctx.fillStyle = isRecording && !isPaused ? activeColor : mutedColor;

        ctx.beginPath();
        ctx.roundRect
          ? ctx.roundRect(xPos, yTop, barWidth, curH, radius)
          : ctx.rect(xPos, yTop, barWidth, curH);
        ctx.fill();
      }

      animFrameId.current = requestAnimationFrame(render);
    };

    animFrameId.current = requestAnimationFrame(render);

    return () => {
      window.removeEventListener("resize", handleResize);
      if (animFrameId.current) {
        cancelAnimationFrame(animFrameId.current);
      }
    };
  }, [isRecording, isPaused, barCount]);

  return (
    <div
      className={cn(
        "relative w-full h-24 flex items-center justify-center rounded-xl bg-muted/40 border border-border px-3 overflow-hidden",
        className
      )}
    >
      <canvas
        ref={canvasRef}
        className="w-full h-full relative z-10 block"
        aria-hidden="true"
      />
    </div>
  );
}
