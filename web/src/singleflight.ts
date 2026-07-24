// Coalesce concurrent async calls onto a single in-flight execution.
//
// The bug this exists to prevent: assistant-ui uploads every composer
// attachment together via one `Promise.all(adapter.send(...))`, so on a fresh
// chat each attachment's send() calls ensureConversation() at the same instant.
// A plain check-then-act ("if no conv, create one") lets every one of those
// concurrent calls pass the null check and create its OWN conversation, so the
// files scatter across separate chats and the turn only ever sees one of them.
//
// singleFlight returns a runner: the first call while nothing is in flight runs
// `fn` and caches its promise; every concurrent call awaits that SAME promise.
// Once it settles the slot clears, so a later (non-overlapping) call runs fresh.
export function singleFlight<T>(): (fn: () => Promise<T>) => Promise<T> {
  let inflight: Promise<T> | null = null;
  return (fn) => {
    if (!inflight) {
      inflight = fn().finally(() => {
        inflight = null;
      });
    }
    return inflight;
  };
}
