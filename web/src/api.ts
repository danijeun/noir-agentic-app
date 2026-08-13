import type {
  Config,
  ConversationMeta,
  FilesPayload,
  Project,
  Turn,
} from "./types";

// All requests are same-origin to the local FastAPI bridge. No external hosts.
// credentials:"include" carries the session cookie (also needed cross-port in
// the Vite dev proxy setup).
const withCreds: RequestInit = { credentials: "include" };

// Session-expiry hook: a 401 from a data route means the cookie lapsed; App
// registers a handler that drops back to the sign-in screen.
let onUnauthorized: (() => void) | null = null;
export function setUnauthorizedHandler(fn: (() => void) | null): void {
  onUnauthorized = fn;
}

/** A non-2xx response from the bridge, carrying the server's own `detail`.
 *
 * The bridge returns two different JSON shapes: the route's payload on success,
 * and FastAPI's `{"detail": "..."}` on every error. Callers used to `.json()`
 * both indiscriminately, so an error body silently became a payload with all
 * fields `undefined` — which then blew up far from the cause (e.g. a 413 upload
 * turned into "Cannot read properties of undefined (reading 'length')" inside a
 * render). Failing loudly here keeps the message the server actually sent. */
export class ApiError extends Error {
  readonly status: number;
  readonly detail: string;

  constructor(status: number, detail: string) {
    super(detail || `request failed (HTTP ${status})`);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

/** Pull FastAPI's `detail` out of an error body without assuming it is JSON —
 * a proxy or gateway can return HTML for a 502/504. Never throws. */
async function errorDetail(res: Response): Promise<string> {
  let body = "";
  try {
    body = await res.text();
  } catch {
    return "";
  }
  try {
    const parsed: unknown = JSON.parse(body);
    if (parsed && typeof parsed === "object" && "detail" in parsed) {
      const d = (parsed as { detail: unknown }).detail;
      if (typeof d === "string") return d;
      // Pydantic validation errors arrive as a list of objects.
      if (Array.isArray(d)) return d.map((e) => String((e as { msg?: unknown })?.msg ?? e)).join("; ");
    }
  } catch {
    // Not JSON (HTML gateway page) — fall through to the generic message.
  }
  return "";
}

/** Turn a caught value into something worth showing a user. Prefers the
 * server's own `detail`; maps the statuses a user can actually act on. */
export function describeError(e: unknown, fallback: string): string {
  if (e instanceof ApiError) {
    if (e.detail) return e.detail;
    if (e.status === 401) return "Your session expired — please sign in again.";
    if (e.status === 413) return "That file is too large.";
    if (e.status === 429) return "Too many requests — please wait a moment.";
    if (e.status >= 500) return "The server is temporarily unavailable. Please try again.";
    return `${fallback} (HTTP ${e.status})`;
  }
  // Network failure / offline — fetch rejects with a TypeError.
  if (e instanceof TypeError) return "Could not reach the server. Check your connection.";
  return fallback;
}

// Wrapper that flags 401s to the session-expiry handler, then REJECTS any
// non-2xx so callers never parse an error body as a success payload.
async function authedFetch(input: string, init?: RequestInit): Promise<Response> {
  const res = await fetch(input, { credentials: "include", ...init });
  if (res.status === 401) onUnauthorized?.();
  if (!res.ok) throw new ApiError(res.status, await errorDetail(res));
  return res;
}

export async function getConfig(): Promise<Config> {
  return (await fetch("/api/config", withCreds)).json();
}

export async function listConversations(
  projectId?: string | null,
  unfiled = false,
): Promise<ConversationMeta[]> {
  const q = new URLSearchParams();
  if (projectId) q.set("project_id", projectId);
  if (unfiled) q.set("unfiled", "true");
  const qs = q.toString();
  return (await authedFetch(`/api/conversations${qs ? `?${qs}` : ""}`)).json();
}

// A ChatGPT-style search hit: a conversation matched by title or by message
// content. `snippet` is a short window around the first content match (empty
// for title matches). Decrypt-and-scan happens server-side, host-local.
export interface ConversationSearchHit {
  id: string;
  title: string;
  updated: number;
  snippet: string;
  matched_in: "title" | "content";
}

export async function searchConversations(
  q: string,
  projectId?: string | null,
  unfiled = false,
): Promise<ConversationSearchHit[]> {
  const params = new URLSearchParams({ q });
  if (projectId) params.set("project_id", projectId);
  if (unfiled) params.set("unfiled", "true");
  return (
    await authedFetch(`/api/conversations/search?${params.toString()}`)
  ).json();
}

export async function createConversation(
  projectId?: string | null,
): Promise<ConversationMeta> {
  return (
    await authedFetch("/api/conversations", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ project_id: projectId ?? null }),
    })
  ).json();
}

export async function patchConversation(
  id: string,
  patch: { title?: string; project_id?: string | null; move_project?: boolean },
): Promise<ConversationMeta> {
  return (
    await authedFetch(`/api/conversations/${id}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    })
  ).json();
}

export async function loadConversation(id: string): Promise<Turn[]> {
  return (await authedFetch(`/api/conversations/${id}`)).json();
}

export async function deleteConversation(id: string): Promise<void> {
  await authedFetch(`/api/conversations/${id}`, { method: "DELETE" });
}

// Decrypted conversation JSON for a host-local backup download.
export interface ConversationExport {
  version: number;
  title: string;
  turns: Turn[];
}

export async function exportConversation(id: string): Promise<ConversationExport> {
  return (await authedFetch(`/api/conversations/${id}/export`)).json();
}

export async function importConversation(
  payload: ConversationExport,
): Promise<{ id: string; title: string; turns: number }> {
  return (
    await authedFetch("/api/conversations/import", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    })
  ).json();
}

export async function truncateConversation(id: string, keep: number): Promise<void> {
  await authedFetch(`/api/conversations/${id}/truncate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ keep }),
  });
}

// ---- projects ------------------------------------------------------------
export async function listProjects(): Promise<Project[]> {
  return (await authedFetch("/api/projects")).json();
}

export async function createProject(name: string): Promise<Project> {
  return (
    await authedFetch("/api/projects", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name }),
    })
  ).json();
}

export async function getProject(id: string): Promise<Project> {
  return (await authedFetch(`/api/projects/${id}`)).json();
}

export async function updateProject(
  id: string,
  patch: { name?: string },
): Promise<Project> {
  return (
    await authedFetch(`/api/projects/${id}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    })
  ).json();
}

export async function deleteProject(id: string): Promise<void> {
  await authedFetch(`/api/projects/${id}`, { method: "DELETE" });
}

// ---- files (project- or conversation-scoped) -----------------------------
// `base` is the owning resource path: `/api/projects/<pid>` or
// `/api/conversations/<cid>`. Everything is host-local + encrypted at rest.
export async function listFiles(base: string): Promise<FilesPayload> {
  return (await authedFetch(`${base}/files`)).json();
}

// Mirrors the server's hard caps (api/server.py: MAX_UPLOAD_BYTES /
// MAX_UPLOAD_FILES). Checked client-side too so an oversized file fails
// instantly with a legible message instead of after a long upload that the
// bridge then rejects with a 413.
export const MAX_UPLOAD_BYTES = 20 * 1024 * 1024;
export const MAX_UPLOAD_FILES = 10;

const mb = (n: number) => `${Math.round(n / (1024 * 1024))} MB`;

/** Reject a batch that the server would 413 anyway. Returns the offending
 * message, or null when the batch is acceptable. */
export function checkUploadLimits(files: File[]): string | null {
  if (files.length > MAX_UPLOAD_FILES) {
    return `Too many files at once (max ${MAX_UPLOAD_FILES}). Please upload them in smaller batches.`;
  }
  const tooBig = files.find((f) => f.size > MAX_UPLOAD_BYTES);
  if (tooBig) {
    return `"${tooBig.name}" is ${mb(tooBig.size)} — the limit is ${mb(MAX_UPLOAD_BYTES)}.`;
  }
  return null;
}

export async function uploadFiles(
  base: string,
  files: File[],
): Promise<FilesPayload> {
  const problem = checkUploadLimits(files);
  if (problem) throw new ApiError(413, problem);
  const form = new FormData();
  for (const f of files) form.append("files", f);
  return (await authedFetch(`${base}/files`, { method: "POST", body: form })).json();
}

export async function deleteFile(base: string, fileId: string): Promise<FilesPayload> {
  return (
    await authedFetch(`${base}/files/${fileId}`, { method: "DELETE" })
  ).json();
}

// Same-origin URL for a verbatim preview of the original bytes (host-local).
export function previewUrl(base: string, fileId: string): string {
  return `${base}/files/${fileId}/preview`;
}

export type ChatEvent =
  // `pad` is server-side filler on the first line so intermediaries flush the
  // stream early instead of holding our small chunks; `heartbeat` is the same
  // idea during idle gaps. Both are contentless and ignored by the UI.
  | { type: "start"; conversation_id: string; pad?: string }
  | { type: "heartbeat" }
  | { type: "status"; step: number; text: string }
  | { type: "token"; text: string }
  | { type: "reasoning"; step: number; text: string }
  | { type: "phase"; step: number; phase: string }
  | {
      type: "consent_required";
      pending_id: string;
      query: string;
      reason: string;
      user_input: string;
      disclosure: string;
      instance?: string;
    }
  // The server stopped waiting on a prompt (never acknowledged, or shown but
  // never answered). The UI takes the dialog down with an explanation instead
  // of leaving a modal whose decision can no longer be delivered.
  | { type: "consent_expired"; pending_id: string }
  | { type: "error"; message: string }
  | ({ type: "final" } & Record<string, unknown>);

// Answer a pending search-consent prompt. Same-origin, host-local; this only
// unblocks the parked episode thread — no content goes anywhere new.
// `instance` is echoed back from the prompt so the server can distinguish "this
// decision reached the wrong backend" from "this prompt timed out".
export async function submitConsent(
  pendingId: string,
  approved: boolean,
  query: string,
  auto: boolean,
  instance?: string,
): Promise<void> {
  await authedFetch("/api/chat/consent", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      pending_id: pendingId,
      approved,
      query,
      auto,
      instance: instance ?? null,
    }),
  });
}

// Poll fallback for the `consent_required` stream event. The dialog must not
// depend on one small NDJSON line surviving the network: if that line is
// buffered or lost, this route still surfaces the prompt (host-local, read-only
// — it returns what the server already composed for this user).
export async function getPendingConsent(): Promise<{
  pending:
    | {
        pending_id: string;
        query: string;
        reason: string;
        user_input: string;
        disclosure: string;
        instance?: string;
      }
    | null;
  instance: string;
}> {
  return (await authedFetch("/api/chat/pending")).json();
}

// Tell the server a human is actually looking at the prompt. Until this lands,
// the episode gives up in seconds rather than parking on a dialog that may
// never have been delivered. Best-effort: failures are non-fatal.
export async function ackConsent(pendingId: string): Promise<void> {
  await authedFetch("/api/chat/consent/ack", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ pending_id: pendingId }),
  });
}

// POST the task and yield NDJSON events from the streaming response. The agent
// self-decides know-vs-search server-side ("auto"); the UI exposes no mode
// override, so no mode is sent.
export async function* streamChat(
  task: string,
  conversationId: string | null,
  signal: AbortSignal,
  autoConsent = false,
  projectId: string | null = null,
  fileIds: string[] = [],
): AsyncGenerator<ChatEvent> {
  const res = await fetch("/api/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      task,
      conversation_id: conversationId,
      auto_consent: autoConsent,
      project_id: projectId,
      file_ids: fileIds,
    }),
    credentials: "include",
    signal,
  });
  if (res.status === 401) {
    onUnauthorized?.();
    throw new Error("session expired");
  }
  if (!res.body) throw new Error("no response body");

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    let nl: number;
    while ((nl = buf.indexOf("\n")) >= 0) {
      const line = buf.slice(0, nl).trim();
      buf = buf.slice(nl + 1);
      if (line) yield JSON.parse(line) as ChatEvent;
    }
  }
  const tail = buf.trim();
  if (tail) yield JSON.parse(tail) as ChatEvent;
}
