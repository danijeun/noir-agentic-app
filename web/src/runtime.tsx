import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import {
  useExternalStoreRuntime,
  type AppendMessage,
  type ThreadMessageLike,
} from "@assistant-ui/react";
import {
  ackConsent,
  describeError,
  getPendingConsent,
  streamChat,
  submitConsent,
  loadConversation,
  listConversations,
  createConversation,
  deleteConversation,
  patchConversation,
  truncateConversation,
} from "./api";
import { createDocumentAttachmentAdapter } from "./attachments";
import { singleFlight } from "./singleflight";
import type { PendingConsent } from "./components/ConsentDialog";
import type { RunPayload, StoredFileMeta, Trace } from "./types";

// Our own message shape. assistant-ui renders these via convertMessage; the
// rich NOIR payload rides along in metadata.custom and is read back by the
// AssistantMessage component. Nothing here is re-transmitted anywhere.
export interface UIMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  run?: RunPayload;
  working?: boolean;
  // Files attached to a user turn, rendered as ChatGPT-style chips above the
  // message text. Display metadata only; the bytes stay in the host-local store.
  files?: StoredFileMeta[];
  // Conversation this message belongs to — the preview base for its file chips.
  convId?: string;
  // Live ReAct-loop status shown by the waiting animation (e.g. "searching the
  // web"). Local-only; never re-transmitted.
  status?: string;
  // Live reasoning trace accumulated across loop steps, shown behind the
  // collapsed-by-default "Thinking" panel. Content-bearing but LOCAL DISPLAY
  // ONLY (CLAUDE.md §2.4) — streamed over the localhost bridge like answer
  // tokens, never re-transmitted.
  reasoning?: string;
  // Current loop-phase label ("Thinking", "Searching the web", …) — drives the
  // Thinking panel's live shimmer label and the waiting indicator.
  phase?: string;
  // Wall-clock seconds the reasoning took, shown as "Thought for Ns" once the
  // turn finishes. Local-only.
  durationS?: number;
}

interface ThreadInfo {
  id: string;
  title: string;
}

// Bridges the composer auto-search toggle (rendered deep inside the assistant-ui
// Thread) to the runtime state. Local-only; never re-transmitted.
export interface AutoConsentCtx {
  autoConsent: boolean;
  setAutoConsent: (v: boolean) => void;
}
const AutoConsentContext = createContext<AutoConsentCtx>({
  autoConsent: false,
  setAutoConsent: () => {},
});
export const AutoConsentProvider = AutoConsentContext.Provider;
export function useAutoConsent(): AutoConsentCtx {
  return useContext(AutoConsentContext);
}

// Loop phase → human label for the live Thinking shimmer + waiting indicator.
const PHASE_LABELS: Record<string, string> = {
  decide: "Thinking",
  search: "Searching the web",
  read: "Reading results",
  answer: "Answering",
};

function textOf(content: AppendMessage["content"]): string {
  return content
    .filter((p): p is { type: "text"; text: string } => p.type === "text")
    .map((p) => p.text)
    .join("\n")
    .trim();
}

function convertMessage(m: UIMessage): ThreadMessageLike {
  // While working we keep the text part empty so the final answer never
  // inherits loading styling; the waiting animation reads `working`/`status`
  // from metadata.custom and renders in the indicator slot.
  const hasFiles = !!m.files?.length;
  return {
    id: m.id,
    role: m.role,
    content: [{ type: "text", text: m.working ? "" : m.content }],
    metadata:
      m.run || m.working || hasFiles || m.reasoning
        ? {
            custom: {
              run: m.run,
              working: m.working,
              status: m.status,
              reasoning: m.reasoning,
              phase: m.phase,
              durationS: m.durationS,
              files: m.files,
              convId: m.convId,
            },
          }
        : undefined,
  };
}

function turnToRun(meta: string, traces: Trace[], docChunks: RunPayload["doc_chunks"]): RunPayload {
  return { meta, traces, doc_chunks: docChunks, gate_decisions: [] };
}

// Concatenate the per-step thinking traces into one trace for the Thinking
// panel (live and on reload share this shape). Steps are blank-line separated.
export function reasoningFromTraces(traces: Trace[]): string {
  return traces
    .map((t) => t.thinking?.trim())
    .filter((t): t is string => !!t)
    .join("\n\n");
}

export function useNoirRuntime(
  onActivity: () => void,
  filter = "",
  activeProjectId: string | null = null,
  // Called when the thread-list "+" starts a fresh chat, so App can leave a
  // project-overview view and show the (blank) chat composer.
  onNewThread: () => void = () => {},
  // Called when a chat is opened from the sidebar's unfiled "Chats" list, so
  // App can clear the active project scope (that list only holds unfiled chats).
  onUnfiledThreadOpened: () => void = () => {},
) {
  const [messages, setMessages] = useState<UIMessage[]>([]);
  const [isRunning, setIsRunning] = useState(false);
  // The in-flight search-consent prompt (null when none). Rendered as a modal by
  // App; resolving it POSTs back and unblocks the parked server episode.
  const [pendingConsent, setPendingConsent] = useState<PendingConsent | null>(null);
  // In-flight / failed state for the consent POST itself — the dialog stays open
  // and shows the error rather than closing on a decision that never landed.
  const [consentBusy, setConsentBusy] = useState(false);
  const [consentError, setConsentError] = useState<string | null>(null);
  // Prompts this client has already dealt with (answered, or told they expired).
  // The poll fallback below can hand us the same prompt the stream already
  // delivered, and must never resurrect one that is finished.
  const settledConsentRef = useRef<Set<string>>(new Set());

  // Show a consent prompt from EITHER delivery path (stream event or poll) and
  // acknowledge it, which is what starts the server's real decision window.
  // Idempotent by pending_id: re-showing the prompt already on screen would
  // reset the query the user is halfway through editing.
  const shownConsentIdRef = useRef<string | null>(null);
  const showConsent = useCallback((p: PendingConsent) => {
    if (settledConsentRef.current.has(p.pending_id)) return;
    if (shownConsentIdRef.current === p.pending_id) return;
    shownConsentIdRef.current = p.pending_id;
    setConsentError(null);
    setConsentBusy(false);
    setPendingConsent(p);
    void ackConsent(p.pending_id).catch(() => {
      // Best-effort: a failed ack costs a short wait, not correctness.
    });
  }, []);
  // Composer auto-search toggle. When on, web searches are approved without the
  // per-query consent dialog; the live ref lets runTask read the value at send
  // time without a stale closure. Ticking "auto-consent" in the dialog also
  // flips this on, keeping the toggle and the dialog in sync.
  const [autoConsent, setAutoConsentState] = useState(false);
  const autoConsentRef = useRef(false);
  const setAutoConsent = useCallback((v: boolean) => {
    autoConsentRef.current = v;
    setAutoConsentState(v);
  }, []);
  const [threads, setThreads] = useState<ThreadInfo[]>([]);
  const [activeThreadId, setActiveThreadId] = useState<string | undefined>(undefined);
  const convIdRef = useRef<string | null>(null);
  // Coalesces the lazy conversation creation so that concurrent callers share
  // ONE createConversation instead of each racing the null check below and
  // spawning its own conversation. assistant-ui sends every composer attachment
  // via one `Promise.all(adapter.send(...))`, so on a fresh chat N files call
  // ensureConversation() at the same instant; without this they scattered
  // across N separate chats and the turn only ever saw one file. See
  // src/singleflight.ts.
  const ensureConvFlightRef = useRef(singleFlight<string>());
  // Abort handle for the in-flight stream (backs the composer Stop button).
  const abortRef = useRef<AbortController | null>(null);
  // Files uploaded via the composer "+" that haven't been bound to a turn yet.
  // The attachment adapter pushes here on send; runTask drains it onto the
  // outgoing user message (for inline chips) and forwards the IDs to /api/chat.
  // Ordering is guaranteed by assistant-ui's composer core (verified against
  // @assistant-ui/core base-composer-runtime-core.js, v0.14.x): send() does
  // `attachments: await Promise.all(adapter.send(...))` BEFORE handleSend
  // dispatches onNew, so every upload has completed (and pushed here) before
  // runTask reads this ref — the chat request can never race an upload.
  const pendingFilesRef = useRef<StoredFileMeta[]>([]);
  const addPendingFile = useCallback((m: StoredFileMeta) => {
    pendingFilesRef.current = [...pendingFilesRef.current, m];
  }, []);
  // Live mirror of `messages` so edit/regenerate callbacks read current state
  // without going stale in their closures.
  const messagesRef = useRef<UIMessage[]>(messages);
  messagesRef.current = messages;

  // The sidebar's bottom "Chats" list always shows unfiled conversations,
  // ChatGPT-style; project chats render inside their project's slide-down in
  // ProjectsSidebar instead. activeProjectId still scopes where NEW chats are
  // filed.
  const activeProjectRef = useRef<string | null>(activeProjectId);
  activeProjectRef.current = activeProjectId;
  const refreshThreads = useCallback(async () => {
    const convs = await listConversations(null, true);
    setThreads(convs.map((c) => ({ id: c.id, title: c.title })));
  }, []);

  useEffect(() => {
    void refreshThreads();
  }, [refreshThreads]);

  // Ensure a conversation exists (creating an empty one in the active project on
  // first need) so a file attached before the first message has somewhere to
  // live and be indexed. Returns the conversation id.
  // Reset to a blank composer (no active conversation). Used by the "new chat"
  // control and when switching projects so a fresh chat lands in the right scope.
  const newThread = useCallback(() => {
    convIdRef.current = null;
    setActiveThreadId(undefined);
    setMessages([]);
  }, []);

  const ensureConversation = useCallback(async () => {
    if (convIdRef.current) return convIdRef.current;
    // Coalesce concurrent callers onto a single creation so all attachments in
    // one send land in ONE conversation (see ensureConvFlightRef). The
    // convIdRef guard above short-circuits once it exists; the null check is
    // repeated inside the flight in case another call resolved while we waited.
    return ensureConvFlightRef.current(async () => {
      if (convIdRef.current) return convIdRef.current;
      const conv = await createConversation(activeProjectRef.current);
      convIdRef.current = conv.id;
      setActiveThreadId(conv.id);
      // Only unfiled chats live in the bottom list; project chats show up in
      // the project's slide-down via the onActivity refresh.
      if (!activeProjectRef.current) {
        setThreads((prev) =>
          prev.some((t) => t.id === conv.id)
            ? prev
            : [{ id: conv.id, title: conv.title }, ...prev],
        );
      }
      return conv.id;
    });
  }, []);

  const patchLast = useCallback((patch: Partial<UIMessage>) => {
    setMessages((prev) => {
      const next = prev.slice();
      const i = next.length - 1;
      next[i] = { ...next[i], ...patch };
      return next;
    });
  }, []);

  // Append the user turn + an assistant placeholder, then stream the answer.
  // Shared by first-send, regenerate, and edit-resend; the caller is
  // responsible for any rewind (truncation) that must happen first.
  const runTask = useCallback(
    async (task: string) => {
      // Bind any composer-uploaded files to this user turn, then clear the queue.
      const files = pendingFilesRef.current;
      pendingFilesRef.current = [];
      const fileIds = files.map((f) => f.id);
      setMessages((prev) => [
        ...prev,
        {
          id: crypto.randomUUID(),
          role: "user",
          content: task,
          files: files.length ? files : undefined,
          convId: convIdRef.current ?? undefined,
        },
        { id: crypto.randomUUID(), role: "assistant", content: "", working: true },
      ]);
      setIsRunning(true);

      const ctrl = new AbortController();
      abortRef.current = ctrl;
      let streamed = "";
      // Live reasoning accumulates across loop steps regardless of whether the
      // user has the Thinking panel open — so a mid-stream click reveals an
      // already-populated, still-growing trace (never a re-fetch).
      let reasoning = "";
      let reasoningStep = -1;
      let reasoningStart = 0; // wall-clock of the first reasoning token
      try {
        let gotFinal = false;
        for await (const ev of streamChat(
          task,
          convIdRef.current,
          ctrl.signal,
          autoConsentRef.current,
          activeProjectRef.current,
          fileIds,
        )) {
          if (ev.type === "start") {
            convIdRef.current = ev.conversation_id;
            // Reflect the (possibly brand-new) thread as active immediately.
            setActiveThreadId(ev.conversation_id);
            if (!activeProjectRef.current) {
              setThreads((prev) =>
                prev.some((t) => t.id === ev.conversation_id)
                  ? prev
                  : [{ id: ev.conversation_id, title: task }, ...prev],
              );
            }
          } else if (ev.type === "status") {
            patchLast({ status: ev.text });
          } else if (ev.type === "phase") {
            const label = PHASE_LABELS[ev.phase] ?? "Thinking";
            patchLast({ phase: label, status: label });
          } else if (ev.type === "reasoning") {
            // Separate consecutive steps' reasoning with a blank line so the
            // trace reads as distinct passes (decide → read → answer).
            if (!reasoningStart) reasoningStart = Date.now();
            if (ev.step !== reasoningStep) {
              reasoning += reasoning ? "\n\n" : "";
              reasoningStep = ev.step;
            }
            reasoning += ev.text;
            patchLast({ reasoning });
          } else if (ev.type === "consent_required") {
            // The episode is parked server-side awaiting search consent. Show
            // the modal; the stream stays open and resumes once we POST back.
            // (The poll fallback may have shown this already — showConsent is
            // idempotent, so whichever path arrives first wins.)
            showConsent({
              pending_id: ev.pending_id,
              query: ev.query,
              reason: ev.reason,
              user_input: ev.user_input,
              disclosure: ev.disclosure,
              instance: ev.instance,
            });
            patchLast({ status: "waiting for search consent" });
          } else if (ev.type === "consent_expired") {
            // The server stopped waiting. Take the dialog down rather than
            // leave a modal whose buttons can no longer do anything.
            settledConsentRef.current.add(ev.pending_id);
            setPendingConsent((cur) =>
              cur?.pending_id === ev.pending_id ? null : cur,
            );
          } else if (ev.type === "token") {
            // Progressive answer: append the delta and drop the waiting state so
            // the text renders live. The `final` event later replaces this with
            // the authoritative answer (and the rich run payload).
            streamed += ev.text;
            patchLast({ content: streamed, working: false });
          } else if (ev.type === "error") {
            patchLast({ content: `Error: ${ev.message}`, working: false });
          } else if (ev.type === "final") {
            const f = ev as unknown as {
              answer: string;
              meta: string;
              traces: Trace[];
              doc_chunks: RunPayload["doc_chunks"];
              gate_decisions: RunPayload["gate_decisions"];
            };
            gotFinal = true;
            patchLast({
              content: f.answer,
              working: false,
              phase: undefined,
              durationS: reasoningStart
                ? Math.max(1, Math.round((Date.now() - reasoningStart) / 1000))
                : undefined,
              // Keep the live-streamed reasoning if the authoritative traces
              // carry none (e.g. low_effort steps the router didn't echo back),
              // so the Thinking panel never goes empty after completion.
              reasoning: reasoningFromTraces(f.traces) || reasoning || undefined,
              run: {
                meta: f.meta,
                traces: f.traces,
                doc_chunks: f.doc_chunks,
                gate_decisions: f.gate_decisions,
              },
            });
          }
        }
        if (!gotFinal) patchLast({ working: false });
      } catch (err) {
        // Abort = the user hit Stop; keep whatever streamed so far. Any other
        // error surfaces in the message body. Nothing is re-transmitted.
        if ((err as Error)?.name === "AbortError") {
          patchLast({ working: false });
        } else {
          patchLast({ content: `Error: ${(err as Error)?.message ?? err}`, working: false });
        }
      } finally {
        abortRef.current = null;
        setIsRunning(false);
        setPendingConsent(null);
        void refreshThreads();
        onActivity();
      }
    },
    [patchLast, refreshThreads, onActivity],
  );

  // Answer the in-flight consent prompt. Approving sends the (possibly edited)
  // query verbatim; cancelling declines so the agent answers from its own
  // knowledge. Either way the stream resumes on its own.
  //
  // The dialog stays OPEN until the POST succeeds. It used to close first and
  // the await had no catch, so a rejected consent POST (a 403 from the origin
  // guard, a lapsed cookie, a pending id that had already timed out) vanished
  // as an unhandled rejection: no dialog, no error, and an episode still parked
  // server-side — nothing the user could do (docs/safari-consent-plan.md §1).
  const answerConsent = useCallback(
    async (approved: boolean, query: string, auto: boolean) => {
      const p = pendingConsent;
      if (!p) return;
      setConsentBusy(true);
      setConsentError(null);
      try {
        await submitConsent(p.pending_id, approved, query, auto, p.instance);
        settledConsentRef.current.add(p.pending_id);
        // Ticking auto-consent in the dialog flips the composer toggle on so
        // the two controls always agree.
        if (approved && auto) setAutoConsent(true);
        setPendingConsent(null);
      } catch (err) {
        setConsentError(
          describeError(err, "Could not send your decision — please try again."),
        );
      } finally {
        setConsentBusy(false);
      }
    },
    [pendingConsent, setAutoConsent],
  );

  // Poll fallback (docs/safari-consent-plan.md §4 Tier 2). While a turn is
  // running and no prompt is on screen, ask the server whether one is waiting.
  // This is what makes consent survive a stream event that never arrives —
  // buffered by an intermediary, dropped, or lost to a flaky mobile connection.
  // Same-origin and host-local: it adds no exposure, only a second way to see
  // something the server already decided to show this user.
  useEffect(() => {
    if (!isRunning || pendingConsent) return;
    let stop = false;
    const tick = async () => {
      try {
        const { pending } = await getPendingConsent();
        if (!stop && pending) showConsent(pending);
      } catch {
        // Offline/401 — the stream path is still primary; stay quiet.
      }
    };
    const id = setInterval(() => void tick(), 2000);
    return () => {
      stop = true;
      clearInterval(id);
    };
  }, [isRunning, pendingConsent, showConsent]);

  const onConsentSubmit = useCallback(
    (query: string, auto: boolean) => answerConsent(true, query, auto),
    [answerConsent],
  );

  const onConsentCancel = useCallback(
    () => answerConsent(false, "", false),
    [answerConsent],
  );

  const onNew = useCallback(
    async (message: AppendMessage) => {
      const task = textOf(message.content);
      if (!task) return;
      await runTask(task);
    },
    [runTask],
  );

  // Rewind to the user turn at `userIndex`, re-send it (optionally with edited
  // text), and stream a fresh answer. Backs both regenerate and edit-resend.
  const resendFrom = useCallback(
    async (userIndex: number, newText: string) => {
      if (!newText.trim()) return;
      abortRef.current?.abort();
      // `userIndex` user/assistant turns precede the one we're re-sending, so
      // the backend store must keep exactly that many turns.
      if (convIdRef.current) {
        await truncateConversation(convIdRef.current, userIndex);
      }
      setMessages((prev) => prev.slice(0, userIndex));
      await runTask(newText);
    },
    [runTask],
  );

  // Stop the in-flight generation (composer Stop button).
  const onCancel = useCallback(async () => {
    abortRef.current?.abort();
  }, []);

  // Regenerate the assistant reply to the user turn identified by `parentId`.
  const onReload = useCallback(
    async (parentId: string | null) => {
      const msgs = messagesRef.current;
      const idx = parentId ? msgs.findIndex((m) => m.id === parentId) : 0;
      if (idx < 0) return;
      await resendFrom(idx, msgs[idx]?.content ?? "");
    },
    [resendFrom],
  );

  // Edit-and-resend a user turn: replace its text and re-run from that point.
  const onEdit = useCallback(
    async (message: AppendMessage) => {
      const msgs = messagesRef.current;
      const parentIdx = message.parentId
        ? msgs.findIndex((m) => m.id === message.parentId)
        : -1;
      const editIndex = parentIdx + 1; // the user turn right after its parent
      await resendFrom(editIndex, textOf(message.content));
    },
    [resendFrom],
  );

  // Open a conversation by id: load its turns into the message store and mark
  // it active. Shared by the thread-list adapter and the content-search results
  // list, which both need to switch the visible thread.
  const switchToThread = useCallback(async (id: string) => {
    const turns = await loadConversation(id);
    convIdRef.current = id;
    setActiveThreadId(id);
    setMessages(
      turns.map((t) => ({
        id: crypto.randomUUID(),
        role: t.role,
        content: t.content,
        files: t.files?.length ? t.files : undefined,
        convId: id,
        run:
          t.role === "assistant"
            ? turnToRun(t.meta, t.traces, t.doc_chunks)
            : undefined,
        reasoning:
          t.role === "assistant" ? reasoningFromTraces(t.traces) : undefined,
      })),
    );
  }, []);

  const runtime = useExternalStoreRuntime({
    messages,
    isRunning,
    onNew,
    onCancel,
    onReload,
    onEdit,
    convertMessage,
    adapters: {
      attachments: createDocumentAttachmentAdapter(
        ensureConversation,
        onActivity,
        addPendingFile,
      ),
      threadList: {
        threadId: activeThreadId,
        // Client-side title search over the (host-local) conversation list.
        threads: threads
          .filter((t) =>
            filter ? t.title.toLowerCase().includes(filter.toLowerCase()) : true,
          )
          .map((t) => ({ status: "regular" as const, id: t.id, title: t.title })),
        onSwitchToNewThread: () => {
          newThread();
          onNewThread();
        },
        onSwitchToThread: async (id) => {
          onUnfiledThreadOpened();
          await switchToThread(id);
        },
        onRename: async (id, newTitle) => {
          const title = newTitle.trim();
          if (!title) return;
          // Optimistic: reflect the new title immediately, then persist.
          setThreads((prev) =>
            prev.map((t) => (t.id === id ? { ...t, title } : t)),
          );
          await patchConversation(id, { title });
          await refreshThreads();
        },
        onDelete: async (id) => {
          await deleteConversation(id);
          if (convIdRef.current === id) {
            convIdRef.current = null;
            setActiveThreadId(undefined);
            setMessages([]);
          }
          await refreshThreads();
          onActivity();
        },
      },
    },
  });

  return {
    runtime,
    activeThreadId,
    switchToThread,
    newThread,
    refreshThreads,
    pendingConsent,
    consentBusy,
    consentError,
    onConsentSubmit,
    onConsentCancel,
    autoConsent,
    setAutoConsent,
  };
}
