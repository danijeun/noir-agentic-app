import { useEffect, useState } from "react";
import { Search } from "lucide-react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";

// A pending search-consent prompt surfaced by the streaming chat. LOCAL ONLY —
// the query shown is the user's own prompt, sent verbatim if approved.
export interface PendingConsent {
  pending_id: string;
  query: string;
  reason: string;
  user_input: string;
  disclosure: string;
  // Which server process issued this prompt. Echoed back with the decision so a
  // load-balanced deployment reports the routing problem by name instead of a
  // silent timeout (docs/safari-consent-plan.md §0-REV).
  instance?: string;
}

// Modal shown before the agent issues a web search. The user can edit the query,
// grant standing consent for the conversation, or decline (Cancel) — in which
// case the agent answers from its own knowledge. Mirrors CLAUDE.md §2: search is
// the one deliberate egress, and the user sees exactly what leaves the host.
export function ConsentDialog({
  pending,
  busy = false,
  error = null,
  onSubmit,
  onCancel,
}: {
  pending: PendingConsent | null;
  // The decision POST is in flight — buttons disabled, dialog held open until
  // it lands. `error` is set when it failed: the episode is still parked
  // server-side, so the user must be able to retry rather than be left with a
  // closed dialog and a silent hang (docs/safari-consent-plan.md §4).
  busy?: boolean;
  error?: string | null;
  onSubmit: (query: string, auto: boolean) => void;
  onCancel: () => void;
}) {
  const [query, setQuery] = useState("");
  const [auto, setAuto] = useState(false);

  // Reset the editable fields each time a new prompt arrives.
  useEffect(() => {
    if (pending) {
      setQuery(pending.query);
      setAuto(false);
    }
  }, [pending]);

  return (
    <Dialog
      open={!!pending}
      onOpenChange={(open) => {
        // Ignore dismissals (Esc / overlay click) while a decision is in
        // flight: closing early is exactly how a failed POST used to become an
        // invisible, unrecoverable hang.
        if (!open && !busy) onCancel();
      }}
    >
      <DialogContent
        className="sm:max-w-lg"
        onOpenAutoFocus={(e) => {
          // Do NOT focus the query textarea when the dialog opens.
          //
          // Radix focuses the first focusable child by default, which on iOS
          // raises the on-screen keyboard. The keyboard resizes the visual
          // viewport, and the classic WebKit result is that the next tap is
          // consumed by dismissing the keyboard instead of being delivered as a
          // click — so "Search & Continue" never runs and no decision is ever
          // POSTed. That matches the observed failure exactly: the user tapped
          // accept, and the server logs show no /api/chat/consent request at
          // all for that turn (docs/safari-consent-plan.md §0-REV2).
          //
          // Editing still works — tapping into the field focuses it — but the
          // common path (accept as proposed) is now a single unobstructed tap.
          e.preventDefault();
        }}
      >
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Search className="size-4" /> Search Mode
          </DialogTitle>
          <DialogDescription>
            User consent statement for secure search query
          </DialogDescription>
        </DialogHeader>

        <p className="text-muted-foreground text-xs leading-relaxed">
          {pending?.disclosure}
        </p>

        {pending?.user_input && (
          <div className="bg-muted/50 rounded-md border px-3 py-2">
            <div className="text-muted-foreground/70 text-[11px] font-medium">
              Based on your message
            </div>
            <div className="text-xs">{pending.user_input}</div>
          </div>
        )}

        <div className="flex flex-col gap-1.5">
          <label className="text-xs font-medium" htmlFor="consent-query">
            Search Query
          </label>
          <textarea
            id="consent-query"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            rows={3}
            className="border-border/60 focus:border-foreground/30 w-full resize-none rounded-md border bg-background p-2 text-sm outline-none"
          />
        </div>

        <label className="flex items-center gap-2 text-xs">
          <input
            type="checkbox"
            checked={auto}
            onChange={(e) => setAuto(e.target.checked)}
          />
          Auto-consent for next queries
        </label>
        <p className="text-muted-foreground text-[11px]">
          This message will be processed with search enhancement to provide more
          accurate responses.
        </p>

        {error && (
          <p className="text-destructive text-xs" role="alert">
            {error} The request is still waiting — you can try again.
          </p>
        )}

        <DialogFooter>
          <Button variant="outline" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
          <Button
            onClick={() => onSubmit(query.trim(), auto)}
            disabled={!query.trim() || busy}
          >
            {busy ? "Sending…" : error ? "Retry" : "Search & Continue"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
