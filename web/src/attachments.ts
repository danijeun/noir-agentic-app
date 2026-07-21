import type {
  AttachmentAdapter,
  CompleteAttachment,
  PendingAttachment,
} from "@assistant-ui/react";
import { describeError, uploadFiles } from "./api";

// Bridges the composer "+" attachment button to NOIR's host-local file ingest.
// Files attached here are scoped to the CURRENT CONVERSATION: on send they are
// uploaded to /api/conversations/<id>/files (creating the conversation first if
// needed), where they are parsed, chunked, encrypted, and indexed locally; the
// controller later retrieves only the relevant excerpts into the prompt
// (CLAUDE.md §3). We deliberately do NOT put the file's text into the message
// content — that would bypass chunking and bloat the 64K context. The chip is
// display-only; retrieval is handled server-side. Nothing leaves the host
// except, as retrieved excerpts, through the router.
// Kept in sync with the server's extractor (documents/extract.py: _TEXT_EXTS
// plus the two parsed formats). The composer used to accept a much narrower
// list than the backend could actually read, so ordinary source/text files
// (.rst, .c, .cpp, .sh, .xml, .css, .sql, .tsv, .ini, …) were rejected in the
// browser even though ingest handles them fine.
const ACCEPT = [
  ".pdf,.docx",
  ".txt,.md,.markdown,.rst,.csv,.tsv,.log",
  ".py,.js,.ts,.tsx,.jsx,.java,.c,.h,.cpp,.hpp,.go,.rs,.rb,.php,.swift,.kt,.scala,.sh,.bash",
  ".json,.yaml,.yml,.toml,.ini,.cfg,.xml,.html,.css,.sql",
  "application/pdf",
  "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  "text/plain",
].join(",");

import type { StoredFileMeta } from "./types";

export function createDocumentAttachmentAdapter(
  ensureConversation: () => Promise<string>,
  onIngested: () => void,
  // Called with the file's stored metadata once it is ingested, so the runtime
  // can attach it to the outgoing user turn (for inline chips + persistence).
  onUploaded: (meta: StoredFileMeta) => void,
): AttachmentAdapter {
  return {
    accept: ACCEPT,

    async add({ file }): Promise<PendingAttachment> {
      return {
        id: `${file.name}-${file.size}`,
        type: "document",
        name: file.name,
        contentType: file.type,
        file,
        status: { type: "requires-action", reason: "composer-send" },
      };
    },

    async send(attachment): Promise<CompleteAttachment> {
      const convId = await ensureConversation();
      let r;
      try {
        r = await uploadFiles(`/api/conversations/${convId}`, [attachment.file]);
      } catch (e) {
        // Surface the real reason (size cap, expired session, …) to the
        // composer. Previously an `?? []` here reported a FAILED upload as a
        // complete attachment, so the chip looked fine while the file was
        // never stored and the model could not see it.
        throw new Error(
          describeError(e, `Could not upload "${attachment.file.name}".`),
        );
      }
      for (const m of r.added ?? []) onUploaded(m);
      onIngested();
      return {
        ...attachment,
        status: { type: "complete" },
        // Empty content: the document is in the local store and reaches the
        // prompt only as retrieved excerpts, never as raw inline text here.
        content: [],
      };
    },

    async remove() {
      // Documents persist in the host-local store for the session; the sidebar
      // (thread-list panel) exposes an explicit clear. Removing the chip does
      // not evict the indexed document.
    },
  };
}
