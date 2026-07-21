import { useState, type FC } from "react";
import { FileText, FileImage, Eye } from "lucide-react";
import { previewUrl } from "@/api";
import type { StoredFileMeta } from "@/types";
import { FilePreviewDialog } from "./FilePreviewDialog";

// ChatGPT-style file chips rendered above a user message. Each chip shows the
// uploaded file's name + a short hint, and opens the verbatim FilePreviewDialog
// (which streams the original bytes from the host-local encrypted store). The
// `convId` gives the preview base — nothing leaves the host.
export const MessageFileChips: FC<{
  files: StoredFileMeta[];
  convId?: string;
}> = ({ files, convId }) => {
  const [preview, setPreview] = useState<StoredFileMeta | null>(null);
  if (!files.length) return null;
  const base = convId ? `/api/conversations/${convId}` : "";

  return (
    <div className="col-start-2 mb-1 flex flex-wrap justify-end gap-2">
      {files.map((f) => {
        const isImage = f.content_type.startsWith("image/");
        const Icon = isImage ? FileImage : FileText;
        const isImg = isImage && base;
        return (
          <button
            key={f.id}
            type="button"
            disabled={!base}
            onClick={() => setPreview(f)}
            title={f.name}
            className="border-border/60 bg-muted hover:bg-muted/70 group flex max-w-64 items-center gap-2 rounded-xl border px-3 py-2 text-left transition-colors disabled:cursor-default"
          >
            {isImg ? (
              <img
                src={previewUrl(base, f.id)}
                alt={f.name}
                className="size-9 shrink-0 rounded-md object-cover"
              />
            ) : (
              <span className="bg-background flex size-9 shrink-0 items-center justify-center rounded-md">
                <Icon className="text-muted-foreground size-4.5" />
              </span>
            )}
            <span className="min-w-0 flex-1">
              <span className="block truncate text-sm font-medium">
                {f.name}
              </span>
              {/* Zero extracted text = the assistant can't read the content;
                  amber so the chip doesn't silently look usable. */}
              {f.n_chars === 0 ? (
                <span
                  className="block truncate text-xs text-amber-600 dark:text-amber-400"
                  title={f.note}
                >
                  {f.note || "no extractable text"}
                </span>
              ) : (
                <span className="text-muted-foreground block truncate text-xs">
                  {f.note || `${f.n_chars.toLocaleString()} chars`}
                </span>
              )}
            </span>
            <Eye className="text-muted-foreground size-4 shrink-0 opacity-0 transition-opacity group-hover:opacity-100" />
          </button>
        );
      })}

      <FilePreviewDialog
        base={base}
        file={preview}
        onClose={() => setPreview(null)}
      />
    </div>
  );
};
