import { useEffect, useState, type FC } from "react";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { previewUrl } from "@/api";
import type { StoredFileMeta } from "@/types";

// ChatGPT-style preview of a stored file. The bytes come straight from the
// host-local encrypted store (GET <base>/files/<id>/preview) — nothing leaves
// the host. PDFs and images render natively in an <iframe>; everything else is
// fetched and shown as text.
export const FilePreviewDialog: FC<{
  base: string;
  file: StoredFileMeta | null;
  onClose: () => void;
}> = ({ base, file, onClose }) => {
  const [text, setText] = useState<string | null>(null);
  const url = file ? previewUrl(base, file.id) : "";
  const ct = file?.content_type ?? "";
  const isPdf = ct.includes("pdf");
  const isImage = ct.startsWith("image/");
  const native = isPdf || isImage;

  useEffect(() => {
    setText(null);
    if (!file || native) return;
    let cancelled = false;
    void (async () => {
      const res = await fetch(url, { credentials: "include" });
      const body = await res.text();
      if (!cancelled) setText(body);
    })();
    return () => {
      cancelled = true;
    };
  }, [file, native, url]);

  return (
    <Dialog open={!!file} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-w-3xl">
        <DialogHeader>
          <DialogTitle className="truncate" title={file?.name}>
            {file?.name}
          </DialogTitle>
        </DialogHeader>
        <div className="h-[70vh] overflow-auto rounded-md border">
          {!file ? null : isImage ? (
            <img src={url} alt={file.name} className="mx-auto max-h-full" />
          ) : isPdf ? (
            <iframe src={url} title={file.name} className="h-full w-full" />
          ) : text === null ? (
            <div className="text-muted-foreground p-4 text-sm">Loading…</div>
          ) : (
            <pre className="whitespace-pre-wrap p-4 text-xs leading-relaxed">
              {text}
            </pre>
          )}
        </div>
        {file?.note && (
          <div className="text-muted-foreground text-xs">{file.note}</div>
        )}
      </DialogContent>
    </Dialog>
  );
};
