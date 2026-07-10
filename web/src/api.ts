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

// Wrapper that flags 401s to the session-expiry handler before returning.
async function authedFetch(input: string, init?: RequestInit): Promise<Response> {
  const res = await fetch(input, { credentials: "include", ...init });
  if (res.status === 401) onUnauthorized?.();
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

export async function createProject(
  name: string,
  instructions = "",
): Promise<Project> {
  return (
    await authedFetch("/api/projects", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, instructions }),
    })
  ).json();
}

export async function getProject(id: string): Promise<Project> {
  return (await authedFetch(`/api/projects/${id}`)).json();
}

export async function updateProject(
  id: string,
  patch: { name?: string; instructions?: string },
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

export async function uploadFiles(
  base: string,
  files: File[],
): Promise<FilesPayload> {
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
  | { type: "start"; conversation_id: string }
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
    }
  | { type: "error"; message: string }
  | ({ type: "final" } & Record<string, unknown>);

// Answer a pending search-consent prompt. Same-origin, host-local; this only
// unblocks the parked episode thread — no content goes anywhere new.
export async function submitConsent(
  pendingId: string,
  approved: boolean,
  query: string,
  auto: boolean,
): Promise<void> {
  await authedFetch("/api/chat/consent", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ pending_id: pendingId, approved, query, auto }),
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
