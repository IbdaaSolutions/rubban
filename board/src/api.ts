// Thin client for the Rubban service (contracts/service-api.md). Same origin, cookie session,
// CSRF header on every state change. Errors carry stable codes that the UI translates.

export type Lane = "working" | "waiting_on_me" | "ready_to_review" | "idle" | "offline" | "unknown";

export const LANES: readonly Lane[] = [
  "waiting_on_me",
  "ready_to_review",
  "working",
  "idle",
  "unknown",
  "offline",
];

export interface CardData {
  id: string;
  name: string;
  kind: "member_session" | "lead_session";
  lane: Lane;
  reason: string | null;
  error: boolean;
  origin: string | null;
  source: string | null;
  observed_at: string | null;
  age_seconds: number | null;
  remote_control: { url: string; kind: "session" | "generic" };
  terminal_available: boolean;
  terminal_state: "ready" | "off" | "missing";
  composer_available: boolean;
  composer_block_reason: string | null;
  message_policy: "accept" | "hold" | "refuse" | "unknown";
  tool: string | null; // what a waiting session asks permission for, when known
  permission: { request: string; tool: string | null; command: string | null; digest: string | null } | null;
  can_answer: boolean; // the owner allows answering permission requests from the board
}

export interface RoomMessage {
  id: string;
  author: "user" | "lead" | "agent";
  user: string | null;
  user_removed: boolean;
  mine: boolean;
  mentions: string[];
  text: string;
  truncated: boolean;
  missed: boolean;
  origin: string | null; // for a reply: where its turn came from, e.g. "message:<sender>"
  created_at: string;
}

export interface Me {
  username: string;
  display_name: string;
  locale: string | null;
  theme: "system" | "light" | "dark";
  is_owner: boolean;
  csrf: string;
}

export interface LocaleInfo {
  code: string;
  dir: "ltr" | "rtl";
  native_name: string;
}

export interface WorkspaceInfo {
  workspace: string | null;
  members?: { name: string; role: string; path: string }[];
  lead?: { enabled: boolean; running: boolean };
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly params: Record<string, unknown>;

  constructor(status: number, code: string, params: Record<string, unknown> = {}) {
    super(code);
    this.status = status;
    this.code = code;
    this.params = params;
  }
}

let csrf: string | null = null;

export function setCsrf(token: string | null): void {
  csrf = token;
}

async function call<T>(method: string, path: string, body?: unknown, retried = false): Promise<T> {
  const headers: Record<string, string> = {};
  if (body !== undefined) headers["content-type"] = "application/json";
  if (method !== "GET" && csrf) headers["x-rubban-csrf"] = csrf;
  let response: Response;
  try {
    response = await fetch(path, {
      method,
      headers,
      credentials: "same-origin",
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, "network");
  }
  const data = (await response.json().catch(() => ({}))) as {
    error?: { code: string; params?: Record<string, unknown> };
  };
  if (!response.ok) {
    const code = data.error?.code ?? "unknown_error";
    // A page left open across a sign-in refresh holds an old CSRF token: fetch the current one
    // once and retry. Nothing was done by the refused request, so retrying is safe.
    if (code === "csrf" && !retried) {
      const me = await fetch("/api/v1/me", { credentials: "same-origin" }).catch(() => null);
      if (me?.ok) {
        csrf = ((await me.json()) as { csrf: string }).csrf;
        return call<T>(method, path, body, true);
      }
    }
    throw new ApiError(response.status, code, data.error?.params ?? {});
  }
  return data as T;
}

export const api = {
  login: (username: string, password: string) =>
    call<{ csrf: string }>("POST", "/api/v1/auth/login", { username, password }),
  logout: () => call<{ ok: boolean }>("POST", "/api/v1/auth/logout"),
  me: () => call<Me>("GET", "/api/v1/me"),
  updateMe: (patch: { locale?: string; theme?: string }) => call<{ ok: boolean }>("PATCH", "/api/v1/me", patch),
  locales: () => call<{ locales: LocaleInfo[]; source: string }>("GET", "/api/v1/locales"),
  workspace: () => call<WorkspaceInfo>("GET", "/api/v1/workspace"),
  cards: () => call<{ cards: CardData[] }>("GET", "/api/v1/cards"),
  opened: (id: string) => call<{ ok: boolean }>("POST", `/api/v1/cards/${encodeURIComponent(id)}/opened`),
  answerPermission: (id: string, request: string, digest: string, decision: "allow" | "deny") =>
    call<{ outcome: string }>("POST", `/api/v1/cards/${encodeURIComponent(id)}/permission`, { request, digest, decision }),
  compose: (id: string, text: string) =>
    call<{ outcome: string }>("POST", `/api/v1/cards/${encodeURIComponent(id)}/compose`, { text }),
  roomSend: (mentions: string[], text: string) =>
    call<{ outcome: string }>("POST", "/api/v1/room", { mentions, text }),
  roomClear: () => call<{ ok: boolean }>("DELETE", "/api/v1/room"),
  threadClear: (thread: string) =>
    call<{ ok: boolean }>("DELETE", `/api/v1/threads/${encodeURIComponent(thread)}`),
  users: () =>
    call<{ users: { id: string; username: string; display_name: string; is_owner: boolean }[] }>(
      "GET",
      "/api/v1/users",
    ),
  addUser: (username: string, password: string) => call<{ id: string }>("POST", "/api/v1/users", { username, password }),
  removeUser: (id: string) => call<{ ok: boolean }>("DELETE", `/api/v1/users/${encodeURIComponent(id)}`),
  revokeUser: (id: string) => call<{ ok: boolean }>("POST", `/api/v1/users/${encodeURIComponent(id)}/revoke`),
};

export type LiveMessage =
  | { type: "hello"; server_time: string }
  | ({ type: "workspace" } & WorkspaceInfo)
  | { type: "cards"; cards: CardData[] }
  | { type: "threads"; threads: Record<string, RoomMessage[]> }
  | { type: "pong" };

/** Live feed with reconnect. Never queues actions: while disconnected the UI says so (XII). */
export function connectLive(onMessage: (m: LiveMessage) => void, onState: (online: boolean) => void): () => void {
  let socket: WebSocket | null = null;
  let stopped = false;
  let retry = 1000;
  let timer: number | undefined;

  const retryLater = () => {
    if (stopped) return;
    timer = window.setTimeout(open, retry);
    retry = Math.min(retry * 2, 15000);
  };
  const open = () => {
    if (stopped) return;
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    socket = new WebSocket(`${proto}//${location.host}/api/v1/live`);
    socket.onopen = () => {
      retry = 1000;
      onState(true);
    };
    socket.onmessage = (e) => onMessage(JSON.parse(String(e.data)) as LiveMessage);
    socket.onclose = (e) => {
      onState(false);
      if (stopped) return;
      if (e.code === 4401) {
        window.dispatchEvent(new Event("rubban:signed-out"));
        return;
      }
      // A refused upgrade reaches the browser as 1006, not 4401: ask the API whether the
      // sign-in is still valid before retrying, so an expired board says so instead of
      // showing "offline" forever.
      api.me().then(retryLater, (err: unknown) => {
        if (stopped) return;
        if (err instanceof ApiError && err.status === 401) {
          window.dispatchEvent(new Event("rubban:signed-out"));
          return;
        }
        retryLater();
      });
    };
  };
  open();
  return () => {
    stopped = true;
    if (timer !== undefined) window.clearTimeout(timer);
    socket?.close();
  };
}
