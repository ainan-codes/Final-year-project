"use client";

import { useEffect, useRef } from "react";
import { cn, formatDuration } from "@/lib/utils";
import { Textarea } from "@/components/ui/textarea";

interface TranscriptSegment {
  text: string;
  timestamp: number;
  isFinal: boolean;
  speaker?: string;
}

interface TranscriptDisplayProps {
  segments: TranscriptSegment[];
  isRecording?: boolean;
  showTimestamps?: boolean;
  maxHeight?: string;
  className?: string;
}

export function TranscriptDisplay({
  segments,
  isRecording = false,
  showTimestamps = false,
  maxHeight = "340px",
  className,
}: TranscriptDisplayProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const startTimeRef = useRef<number | null>(null);

  useEffect(() => {
    if (containerRef.current && isRecording) {
      containerRef.current.scrollTop = containerRef.current.scrollHeight;
    }
  }, [segments, isRecording]);

  useEffect(() => {
    if (segments.length > 0 && startTimeRef.current === null) {
      startTimeRef.current = segments[0].timestamp;
    }
  }, [segments]);

  const getRelativeTime = (timestamp: number): string => {
    if (!startTimeRef.current) return "00:00";
    const seconds = Math.floor((timestamp - startTimeRef.current) / 1000);
    return formatDuration(seconds);
  };

  if (segments.length === 0) {
    return (
      <div
        className={cn(
          "flex items-center justify-center p-8 text-sm text-muted-foreground bg-muted/30 border border-border rounded-lg",
          className
        )}
      >
        {isRecording ? (
          <p className="flex items-center gap-2">
            <span className="inline-block w-2 h-2 bg-destructive rounded-full" />
            Listening to consultation audio...
          </p>
        ) : (
          <p>Start recording or upload an audio file to view the transcript.</p>
        )}
      </div>
    );
  }

  return (
    <div
      ref={containerRef}
      className={cn(
        "overflow-y-auto rounded-lg bg-background border border-border p-4 scroll-smooth",
        className
      )}
      style={{ maxHeight }}
    >
      <div className="space-y-3">
        {segments.map((segment, index) => (
          <div
            key={index}
            className={cn(
              "transition-opacity duration-200",
              !segment.isFinal && "opacity-75"
            )}
          >
            <div className="flex gap-3">
              {showTimestamps && (
                <span className="text-xs text-muted-foreground font-mono tabular-nums shrink-0 pt-0.5">
                  {getRelativeTime(segment.timestamp)}
                </span>
              )}
              <p
                className={cn(
                  "text-sm leading-relaxed",
                  segment.isFinal ? "text-foreground" : "text-muted-foreground italic"
                )}
              >
                {segment.speaker && (
                  <span className="font-semibold text-primary mr-2">
                    {segment.speaker}:
                  </span>
                )}
                {segment.text}
              </p>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

interface EditableTranscriptProps {
  text: string;
  onChange: (text: string) => void;
  disabled?: boolean;
  className?: string;
}

export function EditableTranscript({
  text,
  onChange,
  disabled = false,
  className,
}: EditableTranscriptProps) {
  const words = text.split(/\s+/).filter(Boolean).length;
  return (
    <div className={cn("rounded-lg border border-border bg-card overflow-hidden", className)}>
      <div className="flex items-center justify-between px-4 py-2.5 border-b border-border bg-muted/40">
        <span className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
          Consultation Transcript
        </span>
        <span className="text-xs font-mono text-muted-foreground tabular-nums">
          {words} words
        </span>
      </div>
      <Textarea
        value={text}
        onChange={(e) => onChange(e.target.value)}
        disabled={disabled}
        rows={9}
        placeholder="Transcript text appears here..."
        className="border-0 rounded-none focus-visible:ring-0 focus-visible:ring-offset-0 text-sm leading-relaxed p-4 bg-card"
      />
    </div>
  );
}
