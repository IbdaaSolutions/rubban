import type { AccessMode, ListenCandidate, ListenHost, ServerPeer, ServerView } from "../api";

// Server settings (015 US3, US4): the page's rules, kept apart from its markup. Addresses and
// ports are data: they are never translated, only shown as left-to-right islands.

export const LOCAL_HOST = "127.0.0.1";
export const PORT_MIN = 1;
export const PORT_MAX = 65535;

export type ListenChoice = "local" | "private" | "chosen";
export const LISTEN_CHOICES: readonly ListenChoice[] = ["local", "private", "chosen"];

export const ACCESS_MODES: readonly AccessMode[] = ["any", "proxy_only"];

/** The saved address lists the page shows, each with its own title and empty state. */
export type AddressGroupKind = "trusted" | "blocked";
export const ADDRESS_GROUPS: readonly AddressGroupKind[] = ["trusted", "blocked"];

/** The refusals the page says in its own words (server.errors.<code>); any other reads as setup's. */
export const SERVER_ERROR_CODES = [
  "bad_password",
  "public_url_invalid",
  "listen_host_not_private",
  "listen_host_must_be_ip",
  "bad_port",
  "unknown_peer",
  "cannot_restart",
  "cannot_block_self",
  "config_invalid",
  "would_lock_out",
] as const;
export type ServerErrorCode = (typeof SERVER_ERROR_CODES)[number];
export const isServerErrorCode = (code: string): code is ServerErrorCode => (SERVER_ERROR_CODES as readonly string[]).includes(code);

/** True once the server answering is not the one that was asked to restart: a restart is known
 *  only from the server's own start time changing, never from a timer (Constitution V). */
export function restartedSince(before: number | null, view: ServerView | null): boolean {
  return before !== null && view !== null && view.started_at !== before;
}

const LOOPBACK = new Set([LOCAL_HOST, "::1", "localhost"]);

/** The choice a saved `listen.host` stands for. One address that is not loopback (written by
 *  hand or by `rub server listen`) is a chosen address, never "this computer only". */
export function listenChoice(host: ListenHost): ListenChoice {
  if (Array.isArray(host)) return "chosen";
  if (host === "private") return "private";
  return LOOPBACK.has(host) ? "local" : "chosen";
}

/** The addresses a saved `listen.host` names, for the checklist. */
export function savedAddresses(host: ListenHost): string[] {
  if (Array.isArray(host)) return [...host];
  return listenChoice(host) === "chosen" ? [host] : [];
}

/** The `host` to send for a choice: the chosen addresses in the candidates' order, then the rest. */
export function hostFor(choice: ListenChoice, chosen: readonly string[], candidates: readonly ListenCandidate[]): ListenHost {
  if (choice === "local") return LOCAL_HOST;
  if (choice === "private") return "private";
  const order = candidates.map((c) => c.address);
  return [...chosen].sort((a, b) => rank(order, a) - rank(order, b));
}

const rank = (order: string[], a: string) => {
  const i = order.indexOf(a);
  return i < 0 ? order.length : i;
};

/** The addresses offered as a checklist: the candidates, then saved ones this computer no longer has. */
export function listenOptions(candidates: readonly ListenCandidate[], saved: ListenHost): { address: string; iface: string | null }[] {
  const out: { address: string; iface: string | null }[] = candidates.map((c) => ({ address: c.address, iface: c.interface || null }));
  for (const a of savedAddresses(saved)) if (!out.some((o) => o.address === a)) out.push({ address: a, iface: null });
  return out;
}

/** "address:port", with an IPv6 address in brackets, as a browser address writes it. */
export function hostPort(address: string, port: number): string {
  return address.includes(":") ? `[${address}]:${port}` : `${address}:${port}`;
}

const DIGIT_ZERO = [0x0660, 0x06f0, 0x0966, 0xff10]; // digit sets a phone keyboard may type

/** The port typed, or null when it is not a whole number from 1 to 65535. Any decimal digits count. */
export function parsePort(typed: string): number | null {
  let ascii = "";
  for (const ch of typed.trim()) {
    const code = ch.codePointAt(0) ?? 0;
    const zero = DIGIT_ZERO.find((z) => code >= z && code <= z + 9);
    ascii += zero === undefined ? ch : String(code - zero);
  }
  if (!/^[0-9]{1,5}$/.test(ascii)) return null;
  const n = Number(ascii);
  return n >= PORT_MIN && n <= PORT_MAX ? n : null;
}

/** What the page says about a peer, besides its counts: each flag is said in words. */
export type PeerFlag = "you" | "local" | "trusted" | "blocked" | "untrusted_forwarded";
export const PEER_FLAGS: readonly PeerFlag[] = ["you", "local", "trusted", "blocked", "untrusted_forwarded"];

export function peerFlags(peer: ServerPeer, you: ServerView["you"]): PeerFlag[] {
  const flags: PeerFlag[] = [];
  if (you.peer && peer.peer === you.peer) flags.push("you");
  if (peer.local) flags.push("local");
  if (peer.trusted) flags.push("trusted");
  if (peer.blocked) flags.push("blocked");
  if (peer.forwarded && !peer.trusted) flags.push("untrusted_forwarded");
  return flags;
}

/** Why blocking this peer needs a second press, or null: a trusted proxy (everyone behind it is
 *  blocked too). The connection this page uses is never offered Block at all: the server always
 *  refuses it (`cannot_block_self`), so there is nothing to confirm. */
export function blockWarning(peer: string, view: ServerView): "proxy" | null {
  if (view.trusted_proxies.includes(peer) || view.peers.some((p) => p.peer === peer && p.trusted)) return "proxy";
  return null;
}

/** Most recently seen first. */
export function peersByRecent(peers: readonly ServerPeer[]): ServerPeer[] {
  return [...peers].sort((a, b) => b.last_seen - a.last_seen);
}

export const PEER_OUTCOMES = ["served", "blocked", "direct_refused", "not_https", "wrong_host"] as const;
