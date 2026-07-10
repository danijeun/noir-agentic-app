import { useEffect, useRef } from "react";
import { Brain, ChevronDown } from "lucide-react";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "./ui/collapsible";
import { cn } from "../lib/utils";

/**
 * Claude/ChatGPT-style "Thinking" disclosure.
 *
 * COLLAPSED BY DEFAULT — the reasoning trace is hidden behind a button and only
 * revealed on click (research: more transparency ≠ better UX). The reasoning
 * accumulates in `text` regardless of whether the panel is open, so clicking
 * mid-stream catches up instantly and keeps flowing live; closing/reopening
 * never drops or re-fetches it.
 *
 * Privacy: the trace is content-bearing but LOCAL DISPLAY ONLY — it arrives over
 * the same-origin localhost bridge exactly like answer tokens (CLAUDE.md §2.4)
 * and is never re-transmitted.
 */
export function ThinkingPanel({
  text,
  active = false,
  label,
  durationS,
}: {
  text: string;
  active?: boolean;
  /** Live phase label while active ("Thinking", "Searching the web", …). */
  label?: string;
  /** Wall-clock seconds the reasoning took, shown once finished. */
  durationS?: number;
}) {
  if (!text && !active) return null;

  const title = active
    ? label || "Thinking"
    : durationS
      ? `Thought for ${durationS}s`
      : "Reasoning";

  return (
    <Collapsible className="group/thinking mb-2 w-full">
      <CollapsibleTrigger
        className={cn(
          "text-muted-foreground hover:text-foreground flex items-center gap-2 py-1 text-sm transition-colors",
        )}
      >
        <Brain className="size-4 shrink-0" />
        <span className="relative inline-block leading-none">
          <span>{title}</span>
          {active && (
            <span
              aria-hidden
              className="shimmer pointer-events-none absolute inset-0 motion-reduce:animate-none"
            >
              {title}
            </span>
          )}
        </span>
        <ChevronDown
          className={cn(
            "mt-0.5 size-4 shrink-0 transition-transform duration-200 ease-out",
            "group-data-[state=closed]/thinking:-rotate-90",
          )}
        />
      </CollapsibleTrigger>
      <CollapsibleContent
        className={cn(
          "overflow-hidden outline-none",
          "data-[state=closed]:animate-collapsible-up",
          "data-[state=open]:animate-collapsible-down",
        )}
      >
        <ThinkingText text={text} pin={active} />
      </CollapsibleContent>
    </Collapsible>
  );
}

/** Scrollable trace body; while streaming it stays pinned to the newest text. */
function ThinkingText({ text, pin }: { text: string; pin: boolean }) {
  const scrollRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!pin) return;
    const el = scrollRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [text, pin]);

  return (
    <div
      ref={scrollRef}
      className="border-border/60 text-muted-foreground mt-1 ml-2 max-h-64 overflow-y-auto border-l-2 py-1 pl-4 text-sm leading-relaxed whitespace-pre-wrap"
    >
      {text || "…"}
    </div>
  );
}
