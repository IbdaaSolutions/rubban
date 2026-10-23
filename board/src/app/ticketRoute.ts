import { useEffect, useState } from "react";

import { api, ApiError, type ConversationItem, type TicketItem } from "../api";
import { forgetLastTicket, readLastTicket, writeLastTicket } from "./lastTicket";
import { go, type Route } from "./router";
import { openingTicket, rosterAgent, ROOM, threadOf } from "./tickets";

// 011: what a conversation address (/<project>/<REF> or /<project>/<REF>-<agent>[-N]) opens. A
// reference is resolved by the service (refs/{ref}): a bare number within the project, an old
// prefix, or a thread's own reference (the thread ID shown), which opens that agent's thread when
// it is the agent's newest thread here and that exact record otherwise (research R12). Each is
// then written as people see it (HA-3, HA-3-site), the pane depth kept. With no reference, the conversation this user
// had open last on this device, else the most recently active one, else the Lead, where a new
// one starts (FR-011a). Nothing here starts a session (FR-017).
export type Opened =
  | { status: "resolving" }
  /** `agent`: the thread the address named (a thread reference), else null: the first one. */
  | { status: "found"; ticket: string; ref: string; agent: string | null }
  | { status: "missing"; ref: string }
  | { status: "failed"; error: unknown };

type TicketRoute = Extract<Route, { name: "ticket" }>;

export function useTicketRoute(route: TicketRoute | null, user: string): Opened {
  const project = route?.project ?? null;
  const ref = route?.ref ?? null;
  const thread = route?.thread ?? null;
  const pane = route?.pane ?? null;
  const [opened, setOpened] = useState<{ key: string; value: Opened } | null>(null);
  const key = `${project ?? ""}\u0000${ref ?? ""}`;

  useEffect(() => {
    if (project === null) return;
    let gone = false;
    const say = (value: Opened) => {
      if (!gone) setOpened({ key, value });
    };
    const run = async () => {
      if (ref === null) {
        // The one remembered, while it still exists in this project; else the newest open one.
        const remembered = readLastTicket(user, project);
        let found: TicketItem | null = null;
        if (remembered) {
          try {
            const t = await api.tickets.get(remembered);
            if (t.project === project) found = t;
          } catch (err) {
            if (!(err instanceof ApiError && err.status === 404)) throw err;
          }
          if (!found) forgetLastTicket(user, project);
        }
        const recent = found ? [] : (await api.tickets.list(project, "open")).items;
        const id = openingTicket(found, project, recent);
        const to = found?.ref ?? recent.find((t) => t.id === id)?.ref ?? null;
        if (gone) return;
        if (to) go({ name: "ticket", project, ref: to, thread: null }, true);
        else {
          // None yet: the Lead, where New conversation starts one; a project without a lead has
          // its team (the deck) instead.
          const lead = await api.project(project).then((p) => p.lead?.enabled !== false, () => true);
          if (gone) return;
          go(lead ? { name: "thread", project, thread: ROOM, terminal: false } : { name: "list", project }, true);
        }
        return;
      }
      let res;
      try {
        res = await api.tickets.resolve(project, ref);
      } catch (err) {
        if (err instanceof ApiError && err.status === 404) return say({ status: "missing", ref });
        throw err;
      }
      if (gone) return;
      if (res.conversation !== null && res.agent !== null) {
        // A thread's reference: its agent's row while it is that agent's newest thread here, else
        // that exact record (a thread ref names one conversation, never "the agent's latest").
        const t = await api.tickets.get(res.ticket);
        if (gone) return;
        const row = rosterAgent(t, threadOf(res.agent));
        if (row?.conversation !== res.conversation || !row.thread_id) {
          go({ name: "conversation", id: res.conversation }, true);
          return;
        }
        if (row.thread_id !== ref) {
          go({ name: "ticket", project, ref: row.thread_id, thread: null, pane }, true); // as shown: HA-3-site
          return;
        }
        writeLastTicket(user, project, res.ticket);
        say({ status: "found", ticket: res.ticket, ref: res.ref, agent: threadOf(res.agent) });
        return;
      }
      if (res.ref !== ref) {
        go({ name: "ticket", project, ref: res.ref, thread, pane }, true); // as people write it: HA-3
        return;
      }
      writeLastTicket(user, project, res.ticket);
      say({ status: "found", ticket: res.ticket, ref: res.ref, agent: null });
    };
    run().catch((error: unknown) => say({ status: "failed", error }));
    return () => {
      gone = true;
    };
    // thread is read only to keep it across a canonical rewrite: a change of thread alone is the
    // same conversation, never resolved again.
  }, [project, ref, user, key]); // eslint-disable-line react-hooks/exhaustive-deps

  if (route === null) return { status: "resolving" };
  return opened?.key === key ? opened.value : { status: "resolving" };
}

/** Where a thread opens inside its conversation (ticket): its own thread reference when the
 *  service sends one (it resolves to that agent's row, or its record when it is an older thread),
 *  else found among the project's open conversations, where it is its agent's newest thread. Null
 *  when it is in none of them (or they cannot be read). */
export async function ticketOfConversation(
  c: Pick<ConversationItem, "id" | "project" | "ref" | "member">,
): Promise<{ ref: string; thread: string | null } | null> {
  if (c.ref) return { ref: c.ref, thread: null };
  try {
    const { items } = await api.tickets.list(c.project, "open");
    const ref = items.find((t) => t.roster.some((a) => a.conversation === c.id))?.ref;
    return ref ? { ref, thread: threadOf(c.member ?? "") } : null;
  } catch {
    return null;
  }
}
