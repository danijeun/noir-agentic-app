import { useCallback, useEffect, useState, type FC } from "react";
import { ChevronRight, FolderPlus, Folder, Trash2 } from "lucide-react";
import * as api from "@/api";
import type { ConversationMeta, Project } from "@/types";

// Projects section of the left rail (above the unfiled chat list), ChatGPT-
// style: each project row expands in place (slide-down) to reveal the chats
// filed inside it. Clicking a project selects it (its overview fills the main
// pane) and toggles the expansion; clicking one of its chats opens that chat
// scoped to the project. All host-local.
export const ProjectsSidebar: FC<{
  activeProjectId: string | null;
  activeThreadId?: string;
  onSelect: (id: string | null) => void;
  onOpenChat: (projectId: string, convId: string) => void;
  onChatDeleted: (convId: string) => void;
  refreshKey?: number;
  onChanged?: () => void;
}> = ({
  activeProjectId,
  activeThreadId,
  onSelect,
  onOpenChat,
  onChatDeleted,
  refreshKey,
  onChanged,
}) => {
  const [projects, setProjects] = useState<Project[]>([]);
  const [creating, setCreating] = useState(false);
  const [name, setName] = useState("");
  // Which projects are expanded, and each expanded project's chat list.
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [chats, setChats] = useState<Record<string, ConversationMeta[]>>({});

  const load = async () => setProjects(await api.listProjects());

  const loadChats = useCallback(async (projectId: string) => {
    const convs = await api.listConversations(projectId);
    setChats((prev) => ({ ...prev, [projectId]: convs }));
  }, []);

  useEffect(() => {
    void load();
  }, [refreshKey]);

  // Keep expanded projects' chat lists fresh (new chats land after a turn).
  useEffect(() => {
    for (const id of expanded) void loadChats(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [refreshKey, expanded, loadChats]);

  const create = async () => {
    const trimmed = name.trim();
    if (!trimmed) return;
    const p = await api.createProject(trimmed);
    setName("");
    setCreating(false);
    await load();
    onSelect(p.id);
    setExpanded((prev) => new Set(prev).add(p.id));
    onChanged?.();
  };

  // Clicking a project row always navigates: open its overview in the main
  // pane (even if it's already the active project — e.g. to get back from an
  // open chat) and make sure its chat list is expanded. Collapsing is the
  // chevron's job (toggleExpanded), so tidying the rail never navigates.
  const clickProject = (id: string) => {
    setExpanded((prev) => new Set(prev).add(id));
    void loadChats(id);
    onSelect(id);
  };

  const toggleExpanded = (id: string) => {
    setExpanded((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else {
        next.add(id);
        void loadChats(id);
      }
      return next;
    });
  };

  const deleteChat = async (projectId: string, convId: string) => {
    await api.deleteConversation(convId);
    await loadChats(projectId);
    onChatDeleted(convId);
  };

  return (
    <div className="px-2 py-2">
      <div className="mb-1 flex items-center justify-between px-1">
        <span className="text-muted-foreground/70 text-xs font-medium">Projects</span>
        <button
          className="text-muted-foreground hover:text-foreground"
          title="New project"
          onClick={() => setCreating((v) => !v)}
        >
          <FolderPlus className="size-4" />
        </button>
      </div>

      {creating && (
        <div className="mb-1 flex gap-1">
          <input
            autoFocus
            value={name}
            onChange={(e) => setName(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && void create()}
            placeholder="Project name"
            className="border-border/60 focus:border-foreground/30 w-full rounded-md border bg-background px-2 py-1 text-xs outline-none"
          />
          <button
            className="text-foreground/80 hover:text-foreground rounded-md border px-2 text-xs"
            onClick={() => void create()}
          >
            Add
          </button>
        </div>
      )}

      <div className="flex flex-col gap-0.5">
        {projects.map((p) => {
          const isOpen = expanded.has(p.id);
          return (
            <div key={p.id}>
              <button
                className={`flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-sm ${
                  activeProjectId === p.id
                    ? "bg-accent text-accent-foreground"
                    : "text-muted-foreground hover:bg-accent/50"
                }`}
                onClick={() => clickProject(p.id)}
                title={p.name}
              >
                <Folder className="size-4 shrink-0" />
                <span className="min-w-0 flex-1 truncate">{p.name}</span>
                <span
                  role="button"
                  aria-label={isOpen ? "Collapse chats" : "Expand chats"}
                  className="hover:text-foreground -m-1 shrink-0 rounded p-1"
                  onClick={(e) => {
                    e.stopPropagation();
                    toggleExpanded(p.id);
                  }}
                >
                  <ChevronRight
                    className={`size-3.5 transition-transform duration-200 ${
                      isOpen ? "rotate-90" : ""
                    }`}
                  />
                </span>
              </button>

              {/* Slide-down chat list (grid-rows trick animates height) */}
              <div
                className={`grid transition-[grid-template-rows] duration-200 ease-out ${
                  isOpen ? "grid-rows-[1fr]" : "grid-rows-[0fr]"
                }`}
              >
                <div className="overflow-hidden">
                  <div className="ml-3 flex flex-col gap-0.5 border-l pl-2 pt-0.5">
                    {(chats[p.id] ?? []).map((c) => (
                      <div
                        key={c.id}
                        className={`group flex items-center gap-1 rounded-md ${
                          activeThreadId === c.id
                            ? "bg-accent text-accent-foreground"
                            : "text-muted-foreground hover:bg-accent/50"
                        }`}
                      >
                        <button
                          className="min-w-0 flex-1 truncate px-2 py-1.5 text-left text-sm"
                          onClick={() => onOpenChat(p.id, c.id)}
                          title={c.title}
                        >
                          {c.title || "New Chat"}
                        </button>
                        <button
                          className="text-muted-foreground hover:text-destructive me-1 shrink-0 opacity-0 transition-opacity group-hover:opacity-100"
                          title="Delete chat"
                          onClick={() => void deleteChat(p.id, c.id)}
                        >
                          <Trash2 className="size-3.5" />
                        </button>
                      </div>
                    ))}
                    {isOpen && (chats[p.id]?.length ?? 0) === 0 && (
                      <div className="text-muted-foreground/60 px-2 py-1.5 text-xs">
                        No chats yet
                      </div>
                    )}
                  </div>
                </div>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
};
