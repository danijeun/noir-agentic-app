import { ChevronRight, FileText, Globe, Shield, ShieldCheck } from "lucide-react";
import type { RunPayload } from "../types";

function Section({
  icon,
  title,
  count,
  children,
  defaultOpen = false,
}: {
  icon: React.ReactNode;
  title: string;
  count?: number;
  children: React.ReactNode;
  defaultOpen?: boolean;
}) {
  return (
    <details open={defaultOpen} className="group border-border/60 border-t">
      <summary className="text-muted-foreground hover:text-foreground flex cursor-pointer list-none items-center gap-2 py-2 text-sm transition-colors">
        <ChevronRight className="size-3.5 transition-transform group-open:rotate-90" />
        {icon}
        <span>{title}</span>
        {count !== undefined && (
          <span className="bg-muted text-muted-foreground rounded-full px-2 py-0.5 text-xs">
            {count}
          </span>
        )}
      </summary>
      <div className="text-foreground/80 pb-3 pl-6 text-sm">{children}</div>
    </details>
  );
}

export function RunDetails({ run }: { run: RunPayload }) {
  const searches = run.traces.filter((t) => t.tool_query);
  // Reasoning traces are surfaced live above the answer by the Thinking panel,
  // so they are intentionally NOT repeated here.
  const hasDetails =
    searches.length > 0 ||
    run.doc_chunks.length > 0 ||
    run.gate_decisions.length > 0 ||
    !!run.meta;
  if (!hasDetails) return null;

  return (
    <div className="bg-muted/40 border-border/60 mt-3 rounded-xl border px-3">
      {searches.map((t) => (
        <Section
          key={`s-${t.step}`}
          icon={<Globe className="size-3.5" />}
          title={`Web search — ${t.tool_query}`}
          count={t.sources.length}
        >
          {t.tool_reason && (
            <p className="text-muted-foreground mb-2 text-xs italic">
              Reason: {t.tool_reason}
            </p>
          )}
          {t.sources.length > 0 && (
            <div className="mb-3 space-y-2">
              <p className="text-muted-foreground text-xs font-medium">
                Context found across {t.sources.length} sources:
              </p>
              {t.sources.map((s, i) => (
                <div key={i} className="bg-background/60 rounded-md p-2">
                  <div className="text-foreground font-medium">
                    {s.domain} <span className="text-muted-foreground">— {s.title}</span>
                  </div>
                  {s.snippets.map((sn, j) => (
                    <p key={j} className="text-muted-foreground mt-1 text-xs">
                      {sn}
                    </p>
                  ))}
                </div>
              ))}
            </div>
          )}
          {t.observation && (
            <div>
              <p className="text-muted-foreground mb-1 text-xs font-medium">
                Quarantined summary fed to the model:
              </p>
              <pre className="bg-background/60 text-foreground/80 rounded-md p-2 text-xs whitespace-pre-wrap">
                {t.observation}
              </pre>
            </div>
          )}
        </Section>
      ))}

      {run.doc_chunks.length > 0 && (
        <Section
          icon={<FileText className="size-3.5" />}
          title="Attached-document excerpts used"
          count={run.doc_chunks.length}
        >
          <p className="text-muted-foreground mb-2 text-xs">
            Selected locally by Jaccard relevance; sent through the router as ordinary
            prompt context.
          </p>
          {run.doc_chunks.map((c, i) => (
            <div key={i} className="bg-background/60 mb-2 rounded-md p-2">
              <div className="text-foreground text-xs font-medium">
                {c.doc} — excerpt {c.index + 1}{" "}
                <span className="text-muted-foreground">(score {c.score.toFixed(2)})</span>
              </div>
              <p className="text-muted-foreground mt-1 text-xs">
                {c.text.slice(0, 600)}
                {c.text.length > 600 ? "…" : ""}
              </p>
            </div>
          ))}
        </Section>
      )}

      {run.gate_decisions.length > 0 && (
        <Section
          icon={<Shield className="size-3.5" />}
          title="Privacy gate decisions"
          count={run.gate_decisions.length}
        >
          {run.gate_decisions.map((g, i) => (
            <div key={i} className="flex items-start gap-2 py-1">
              {g.allowed ? (
                <ShieldCheck className="mt-0.5 size-3.5 shrink-0 text-emerald-500" />
              ) : (
                <Shield className="mt-0.5 size-3.5 shrink-0 text-amber-500" />
              )}
              <span className="text-xs">
                <span className={g.allowed ? "text-emerald-500" : "text-amber-500"}>
                  {g.allowed ? "allowed" : "DENIED"}
                </span>{" "}
                — {g.reason}
                {g.minimal_query ? ` (minimized: "${g.minimal_query}")` : ""}
              </span>
            </div>
          ))}
        </Section>
      )}

      {run.meta && (
        <p className="text-muted-foreground/70 border-border/60 border-t py-2 text-xs">
          {run.meta}
        </p>
      )}
    </div>
  );
}
