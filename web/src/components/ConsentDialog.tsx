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
}

// Modal shown before the agent issues a web search. The user can edit the query,
// grant standing consent for the conversation, or decline (Cancel) — in which
// case the agent answers from its own knowledge. Mirrors CLAUDE.md §2: search is
// the one deliberate egress, and the user sees exactly what leaves the host.
export function ConsentDialog({
  pending,
  onSubmit,
  onCancel,
}: {
  pending: PendingConsent | null;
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
        if (!open) onCancel();
      }}
    >
      <DialogContent className="sm:max-w-lg">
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

        <DialogFooter>
          <Button variant="outline" onClick={onCancel}>
            Cancel
          </Button>
          <Button
            onClick={() => onSubmit(query.trim(), auto)}
            disabled={!query.trim()}
          >
            Search &amp; Continue
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
