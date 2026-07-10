import { useCallback, useEffect, useRef, useState, type FC } from "react";
import { FileText, Trash2, Upload, Eye } from "lucide-react";
import * as api from "@/api";
import type { StoredFileMeta } from "@/types";
import { FilePreviewDialog } from "./FilePreviewDialog";

// Files panel for one scope (a project or a conversation). `base` is the owning
// resource path, e.g. "/api/projects/<pid>" or "/api/conversations/<cid>".
// Everything host-local: upload parses + encrypts on the host; preview reads the
// encrypted blob back; remove drops it from the retrieval pool. Nothing leaves
// the host except as retrieved excerpts through the router.
export const FileManager: FC<{
  base: string | null;
  refreshKey?: number;
  emptyHint?: string;
}> = ({ base, refreshKey, emptyHint }) => {
  const [files, setFiles] = useState<StoredFileMeta[]>([]);
  const [chunks, setChunks] = useState(0);
  const [busy, setBusy] = useState(false);
  const [preview, setPreview] = useState<StoredFileMeta | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  const load = useCallback(async () => {
    if (!base) return;
    const r = await api.listFiles(base);
    setFiles(r.files);
    setChunks(r.chunks);
  }, [base]);

  useEffect(() => {
    void load();
  }, [load, refreshKey]);

  const onPick = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const picked = Array.from(e.target.files ?? []);
    if (!base || picked.length === 0) return;
    setBusy(true);
    try {
      const r = await api.uploadFiles(base, picked);
      setFiles(r.files);
      setChunks(r.chunks);
    } finally {
      setBusy(false);
      if (inputRef.current) inputRef.current.value = "";
    }
  };

  const remove = async (id: string) => {
    if (!base) return;
    setBusy(true);
    try {
      const r = await api.deleteFile(base, id);
      setFiles(r.files);
      setChunks(r.chunks);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex flex-col gap-2">
      <div className="flex items-center justify-between">
        <div className="text-muted-foreground text-xs">
          {files.length === 0
            ? (emptyHint ?? "No files yet.")
            : `${files.length} file(s) · ${chunks} chunk(s), host-local only`}
        </div>
        <button
          className="text-muted-foreground hover:text-foreground flex items-center gap-1 text-xs disabled:opacity-50"
          disabled={busy || !base}
          onClick={() => inputRef.current?.click()}
        >
          <Upload className="size-3.5" /> Add files
        </button>
        <input
          ref={inputRef}
          type="file"
          multiple
          hidden
          onChange={(e) => void onPick(e)}
        />
      </div>

      <div className="flex max-h-72 flex-col gap-1 overflow-y-auto">
        {files.map((f) => (
          <div
            key={f.id}
            className="border-border/60 flex items-center gap-2 rounded-lg border px-3 py-2"
          >
            <FileText className="text-muted-foreground size-4 shrink-0" />
            <div className="min-w-0 flex-1">
              <div className="truncate text-sm" title={f.name}>
                {f.name}
              </div>
              <div className="text-muted-foreground text-xs">
                {f.note || `${f.n_chars} chars`}
              </div>
            </div>
            <button
              className="text-muted-foreground hover:text-foreground"
              title="Preview"
              onClick={() => setPreview(f)}
            >
              <Eye className="size-4" />
            </button>
            <button
              className="text-muted-foreground hover:text-destructive disabled:opacity-50"
              title="Remove"
              disabled={busy}
              onClick={() => void remove(f.id)}
            >
              <Trash2 className="size-4" />
            </button>
          </div>
        ))}
      </div>

      <FilePreviewDialog
        base={base ?? ""}
        file={preview}
        onClose={() => setPreview(null)}
      />
    </div>
  );
};
