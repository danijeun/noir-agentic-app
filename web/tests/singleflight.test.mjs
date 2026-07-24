// Regression tests for src/singleflight.ts — the coalescing that stops a fresh
// chat with several attached files from splitting into several conversations.
//
// Run with:  cd web && npm test
import { test } from "node:test";
import assert from "node:assert/strict";

import { singleFlight } from "../src/singleflight.ts";

test("concurrent calls run the work exactly once and share the result", async () => {
  const flight = singleFlight();
  let calls = 0;
  let resolve;
  const gate = new Promise((r) => {
    resolve = r;
  });
  const work = async () => {
    calls += 1;
    await gate; // hold every caller in flight together
    return "conv-1";
  };

  // Five attachments call ensureConversation() at the same instant.
  const results = Promise.all([
    flight(work),
    flight(work),
    flight(work),
    flight(work),
    flight(work),
  ]);
  resolve();
  const ids = await results;

  assert.equal(calls, 1, "work must run only once for concurrent callers");
  assert.deepEqual(ids, ["conv-1", "conv-1", "conv-1", "conv-1", "conv-1"]);
});

test("a later, non-overlapping call runs fresh after the first settles", async () => {
  const flight = singleFlight();
  let calls = 0;
  const work = async () => {
    calls += 1;
    return `conv-${calls}`;
  };

  const first = await flight(work);
  const second = await flight(work); // in-flight slot cleared → runs again
  assert.equal(first, "conv-1");
  assert.equal(second, "conv-2");
  assert.equal(calls, 2);
});

test("a rejection clears the slot so the next call can retry", async () => {
  const flight = singleFlight();
  let calls = 0;
  const work = async () => {
    calls += 1;
    if (calls === 1) throw new Error("boom");
    return "conv-ok";
  };

  await assert.rejects(() => flight(work), /boom/);
  const id = await flight(work);
  assert.equal(id, "conv-ok");
  assert.equal(calls, 2);
});
