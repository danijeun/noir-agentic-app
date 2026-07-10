// Google OAuth 2.0 Authorization Code + PKCE, performed entirely in the
// browser (public client — no client secret). We obtain a Google ID token and
// hand it to the FastAPI bridge, which verifies it and sets our own session
// cookie. The only hosts contacted here are Google's own auth endpoints; no
// prompt or conversation content is ever sent to Google.

const AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth";
const SCOPE = "openid email profile";
const VERIFIER_KEY = "noir_pkce_verifier";
const STATE_KEY = "noir_oauth_state";

export interface Me {
  sub: string;
  email: string;
  verified?: boolean;
}

// --- Host-local email/password (egress option A: no email is ever sent) ------
// All of these hit only our own bridge. The verify/reset "tokens" are returned
// in the response body for the UI to display, never mailed out.

async function postJson(path: string, body: unknown): Promise<Response> {
  return fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    credentials: "include",
    body: JSON.stringify(body),
  });
}

// Throw the server's error detail (safe, password-free) so forms can show it.
async function ensureOk(res: Response): Promise<Response> {
  if (res.ok) return res;
  let detail = `request failed (${res.status})`;
  try {
    const j = await res.json();
    if (typeof j?.detail === "string") detail = j.detail;
  } catch {
    /* non-JSON error body */
  }
  throw new Error(detail);
}

export async function signup(
  email: string,
  password: string,
): Promise<{ verifyToken: string }> {
  const res = await ensureOk(await postJson("/api/auth/signup", { email, password }));
  return { verifyToken: (await res.json()).verify_token as string };
}

export async function loginPassword(email: string, password: string): Promise<void> {
  await ensureOk(await postJson("/api/auth/login", { email, password }));
}

export async function verifyEmail(token: string): Promise<boolean> {
  const res = await ensureOk(await postJson("/api/auth/verify", { token }));
  return Boolean((await res.json()).ok);
}

export async function forgotPassword(email: string): Promise<string | null> {
  const res = await ensureOk(await postJson("/api/auth/forgot", { email }));
  return ((await res.json()).reset_token as string | null) ?? null;
}

export async function resetPassword(token: string, password: string): Promise<void> {
  await ensureOk(await postJson("/api/auth/reset", { token, password }));
}

export async function changePassword(
  oldPassword: string,
  newPassword: string,
): Promise<void> {
  await ensureOk(
    await postJson("/api/auth/change-password", {
      old_password: oldPassword,
      new_password: newPassword,
    }),
  );
}

export async function deleteAccount(): Promise<void> {
  await ensureOk(
    await fetch("/api/auth/account", { method: "DELETE", credentials: "include" }),
  );
}

function randomString(bytes = 32): string {
  const arr = new Uint8Array(bytes);
  crypto.getRandomValues(arr);
  return base64url(arr.buffer);
}

function base64url(buf: ArrayBuffer): string {
  const bytes = new Uint8Array(buf);
  let str = "";
  for (const b of bytes) str += String.fromCharCode(b);
  return btoa(str).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

async function sha256(text: string): Promise<ArrayBuffer> {
  return crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
}

function redirectUri(): string {
  // No trailing slash: Google matches the registered Authorized redirect URI
  // byte-for-byte, and the console entry is the bare origin
  // (https://agent-chat.oppyai.com). Appending "/" causes redirect_uri_mismatch.
  return window.location.origin;
}

// Kick off the redirect to Google's consent screen.
export async function login(clientId: string): Promise<void> {
  const verifier = randomString();
  const state = randomString(16);
  sessionStorage.setItem(VERIFIER_KEY, verifier);
  sessionStorage.setItem(STATE_KEY, state);
  const challenge = base64url(await sha256(verifier));
  const params = new URLSearchParams({
    client_id: clientId,
    redirect_uri: redirectUri(),
    response_type: "code",
    scope: SCOPE,
    code_challenge: challenge,
    code_challenge_method: "S256",
    state,
    prompt: "select_account",
  });
  window.location.assign(`${AUTH_ENDPOINT}?${params.toString()}`);
}

// If we returned from Google with ?code=..., hand the code to the backend.
// Google "Web application" clients are confidential, so the authorization-code
// exchange happens server-side (with the client secret); the browser only
// forwards the code + PKCE verifier. Returns true if a sign-in was processed
// (caller should then re-check /api/auth/me). Strips the query from the URL.
export async function handleRedirect(_clientId: string): Promise<boolean> {
  const url = new URL(window.location.href);
  const code = url.searchParams.get("code");
  const state = url.searchParams.get("state");
  if (!code) return false;

  const verifier = sessionStorage.getItem(VERIFIER_KEY);
  const expectedState = sessionStorage.getItem(STATE_KEY);
  sessionStorage.removeItem(VERIFIER_KEY);
  sessionStorage.removeItem(STATE_KEY);
  // Clean the address bar regardless of outcome.
  window.history.replaceState({}, "", redirectUri());

  if (!verifier || !state || state !== expectedState) return false;

  const res = await fetch("/api/auth/callback", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    credentials: "include",
    body: JSON.stringify({
      code,
      code_verifier: verifier,
      redirect_uri: redirectUri(),
    }),
  });
  return res.ok;
}

export async function me(): Promise<Me | null> {
  const res = await fetch("/api/auth/me", { credentials: "include" });
  return res.ok ? ((await res.json()) as Me) : null;
}

export async function logout(): Promise<void> {
  await fetch("/api/auth/logout", { method: "POST", credentials: "include" });
}
