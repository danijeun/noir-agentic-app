import { useCallback, useEffect, useState, type FC } from "react";
import { Folder, MessageSquarePlus, MessageSquare, Trash2 } from "lucide-react";
import * as api from "@/api";
import type { ConversationMeta, Project } from "@/types";
import { FileManager } from "./FileManager";

// First-class project page, shown in the main pane when a project is selected
// and no chat is open (ChatGPT-style). Replaces the old gear/settings dialog:
// the project's shared files and its chats live here as visible content rather
// than behind a settings icon. Everything host-local and encrypted at rest;
// nothing here adds egress.
export const ProjectOverview: FC<{
  projectId: string;
  refreshKey?: number;
  onOpenChat: (id: string) => void;
  onNewChat: () => void;
  onDeleted: () => void;
}> = ({ projectId, refreshKey, onOpenChat, onNewChat, onDeleted }) => {
  const [project, setProject] = useState<Project | null>(null);
  const [chats, setChats] = useState<ConversationMeta[]>([]);

  const load = useCallback(async () => {
    const [p, convs] = await Promise.all([
      api.getProject(projectId),
      api.listConversations(projectId),
    ]);
    setProject(p);
    setChats(convs);
  }, [projectId]);

  useEffect(() => {
    void load();
  }, [load, refreshKey]);

  const remove = async () => {
    await api.deleteProject(projectId);
    onDeleted();
  };

  return (
    <div className="mx-auto w-full max-w-3xl flex-1 overflow-y-auto px-6 py-8">
      <div className="mb-6 flex items-center gap-3">
        <div className="bg-accent grid size-10 place-items-center rounded-xl">
          <Folder className="size-5" />
        </div>
        <div className="min-w-0">
          <h1 className="truncate text-xl font-semibold">
            {project?.name ?? "Project"}
          </h1>
          <p className="text-muted-foreground text-xs">
            Files here apply to every chat in this project. Host-local,
            encrypted at rest.
          </p>
        </div>
        <button
          className="ml-auto flex shrink-0 items-center gap-1.5 rounded-full bg-emerald-600 px-3.5 py-2 text-xs font-medium text-white shadow-sm transition-colors hover:bg-emerald-500"
          onClick={onNewChat}
        >
          <MessageSquarePlus className="size-4" /> New chat
        </button>
      </div>

      {/* Project files */}
      <section className="mb-6">
        <h2 className="mb-1.5 text-sm font-medium">Project files</h2>
        <FileManager
          base={`/api/projects/${projectId}`}
          refreshKey={refreshKey}
          emptyHint="No project files yet. Add files shared across this project's chats."
        />
      </section>

      {/* Chats in this project */}
      <section className="mb-6">
        <h2 className="mb-1.5 text-sm font-medium">
          Chats in this project
          <span className="text-muted-foreground/70 ml-1.5 font-normal">
            ({chats.length})
          </span>
        </h2>
        {chats.length === 0 ? (
          <div className="text-muted-foreground rounded-lg border border-dashed px-4 py-6 text-center text-sm">
            No chats yet. Start one with “New chat”.
          </div>
        ) : (
          <div className="flex flex-col gap-1">
            {chats.map((c) => (
              <button
                key={c.id}
                onClick={() => onOpenChat(c.id)}
                className="hover:bg-accent/50 flex items-center gap-2 rounded-lg px-3 py-2 text-left text-sm"
              >
                <MessageSquare className="text-muted-foreground size-4 shrink-0" />
                <span className="truncate">{c.title || "Untitled chat"}</span>
              </button>
            ))}
          </div>
        )}
      </section>

      <div className="flex justify-end border-t pt-4">
        <button
          className="text-destructive hover:text-destructive flex items-center gap-1 text-xs"
          onClick={() => void remove()}
        >
          <Trash2 className="size-3.5" /> Delete project
        </button>
      </div>
    </div>
  );
};
