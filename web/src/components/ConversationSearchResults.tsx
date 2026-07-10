import { useEffect, useState, type FC, type ReactNode } from "react";
import { searchConversations, type ConversationSearchHit } from "../api";

// Highlight every case-insensitive occurrence of `term` inside `text` by
// wrapping the matches in a <mark>. Purely presentational; the matching itself
// already happened server-side.
function highlight(text: string, term: string): ReactNode[] {
  const t = term.trim();
  if (!t) return [text];
  const parts: ReactNode[] = [];
  const lower = text.toLowerCase();
  const needle = t.toLowerCase();
  let i = 0;
  let key = 0;
  while (i < text.length) {
    const at = lower.indexOf(needle, i);
    if (at === -1) {
      parts.push(text.slice(i));
      break;
    }
    if (at > i) parts.push(text.slice(i, at));
    parts.push(
      <mark
        key={key++}
        className="bg-amber-400/30 text-foreground rounded-[2px] px-0.5"
      >
        {text.slice(at, at + t.length)}
      </mark>,
    );
    i = at + t.length;
  }
  return parts;
}

// ChatGPT-style content-search results: a flat list of conversations matched by
// title OR message body, each with a snippet around the first content hit.
// Decrypt-and-scan happens server-side (host-local); we only render the result.
export const ConversationSearchResults: FC<{
  query: string;
  activeThreadId?: string;
  onSelect: (id: string) => void;
}> = ({ query, activeThreadId, onSelect }) => {
  const [hits, setHits] = useState<ConversationSearchHit[] | null>(null);

  useEffect(() => {
    const q = query.trim();
    if (q.length < 2) {
      setHits(null);
      return;
    }
    let cancelled = false;
    setHits(null); // loading
    const handle = setTimeout(() => {
      void searchConversations(q).then((res) => {
        if (!cancelled) setHits(res);
      });
    }, 250); // debounce keystrokes; each query decrypts every conversation
    return () => {
      cancelled = true;
      clearTimeout(handle);
    };
  }, [query]);

  if (hits === null) {
    return (
      <div className="text-muted-foreground/70 px-2.5 py-3 text-xs">
        Searching…
      </div>
    );
  }

  if (hits.length === 0) {
    return (
      <div className="text-muted-foreground/70 px-2.5 py-3 text-xs">
        No conversations match “{query.trim()}”.
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-0.5">
      {hits.map((h) => (
        <button
          key={h.id}
          onClick={() => onSelect(h.id)}
          className={`hover:bg-muted focus-visible:bg-muted flex w-full flex-col gap-0.5 rounded-md px-2.5 py-1.5 text-left transition-colors focus-visible:outline-none ${
            h.id === activeThreadId ? "bg-muted" : ""
          }`}
        >
          <span className="truncate text-sm">
            {highlight(h.title, query)}
          </span>
          {h.snippet && (
            <span className="text-muted-foreground line-clamp-2 text-xs leading-snug">
              {highlight(h.snippet, query)}
            </span>
          )}
        </button>
      ))}
    </div>
  );
};
