/**
 * ChatGPT/Claude-inspired waiting animation shown while the ReAct loop is
 * working and no final answer has arrived yet: three "typing" dots that fade
 * and lift in a staggered wave, plus a shimmering status label ("searching the
 * web", …). Purely local UI — reflects the live loop status, transmits nothing.
 */
const DOT_DELAYS = ["0ms", "160ms", "320ms"];

export function WorkingIndicator({ status }: { status?: string }) {
  const label = status?.trim() || "Thinking";
  return (
    <div
      role="status"
      aria-live="polite"
      aria-label={`Assistant is working: ${label}`}
      className="text-muted-foreground flex items-center gap-2 py-0.5 text-sm"
    >
      <span aria-hidden className="flex shrink-0 items-center gap-1">
        {DOT_DELAYS.map((delay) => (
          <span
            key={delay}
            style={{ animationDelay: delay }}
            className="bg-foreground/70 size-1.5 rounded-full motion-safe:animate-typing-dot motion-reduce:opacity-60"
          />
        ))}
      </span>
      <span className="shimmer motion-reduce:animate-none">{label}…</span>
    </div>
  );
}
