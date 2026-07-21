// Regression tests for the upload/error contract (src/api.ts).
//
// The bug these pin down: `authedFetch` returned non-2xx responses unchecked, so
// callers `.json()`-ed FastAPI's `{"detail": ...}` error body as if it were the
// route payload. `r.files` came back `undefined`, landed in React state, and blew
// up later as "Cannot read properties of undefined (reading 'length')" — far from
// the real cause (a 413 from the 20 MB upload cap).
//
// Run with:  cd web && npm test
import { test, beforeEach, afterEach } from "node:test";
import assert from "node:assert/strict";

import {
  ApiError,
  MAX_UPLOAD_BYTES,
  MAX_UPLOAD_FILES,
  checkUploadLimits,
  describeError,
  listFiles,
  uploadFiles,
} from "../src/api.ts";

const realFetch = globalThis.fetch;
afterEach(() => {
  globalThis.fetch = realFetch;
});

/** Stub fetch with a fixed status + body. */
function stubFetch(status, body, { json = true } = {}) {
  globalThis.fetch = async () =>
    new Response(json ? JSON.stringify(body) : body, {
      status,
      headers: { "content-type": json ? "application/json" : "text/html" },
    });
}

const smallFile = (name = "a.txt", size = 10) =>
  new File([new Uint8Array(size)], name, { type: "text/plain" });

// --- client-side precheck ---------------------------------------------------

test("a batch within the caps is accepted", () => {
  assert.equal(checkUploadLimits([smallFile(), smallFile("b.txt")]), null);
});

test("more than MAX_UPLOAD_FILES is rejected before any request", () => {
  const files = Array.from({ length: MAX_UPLOAD_FILES + 1 }, (_, i) =>
    smallFile(`f${i}.txt`),
  );
  const msg = checkUploadLimits(files);
  assert.match(msg, /Too many files/);
  assert.match(msg, new RegExp(String(MAX_UPLOAD_FILES)));
});

test("a file over MAX_UPLOAD_BYTES is rejected and named", () => {
  const msg = checkUploadLimits([smallFile("huge.pdf", MAX_UPLOAD_BYTES + 1)]);
  assert.match(msg, /huge\.pdf/);
  assert.match(msg, /20 MB/);
});

test("uploadFiles throws ApiError(413) without hitting the network", async () => {
  globalThis.fetch = async () => {
    throw new Error("network must not be touched when the precheck fails");
  };
  await assert.rejects(
    () => uploadFiles("/api/conversations/c1", [smallFile("huge.pdf", MAX_UPLOAD_BYTES + 1)]),
    (e) => e instanceof ApiError && e.status === 413,
  );
});

// --- the actual regression: non-2xx must reject, not return a bad payload ----

test("a 413 from the server rejects instead of yielding undefined fields", async () => {
  stubFetch(413, { detail: "big.txt exceeds 20 MB" });
  await assert.rejects(
    () => uploadFiles("/api/conversations/c1", [smallFile()]),
    (e) => {
      assert.ok(e instanceof ApiError);
      assert.equal(e.status, 413);
      assert.equal(e.detail, "big.txt exceeds 20 MB");
      return true;
    },
  );
});

test("listFiles rejects on 401 rather than returning {detail}", async () => {
  stubFetch(401, { detail: "not authenticated" });
  await assert.rejects(
    () => listFiles("/api/conversations/c1"),
    (e) => e instanceof ApiError && e.status === 401,
  );
});

test("a successful upload still returns the payload", async () => {
  stubFetch(200, { files: [{ id: "1", name: "a.txt" }], chunks: 1, added: [], unreadable: 0 });
  const r = await uploadFiles("/api/conversations/c1", [smallFile()]);
  assert.equal(r.files.length, 1);
  assert.equal(r.chunks, 1);
});

test("a non-JSON gateway error still produces an ApiError", async () => {
  stubFetch(502, "<html>Bad Gateway</html>", { json: false });
  await assert.rejects(
    () => listFiles("/api/conversations/c1"),
    (e) => e instanceof ApiError && e.status === 502 && e.detail === "",
  );
});

// --- user-facing messages ---------------------------------------------------

test("describeError prefers the server's detail", () => {
  assert.equal(
    describeError(new ApiError(413, "big.txt exceeds 20 MB"), "Upload failed."),
    "big.txt exceeds 20 MB",
  );
});

test("describeError maps bare statuses to actionable text", () => {
  assert.match(describeError(new ApiError(401, ""), "x"), /session expired/i);
  assert.match(describeError(new ApiError(429, ""), "x"), /Too many requests/i);
  assert.match(describeError(new ApiError(503, ""), "x"), /temporarily unavailable/i);
});

test("describeError explains a network failure", () => {
  assert.match(describeError(new TypeError("Failed to fetch"), "x"), /Could not reach/i);
});

test("describeError falls back for unknown values", () => {
  assert.equal(describeError({ weird: true }, "Upload failed."), "Upload failed.");
});
