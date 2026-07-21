import { useCallback, useEffect, useRef, useState, type FC } from "react";
import { FileText, Trash2, Upload, Eye, TriangleAlert } from "lucide-react";
import * as api from "@/api";
import { describeError } from "@/api";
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
  const [unreadable, setUnreadable] = useState(0);
  const [busy, setBusy] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [preview, setPreview] = useState<StoredFileMeta | null>(null);
  // Last upload/list failure, shown inline. Without this a non-2xx response was
  // parsed as a success payload and `undefined` landed in `files`, crashing the
  // render below on `files.length` (see api.ts ApiError).
  const [error, setError] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  const load = useCallback(async () => {
    if (!base) return;
    try {
      const r = await api.listFiles(base);
      setFiles(r.files ?? []);
      setChunks(r.chunks ?? 0);
      setUnreadable(r.unreadable ?? 0);
      setError(null);
    } catch (e) {
      setError(describeError(e, "Could not load the file list."));
    }
  }, [base]);

  useEffect(() => {
    void load();
  }, [load, refreshKey]);

  const ingest = useCallback(
    async (picked: File[]) => {
      if (!base || picked.length === 0) return;
      setBusy(true);
      try {
        const r = await api.uploadFiles(base, picked);
        setFiles(r.files ?? []);
        setChunks(r.chunks ?? 0);
        setUnreadable(r.unreadable ?? 0);
        setError(null);
      } catch (e) {
        // Keep the previously-listed files on screen; just report the failure.
        setError(describeError(e, "Upload failed."));
      } finally {
        setBusy(false);
        if (inputRef.current) inputRef.current.value = "";
      }
    },
    [base],
  );

  const onPick = (e: React.ChangeEvent<HTMLInputElement>) =>
    ingest(Array.from(e.target.files ?? []));

  // Drag-and-drop over the whole panel. Only react to real file drags (not
  // text selections), and ignore leave events that just cross into a child.
  const hasFiles = (e: React.DragEvent) =>
    Array.from(e.dataTransfer.types).includes("Files");

  const onDragOver = (e: React.DragEvent) => {
    if (!base || busy || !hasFiles(e)) return;
    e.preventDefault();
    setDragging(true);
  };

  const onDragLeave = (e: React.DragEvent) => {
    const next = e.relatedTarget as Node | null;
    if (next && e.currentTarget.contains(next)) return;
    setDragging(false);
  };

  const onDrop = (e: React.DragEvent) => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    setDragging(false);
    if (!base || busy) return;
    void ingest(Array.from(e.dataTransfer.files));
  };

  const remove = async (id: string) => {
    if (!base) return;
    setBusy(true);
    try {
      const r = await api.deleteFile(base, id);
      setFiles(r.files ?? []);
      setChunks(r.chunks ?? 0);
      setError(null);
    } catch (e) {
      setError(describeError(e, "Could not remove that file."));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      className="flex flex-col gap-2"
      onDragEnter={onDragOver}
      onDragOver={onDragOver}
      onDragLeave={onDragLeave}
      onDrop={onDrop}
    >
      <div className="text-muted-foreground text-xs">
        {files.length === 0
          ? (emptyHint ?? "No files yet.")
          : `${files.length} file(s) · ${chunks} chunk(s), host-local only`}
      </div>
      {unreadable > 0 && (
        <div className="flex items-center gap-1.5 rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs text-amber-600 dark:text-amber-400">
          <TriangleAlert className="size-3.5 shrink-0" />
          {unreadable} stored file{unreadable === 1 ? "" : "s"} could not be
          decrypted (was the encryption key changed?) and {unreadable === 1 ? "is" : "are"} not listed.
        </div>
      )}
      {error && (
        <div
          role="alert"
          className="flex items-start gap-1.5 rounded-lg border border-red-500/40 bg-red-500/10 px-3 py-2 text-xs text-red-600 dark:text-red-400"
        >
          <TriangleAlert className="mt-px size-3.5 shrink-0" />
          <span className="flex-1">{error}</span>
          <button
            className="shrink-0 underline underline-offset-2 opacity-70 hover:opacity-100"
            onClick={() => setError(null)}
          >
            Dismiss
          </button>
        </div>
      )}
      <input
        ref={inputRef}
        type="file"
        multiple
        hidden
        onChange={(e) => void onPick(e)}
      />

      {/* Click-or-drop target: opens the OS picker on click; the drag handlers
          on the panel above also accept files dropped anywhere on the list. */}
      <button
        className={`text-muted-foreground hover:text-foreground hover:border-foreground/30 flex items-center justify-center gap-1.5 rounded-lg border border-dashed px-3 py-3 text-xs transition-colors disabled:opacity-50 ${
          dragging
            ? "border-ring bg-accent/50 text-foreground"
            : "border-border/60"
        }`}
        disabled={busy || !base}
        onClick={() => inputRef.current?.click()}
      >
        <Upload className="size-3.5" />
        {busy
          ? "Uploading…"
          : dragging
            ? "Drop files to add"
            : "Add files — click to browse or drag & drop"}
      </button>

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
              {/* No extracted text = the assistant cannot read this file's
                  content (image / scanned PDF / unsupported format). Flag it
                  in amber so the upload doesn't LOOK usable when it isn't. */}
              {f.n_chars === 0 ? (
                <div className="flex items-center gap-1 text-xs text-amber-600 dark:text-amber-400">
                  <TriangleAlert className="size-3 shrink-0" />
                  <span className="truncate" title={f.note}>
                    {f.note || "no extractable text"} — the assistant can't read
                    this file's content
                  </span>
                </div>
              ) : (
                <div className="text-muted-foreground text-xs">
                  {f.note || `${f.n_chars} chars`}
                </div>
              )}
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
