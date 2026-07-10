import { useRef, type FC } from "react";
import { Download, Upload } from "lucide-react";
import * as api from "@/api";

// Host-local conversation backup. Export downloads the active chat as JSON;
// import re-encrypts a previously exported file into the user's own space as a
// new conversation. The browser does the file I/O — nothing leaves the host.
export const BackupControls: FC<{
  activeThreadId?: string;
  onImported: () => void;
}> = ({ activeThreadId, onImported }) => {
  const fileInput = useRef<HTMLInputElement>(null);

  const exportActive = async () => {
    if (!activeThreadId) return;
    const data = await api.exportConversation(activeThreadId);
    const safe = (data.title || "conversation").replace(/[^\w.-]+/g, "_").slice(0, 40);
    const url = URL.createObjectURL(
      new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }),
    );
    const a = document.createElement("a");
    a.href = url;
    a.download = `noir-${safe}.json`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const importFile = async (file: File) => {
    try {
      const payload = JSON.parse(await file.text()) as api.ConversationExport;
      await api.importConversation(payload);
      onImported();
    } catch {
      // Malformed file or server rejection — surfaced minimally; no content logged.
      alert("Could not import that file.");
    }
  };

  return (
    <>
      <button
        className="text-muted-foreground hover:text-foreground disabled:opacity-40"
        title="Export current chat"
        aria-label="Export current chat"
        disabled={!activeThreadId}
        onClick={() => void exportActive()}
      >
        <Download className="size-4" />
      </button>
      <button
        className="text-muted-foreground hover:text-foreground"
        title="Import a chat backup"
        aria-label="Import a chat backup"
        onClick={() => fileInput.current?.click()}
      >
        <Upload className="size-4" />
      </button>
      <input
        ref={fileInput}
        type="file"
        accept="application/json,.json"
        className="hidden"
        onChange={(e) => {
          const f = e.target.files?.[0];
          if (f) void importFile(f);
          e.target.value = "";
        }}
      />
    </>
  );
};
