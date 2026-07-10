import { cn } from "@/lib/utils";

/**
 * Single source of truth for the NOIR brand mark. Served from /public/logo.png
 * (same origin, copied into dist/ by Vite — no third-party host).
 */
export function Logo({ className }: { className?: string }) {
  return (
    <img
      src="/logo.png"
      alt="NOIR"
      className={cn("select-none object-contain", className)}
      draggable={false}
    />
  );
}
