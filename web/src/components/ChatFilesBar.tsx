import { useEffect, useState, type FC } from "react";
import { ChevronDown, ChevronRight, Paperclip } from "lucide-react";
import * as api from "@/api";
import { FileManager } from "./FileManager";

// Always-visible strip at the top of an open chat showing the files scoped to
// THIS conversation. Replaces the old header "Conversation files" dialog: files
// are content, so they live where the user is working, not behind a settings
// icon. Expands the (scope-agnostic) FileManager inline. Files attached via the
// composer "+" / drag-and-drop land in the same store and show up here.
export const ChatFilesBar: FC<{ convId?: string; refreshKey?: number }> = ({
  convId,
  refreshKey,
}) => {
  const [open, setOpen] = useState(false);
  const [count, setCount] = useState(0);

  useEffect(() => {
    if (!convId) {
      setCount(0);
      return;
    }
    void (async () => {
      // A non-2xx now rejects (api.ApiError); this bar is ambient UI, so a
      // failure just means "show nothing" rather than an unhandled rejection.
      try {
        const r = await api.listFiles(`/api/conversations/${convId}`);
        setCount(r.files?.length ?? 0);
      } catch {
        setCount(0);
      }
    })();
  }, [convId, refreshKey]);

  // No conversation yet: nothing is saved anywhere to show. The composer "+"
  // and drag-and-drop still work and will create the chat on first attach.
  if (!convId) return null;

  return (
    <div className="border-b bg-card/40">
      <button
        className="text-muted-foreground hover:text-foreground flex w-full items-center gap-2 px-4 py-2 text-xs"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
      >
        {open ? (
          <ChevronDown className="size-3.5" />
        ) : (
          <ChevronRight className="size-3.5" />
        )}
        <Paperclip className="size-3.5" />
        <span className="font-medium">
          {count === 0
            ? "Files in this chat"
            : `${count} file${count === 1 ? "" : "s"} in this chat`}
        </span>
        <span className="text-muted-foreground/60 ml-auto">
          {open ? "Hide" : count === 0 ? "Add files" : "Manage"}
        </span>
      </button>
      {open && (
        <div className="px-4 pb-3">
          <FileManager
            base={`/api/conversations/${convId}`}
            refreshKey={refreshKey}
            emptyHint="No files in this chat yet. Drag files onto the chat or use the composer “+”."
          />
        </div>
      )}
    </div>
  );
};
