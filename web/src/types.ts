// Shapes mirrored from the FastAPI bridge (noir_agentic_demo/api/server.py).
// These are LOCAL DISPLAY payloads — content-bearing, never re-transmitted.

export interface SourceContext {
  domain: string;
  title: string;
  snippets: string[];
}

export interface Trace {
  step: number;
  thinking: string;
  tool_query: string | null;
  tool_reason: string | null;
  observation: string | null;
  sources: SourceContext[];
}

export interface DocChunk {
  doc: string;
  index: number;
  text: string;
  score: number;
}

export interface GateDecision {
  allowed: boolean;
  reason: string;
  minimal_query?: string;
}

// Rich payload attached to an assistant message via metadata.custom.
export interface RunPayload {
  meta: string;
  traces: Trace[];
  doc_chunks: DocChunk[];
  gate_decisions: GateDecision[];
}

export interface Config {
  deployment: string;
  backend: string;
  host: string;
  model: string;
  banner: string;
  zones: string;
  auth_enabled: boolean;
  google_client_id: string;
  password_auth: boolean;
}

export interface ConversationMeta {
  id: string;
  title: string;
  created: number;
  updated: number;
  project_id: string | null;
}

export interface Project {
  id: string;
  name: string;
  instructions: string;
  created: number;
  updated: number;
}

// A persisted, encrypted file scoped to a project or a conversation.
export interface StoredFileMeta {
  id: string;
  name: string;
  content_type: string;
  n_chars: number;
  note: string;
}

export type FilesPayload = {
  files: StoredFileMeta[];
  chunks: number;
  // The files created by THIS upload request (empty for list/delete responses).
  added?: StoredFileMeta[];
  // Encrypted blobs on disk that failed to decrypt (rotated key / corruption).
  // Surfaced as a warning so files never just silently vanish from the list.
  unreadable?: number;
};

export interface Turn {
  role: "user" | "assistant";
  content: string;
  traces: Trace[];
  doc_chunks: DocChunk[];
  files: StoredFileMeta[];
  meta: string;
}
