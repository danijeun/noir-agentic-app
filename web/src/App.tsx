import { useCallback, useEffect, useState } from "react";
import { AssistantRuntimeProvider } from "@assistant-ui/react";
import {
  ChevronRight,
  LogOut,
  Menu,
  MessagesSquare,
  Search,
  ShieldAlert,
  ShieldCheck,
  SquarePen,
} from "lucide-react";
import { Logo } from "./components/Logo";
import { Thread } from "./components/assistant-ui/thread";
import { ThreadList } from "./components/assistant-ui/thread-list";
import { ConversationSearchResults } from "./components/ConversationSearchResults";
import { AuthScreen } from "./components/auth/AuthScreen";
import { AccountDialog } from "./components/auth/AccountDialog";
import { ChatFilesBar } from "./components/ChatFilesBar";
import { ProjectsSidebar } from "./components/ProjectsSidebar";
import { ProjectOverview } from "./components/ProjectOverview";
import { PrivacyDialog } from "./components/PrivacyDialog";
import { ConsentDialog } from "./components/ConsentDialog";
import { BackupControls } from "./components/BackupControls";
import { TooltipProvider } from "./components/ui/tooltip";
import { useNoirRuntime, AutoConsentProvider } from "./runtime";
import * as api from "./api";
import { setUnauthorizedHandler } from "./api";
import * as auth from "./auth";
import type { Config } from "./types";
import type { Me } from "./auth";

type AuthState =
  | { status: "loading" }
  | { status: "anon" }
  | { status: "authed"; user: Me | null };

export default function App() {
  const [config, setConfig] = useState<Config | null>(null);
  const [authState, setAuthState] = useState<AuthState>({ status: "loading" });

  // Re-check the session and flip to authed/anon. Shared by first load, a
  // successful password sign-in, and the 401 session-expiry handler.
  const refreshSession = useCallback(async () => {
    const user = await auth.me();
    setAuthState(user ? { status: "authed", user } : { status: "anon" });
  }, []);

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      const cfg = await api.getConfig();
      if (cancelled) return;
      setConfig(cfg);

      if (!cfg.auth_enabled) {
        setAuthState({ status: "authed", user: null });
        return;
      }
      // Process a Google redirect (?code=...) if present, then check session.
      await auth.handleRedirect(cfg.google_client_id);
      if (cancelled) return;
      await refreshSession();
    })();
    return () => {
      cancelled = true;
    };
  }, [refreshSession]);

  // Any data route returning 401 mid-session (expired cookie) drops us back to
  // the sign-in screen instead of failing silently.
  useEffect(() => {
    setUnauthorizedHandler(() => {
      if (config?.auth_enabled) setAuthState({ status: "anon" });
    });
    return () => setUnauthorizedHandler(null);
  }, [config]);

  if (authState.status === "loading" || !config) {
    return <div className="grid h-screen w-screen place-items-center text-muted-foreground text-sm">Loading…</div>;
  }

  if (authState.status === "anon") {
    return <AuthScreen config={config} onAuthed={() => void refreshSession()} />;
  }

  return <AuthedApp config={config} user={authState.user} />;
}

function AuthedApp({ config, user }: { config: Config; user: Me | null }) {
  const [search, setSearch] = useState("");
  const [docRefresh, setDocRefresh] = useState(0);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  // Active project scope (null = Home / unfiled chats). Drives the conversation
  // list, where new chats are filed, and which shared files/instructions apply.
  const [activeProjectId, setActiveProjectId] = useState<string | null>(null);
  const [projectRefresh, setProjectRefresh] = useState(0);
  // Which surface fills the main pane: an open/blank chat, or the selected
  // project's overview page (ChatGPT-style). Selecting a project lands on its
  // overview; starting or opening a chat shows the thread.
  const [mainView, setMainView] = useState<"chat" | "project">("chat");
  // Whether the sidebar "Chats" folder (unfiled conversations) is expanded.
  const [chatsOpen, setChatsOpen] = useState(true);
  // onActivity fires after a chat turn or a document ingest; bump the refresh
  // key so the open files surface (chat bar / project page) reflects new uploads.
  const {
    runtime,
    activeThreadId,
    switchToThread,
    newThread,
    refreshThreads,
    pendingConsent,
    onConsentSubmit,
    onConsentCancel,
    autoConsent,
    setAutoConsent,
  } = useNoirRuntime(
    () => setDocRefresh((k) => k + 1),
    search,
    activeProjectId,
    () => setMainView("chat"), // thread-list "+" → leave the project page
    () => setActiveProjectId(null), // unfiled chat opened → clear project scope
  );

  // Opening any conversation (thread list, search results, project page) shows
  // the chat surface.
  useEffect(() => {
    if (activeThreadId) setMainView("chat");
  }, [activeThreadId]);

  const selectProject = (id: string | null) => {
    setActiveProjectId(id);
    newThread(); // clear the open chat; scope is now the selected project
    setSidebarOpen(false);
    setMainView(id ? "project" : "chat");
  };

  const offline = config.backend === "stub";
  const hostedPlaintext = config.banner?.includes("DOES see plaintext");
  const warn = offline || hostedPlaintext;

  return (
    <AssistantRuntimeProvider runtime={runtime}>
     <AutoConsentProvider value={{ autoConsent, setAutoConsent }}>
      <TooltipProvider>
        <div className="flex h-screen w-screen overflow-hidden">
          {/* Mobile backdrop when the drawer is open */}
          {sidebarOpen && (
            <div
              className="bg-black/40 fixed inset-0 z-30 md:hidden"
              onClick={() => setSidebarOpen(false)}
            />
          )}

          {/* Left rail: conversation history. Static on desktop, slide-in
              drawer on mobile (md:translate-x-0). */}
          <aside
            className={`bg-card fixed inset-y-0 left-0 z-40 flex h-full w-64 shrink-0 flex-col border-r transition-transform md:static md:translate-x-0 ${
              sidebarOpen ? "translate-x-0" : "-translate-x-full"
            }`}
          >
            <div className="flex items-center gap-2 border-b px-3 py-3">
              <Logo className="size-6 rounded-md" />
              <span className="text-sm font-semibold">NOIR</span>
              <div className="ml-auto flex items-center gap-2">
                <BackupControls
                  activeThreadId={activeThreadId}
                  onImported={() => void refreshThreads()}
                />
              </div>
            </div>

            {/* New chat (unfiled) + conversation search: full-text over titles
                + message content (server-side, host-local decrypt-and-scan).
                Results replace the list below while a query is active. */}
            <div className="border-b px-2 py-2">
              <button
                className="text-muted-foreground hover:bg-accent/50 hover:text-foreground mb-1.5 flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-sm"
                onClick={() => selectProject(null)}
              >
                <SquarePen className="size-4" /> New chat
              </button>
              <div className="relative">
                <Search className="text-muted-foreground/60 pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2" />
                <input
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                  placeholder="Search chats"
                  className="border-border/60 focus:border-foreground/30 w-full rounded-md border bg-background py-1.5 pl-8 pr-2 text-xs outline-none"
                />
              </div>
            </div>

            {/* One scrollable rail (ChatGPT-style): projects with their chats
                sliding down in place, then the unfiled chats below. */}
            <div className="flex-1 overflow-y-auto">
              {search.trim().length >= 2 ? (
                <div className="p-2">
                  <ConversationSearchResults
                    query={search}
                    activeThreadId={activeThreadId}
                    onSelect={(id) => {
                      void switchToThread(id);
                      setSidebarOpen(false);
                    }}
                  />
                </div>
              ) : (
                <>
                  <ProjectsSidebar
                    activeProjectId={activeProjectId}
                    activeThreadId={activeThreadId}
                    onSelect={selectProject}
                    onOpenChat={(projectId, convId) => {
                      setActiveProjectId(projectId);
                      void switchToThread(convId);
                      setSidebarOpen(false);
                    }}
                    onChatDeleted={(convId) => {
                      if (activeThreadId === convId) newThread();
                      setProjectRefresh((k) => k + 1);
                    }}
                    refreshKey={projectRefresh + docRefresh}
                  />
                  {/* Unfiled chats live in their own collapsible "Chats"
                      folder, same slide-down as the projects above. */}
                  <div className="px-2 pb-2">
                    <button
                      className="text-muted-foreground hover:bg-accent/50 flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-sm"
                      onClick={() => setChatsOpen((v) => !v)}
                    >
                      <MessagesSquare className="size-4 shrink-0" />
                      <span className="min-w-0 flex-1 truncate">Chats</span>
                      <ChevronRight
                        className={`size-3.5 shrink-0 transition-transform duration-200 ${
                          chatsOpen ? "rotate-90" : ""
                        }`}
                      />
                    </button>
                    <div
                      className={`grid transition-[grid-template-rows] duration-200 ease-out ${
                        chatsOpen ? "grid-rows-[1fr]" : "grid-rows-[0fr]"
                      }`}
                    >
                      <div className="overflow-hidden">
                        <div className="ml-3 border-l pl-2 pt-0.5">
                          <ThreadList />
                        </div>
                      </div>
                    </div>
                  </div>
                </>
              )}
            </div>

            {/* Signed-in user + logout */}
            {user && (
              <div className="flex items-center gap-2 border-t px-3 py-2">
                <div className="min-w-0 flex-1">
                  <div className="text-muted-foreground/70 text-xs">Signed in</div>
                  <div className="truncate text-xs" title={user.email}>
                    {user.email}
                  </div>
                </div>
                <AccountDialog
                  user={user}
                  passwordAccount={user.sub.startsWith("pw:")}
                />
                <button
                  className="text-muted-foreground hover:text-foreground"
                  title="Sign out"
                  onClick={async () => {
                    await auth.logout();
                    window.location.reload();
                  }}
                >
                  <LogOut className="size-4" />
                </button>
              </div>
            )}

            {/* Privacy posture banner — opens the explainer */}
            <div className="border-t p-2">
              <PrivacyDialog
                config={config}
                trigger={
                  <button
                    className={`flex w-full items-start gap-1.5 rounded-md px-2.5 py-1.5 text-left text-[11px] leading-snug ${
                      warn
                        ? "bg-amber-500/10 text-amber-500"
                        : "bg-emerald-500/10 text-emerald-500"
                    }`}
                    title="What privacy guarantee applies?"
                  >
                    {warn ? (
                      <ShieldAlert className="mt-0.5 size-3.5 shrink-0" />
                    ) : (
                      <ShieldCheck className="mt-0.5 size-3.5 shrink-0" />
                    )}
                    <span>
                      {warn
                        ? "Hosted router sees plaintext (demo)"
                        : "Plaintext stays on host"}
                    </span>
                  </button>
                }
              />
            </div>
          </aside>

          <main className="flex min-w-0 flex-1 flex-col">
            {/* Mobile top bar: hamburger to open the conversation drawer */}
            <div className="flex items-center gap-2 border-b px-3 py-2 md:hidden">
              <button
                className="text-muted-foreground hover:text-foreground"
                aria-label="Open menu"
                onClick={() => setSidebarOpen(true)}
              >
                <Menu className="size-5" />
              </button>
              <Logo className="size-5 rounded" />
              <span className="text-sm font-semibold">NOIR</span>
            </div>
            {mainView === "project" && activeProjectId ? (
              <ProjectOverview
                projectId={activeProjectId}
                refreshKey={docRefresh + projectRefresh}
                onOpenChat={(id) => {
                  void switchToThread(id);
                  setMainView("chat");
                }}
                onNewChat={() => {
                  newThread();
                  setMainView("chat");
                }}
                onDeleted={() => {
                  selectProject(null);
                  setProjectRefresh((k) => k + 1);
                }}
                onChanged={() => setProjectRefresh((k) => k + 1)}
              />
            ) : (
              <>
                <ChatFilesBar convId={activeThreadId} refreshKey={docRefresh} />
                <Thread />
              </>
            )}
          </main>
        </div>
        <ConsentDialog
          pending={pendingConsent}
          onSubmit={(query, auto) => void onConsentSubmit(query, auto)}
          onCancel={() => void onConsentCancel()}
        />
      </TooltipProvider>
     </AutoConsentProvider>
    </AssistantRuntimeProvider>
  );
}
