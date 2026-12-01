import { type CSSProperties, type KeyboardEvent as ReactKeyboardEvent, type ReactNode, type RefObject, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { api, ApiError, type CardData, type TicketItem } from "../api";
import { displayState, type Shown } from "../components/displayState";
import { Icon } from "../components/Icon";
import { Ltr, slot, withIslands } from "../components/Ltr";
import { Menu } from "../components/Menu";
import { StatePress } from "../components/StatePress";
import { errorText } from "./ConversationList";
import { useOpenTickets } from "./LeftPane";
import { ROOM, shownFor, useLive } from "./live";
import { rosterShown } from "./Roster";
import {
  changeTree,
  closeLeaf,
  leaves,
  MAX_PANES,
  MIN_RATIO,
  type PaneNode,
  type PaneLeaf,
  type PaneRect,
  type PaneSplit,
  type PaneTarget,
  prune,
  rects,
  sameTarget,
  setRatio,
  setTarget,
  span,
  splitLeaf,
  usePaneTree,
} from "./splitPanes";
import { terminalNotice } from "./TerminalHost";
import { cardTerminal } from "./terminal/terminalRoutes";
import { TerminalSurface } from "./terminal/TerminalSurface";
import { closeTerminal, useTerminal } from "./terminal/terminalStore";
import { rosterAgent, rosterOrder, threadOf, ticketCard } from "./tickets";
import { toolOn, useProjectTools } from "./workbench";

// 016: the docked terminal area as panes (splitPanes.ts holds the tree). Every pane has a thin head
// (what it shows, its state, then split beside, split below, fill the area, close), so the way to
// a second terminal is always on screen. Where the owner has shells (the partner tool), a split
// opens a new plain shell at once, as a terminal app does; showing an agent's session is the
// head's third tool. Elsewhere a split asks which session to show. Panes are absolutely placed siblings, so a split, a close or
// a zoom never remounts a terminal; a zoomed area keeps the others mounted (their sessions keep
// streaming) behind it, unseen and inert. Never on a phone (Thread.tsx).

const MIN_W = 160; // px: the narrowest a pane may be dragged
const MIN_W_COARSE = 292; // px: the same by touch, where its head's five tools and state are larger
const MIN_H = 96; // px: its head and a few rows
const STEP = 0.05; // an arrow key's move of a border

/** Where Ctrl+] goes from the pane at ``index`` - 1: the next pane's first control, from which Tab
 *  enters that pane; after the last, the session head's switch (FR-015). A terminal keeps Tab for
 *  itself, so this is how a keyboard goes round the panes. */
export function paneStop(index: number): HTMLElement | null {
  const heads = document.querySelectorAll<HTMLElement>(".thread-terminal:not([hidden]) .terminal-pane:not([inert]) .terminal-pane-tools");
  return heads[index]?.querySelector<HTMLElement>("button") ?? document.getElementById("open-terminal");
}

/** The open session, as its own pane shows it. */
export interface SelfPane {
  thread: string;
  name: string;
  shown: Shown;
  ticket: { id: string; ref: string } | null;
  card: string | null;
}

interface Resolved {
  card: CardData | null;
  /** What the head and the chooser call it: a translated word, or a name shown as typed. */
  label: ReactNode;
  /** The same, as plain text, for labels built by the catalogue. */
  name: string;
  ref: string | null;
  shown: Shown | null;
  /** Why it has no terminal now; null: it has one (or, for a shell, it is opened on request). */
  why: string | null;
}

// Partner shells this page has asked for, by project and member: the card the service gave. Let go
// when its pane closes or its shell ends (or is refused), so it can be opened again; a failure too.
const shells = new Map<string, Promise<string>>();
const shellKey = (project: string, member: string) => `${project}\u0000${member}`;
function openShell(project: string, member: string): Promise<string> {
  const key = shellKey(project, member);
  let held = shells.get(key);
  if (!held) {
    const asked = api.openPartner(project, member).then((r) => r.card);
    asked.catch(() => shells.get(key) === asked && shells.delete(key));
    shells.set(key, asked);
    held = asked;
  }
  return held;
}

// Plain shells being opened, by user, project and pane: started by the press that split (never by
// a render, so a reload starts nothing by itself) and kept here, not in the pane, so a pane that
// is hidden or remounted meanwhile still gets its card. Let go when it settles or its pane closes;
// a shell that arrives for a pane closed meanwhile is ended at once.
const pending = new Map<string, Promise<string>>();
const pendingKey = (user: string, project: string, leaf: string) => `${user}\u0000${project}\u0000${leaf}`;
function startShell(user: string, project: string, leaf: string, member: string | null, replaces: string | null): void {
  const key = pendingKey(user, project, leaf);
  const asked = api.openShell(project, member).then((r) => r.card);
  pending.set(key, asked);
  asked.then(
    (card) => {
      let kept = false;
      if (pending.get(key) === asked) {
        pending.delete(key);
        // Remembered with the layout, so a reload attaches to this same shell.
        changeTree(user, project, (now) => {
          const at = leaves(now).find((l) => l.id === leaf);
          if (at?.target.t !== "term" || at.target.member !== member || at.target.card !== replaces) return now;
          kept = true;
          return setTarget(now, leaf, { t: "term", member, card });
        });
      }
      if (!kept) void api.closeShell(project, card).catch(() => undefined);
    },
    () => pending.get(key) === asked && pending.delete(key),
  );
}

/** The folder a split opens its shell in: the split pane's own (null: the lead's). */
function folderOf(target: PaneTarget, self: SelfPane): string | null {
  if (target.t === "self") return self.thread === ROOM ? null : self.thread;
  if (target.t === "thread") return target.thread === ROOM ? null : target.thread;
  return target.member;
}

const coarse = () => typeof window !== "undefined" && window.matchMedia?.("(pointer: coarse)").matches === true;

export function TerminalPanes({
  user,
  project,
  owner,
  hidden,
  self,
  notice,
  children,
}: {
  user: string;
  project: string;
  owner: boolean;
  /** The terminal area is not on screen (the conversation is): nothing is fetched for it. */
  hidden: boolean;
  self: SelfPane;
  notice: string | null;
  children: ReactNode;
}) {
  const { t } = useTranslation();
  const { cards, workspace, ticket: viewed, features } = useLive();
  const stored = usePaneTree(user, project);
  const tools = useProjectTools(project);
  const [chooser, setChooser] = useState(false);
  // The open conversations: only while a chooser is open or a pane shows a session, and on screen.
  const open = useOpenTickets(project, !hidden && (chooser || leaves(stored).some((l) => l.target.t === "thread")));
  const listed = open.items !== null;
  const [zoomed, setZoomed] = useState<string | null>(null);
  const [refocus, setRefocus] = useState(0);
  const area = useRef<HTMLDivElement>(null);
  const [box, setBox] = useState({ w: 0, h: 0 });
  useEffect(() => {
    const el = area.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const watch = new ResizeObserver(() => setBox({ w: el.clientWidth, h: el.clientHeight }));
    watch.observe(el);
    return () => watch.disconnect();
  }, []);
  // After a close: the open session's pane head has the keyboard, never a control that has gone.
  useEffect(() => {
    if (refocus > 0) document.querySelector<HTMLElement>(".thread-terminal:not([hidden]) .terminal-pane[data-self] .terminal-pane-tools button")?.focus();
  }, [refocus]);

  // The viewed conversation as the feed last sent it (fresher than the list), then the open ones.
  const tickets: TicketItem[] = [];
  if (viewed && viewed.state === "open") tickets.push(viewed);
  for (const item of open.items ?? []) if (item.id !== viewed?.id) tickets.push(item);
  const byId = new Map(tickets.map((k) => [k.id, k]));
  if (viewed) byId.set(viewed.id, viewed);
  // A launch a conversation runs is that conversation's, never a plain thread of the same name.
  const claimed = new Set(tickets.flatMap((k) => k.roster.map((a) => a.card).filter((c): c is string => c !== null)));
  // Until the list is in, which launch is a plain thread's is not known: none is guessed.
  const plainCard = (thread: string): CardData | null =>
    listed
      ? (cards?.find((c) => !claimed.has(c.id) && (thread === ROOM ? c.kind === "lead_session" : c.kind === "member_session" && c.name === thread)) ?? null)
      : null;
  const notListed = open.failed ? t("pane.not_loaded") : t("terminal.opening");
  const shownName = (thread: string): { label: ReactNode; name: string } =>
    thread === ROOM ? { label: t("room.lead"), name: t("room.lead") } : { label: <Ltr value={thread} />, name: thread };

  const resolve = (target: PaneTarget): Resolved => {
    if (target.t === "self")
      return {
        card: cards?.find((c) => c.id === self.card) ?? null,
        ...shownName(self.thread),
        name: self.name,
        ref: self.ticket?.ref ?? null,
        shown: self.shown,
        why: null,
      };
    if (target.t === "shell")
      return {
        card: null,
        label: withIslands(t("terminal.shell_name", { name: slot("name") }), { name: <Ltr value={target.member} /> }),
        name: t("terminal.shell_name", { name: target.member }),
        ref: null,
        shown: null,
        why: null,
      };
    if (target.t === "term")
      return {
        card: null,
        label:
          target.member === null
            ? t("terminal.shell_name_lead")
            : withIslands(t("terminal.shell_name", { name: slot("name") }), { name: <Ltr value={target.member} /> }),
        name: target.member === null ? t("terminal.shell_name_lead") : t("terminal.shell_name", { name: target.member }),
        ref: null,
        shown: null,
        why: null,
      };
    if (target.ticket !== null) {
      const ticket = byId.get(target.ticket) ?? null;
      const agent = rosterAgent(ticket, target.thread);
      const card = ticketCard(cards, agent);
      const unknown = ticket === null && !listed;
      return {
        card,
        ...shownName(target.thread),
        ref: ticket?.ref ?? null,
        shown: unknown ? null : rosterShown(agent, card),
        why: unknown ? notListed : cards === null ? t("terminal.opening") : terminalNotice(t, cards, card),
      };
    }
    if (!listed) return { card: null, ...shownName(target.thread), ref: null, shown: null, why: notListed };
    const card = plainCard(target.thread);
    return {
      card,
      ...shownName(target.thread),
      ref: null,
      shown: card ? displayState(card, null) : shownFor(cards, workspace, target.thread),
      why: terminalNotice(t, cards, card),
    };
  };

  const selfTarget: PaneTarget = { t: "thread", thread: self.thread, ticket: self.ticket?.id ?? null };
  // Shown: the open session once, and no session twice (a pane naming the open one waits, stored);
  // a shell only to the owner while the partner tool is on (else it waits, stored). A pane's own
  // shell also needs a service that offers them (its hello says "shells"; the Python one does not).
  const partnerOn = owner && toolOn(tools, "partner");
  const shellsServed = features?.includes("shells") === true;
  const shellsOn = partnerOn && shellsServed;
  const seen = new Set<string>(self.card ? [self.card] : []);
  const tree = prune(stored, (leaf) => {
    if (sameTarget(leaf.target, selfTarget)) return false;
    if (leaf.target.t === "shell") return partnerOn;
    if (leaf.target.t === "term") return shellsOn;
    const id = resolve(leaf.target).card?.id;
    if (id === undefined) return true;
    if (seen.has(id)) return false;
    seen.add(id);
    return true;
  });
  const shownLeaves = leaves(tree);
  const zoom = zoomed !== null && shownLeaves.length > 1 && shownLeaves.some((l) => l.id === zoomed) ? zoomed : null;
  const placed = rects(tree);
  const full = shownLeaves.length >= MAX_PANES;
  const nameOf = (node: PaneNode, last: boolean): string => {
    const all = leaves(node);
    const leaf = (last ? all.at(-1) : all[0]) ?? all[0];
    return leaf ? resolve(leaf.target).name : "";
  };

  // What the chooser offers a new pane: every session with a terminal not already shown (shells
  // come from the split buttons themselves).
  const offers: { target: PaneTarget; label: ReactNode; ref: string | null; title?: string }[] = [];
  const inPane = (target: PaneTarget, card: CardData | null) =>
    sameTarget(target, selfTarget) || (card !== null && seen.has(card.id)) || shownLeaves.some((l) => sameTarget(l.target, target));
  const members = (workspace?.members ?? []).map((m) => m.name);
  for (const thread of [ROOM, ...members]) {
    const card = plainCard(thread);
    const target: PaneTarget = { t: "thread", thread, ticket: null };
    if (card?.terminal_available && !inPane(target, card)) offers.push({ target, label: shownName(thread).label, ref: null });
  }
  for (const ticket of tickets) {
    if (ticket.state !== "open") continue;
    for (const agent of rosterOrder(ticket)) {
      const card = ticketCard(cards, agent);
      const thread = threadOf(agent.agent);
      const target: PaneTarget = { t: "thread", thread, ticket: ticket.id };
      if (card?.terminal_available && !inPane(target, card))
        offers.push({ target, label: shownName(thread).label, ref: ticket.ref, title: ticket.title || undefined });
    }
  }

  // Both change what is stored (ids are shared), so a pane waiting unseen stays. Only a full area
  // lets one go to make room, and a waiting pane of the same target gives way to the new one.
  const shownIds = new Set(shownLeaves.map((l) => l.id));
  const split = (leaf: PaneLeaf, dir: PaneSplit["dir"], target: PaneTarget) => {
    setZoomed(null); // the new pane is seen
    const made = { id: null as string | null };
    changeTree(user, project, (now) => {
      const waiting = leaves(now).filter((l) => !shownIds.has(l.id));
      const twin = waiting.find((l) => sameTarget(l.target, target));
      let base = twin ? closeLeaf(now, twin.id) : now;
      if (leaves(base).length >= MAX_PANES && waiting[0]) base = closeLeaf(base, waiting[0].id);
      const next = splitLeaf(base, leaf.id, dir, target);
      const had = new Set(leaves(base).map((l) => l.id));
      made.id = leaves(next).find((l) => !had.has(l.id))?.id ?? null;
      return next;
    });
    if (made.id !== null && target.t === "term") startShell(user, project, made.id, target.member, null);
  };
  const close = (leaf: PaneLeaf) => {
    if (zoomed === leaf.id) setZoomed(null);
    if (leaf.target.t === "shell") shells.delete(shellKey(project, leaf.target.member));
    if (leaf.target.t === "term") {
      // A plain shell lives only in its pane: closing the pane ends it, so nothing is left running.
      pending.delete(pendingKey(user, project, leaf.id));
      const card = leaf.target.card;
      if (card !== null) {
        void api.closeShell(project, card).catch(() => undefined);
        closeTerminal(cardTerminal(card).key);
      }
    }
    changeTree(user, project, (now) => closeLeaf(now, leaf.id));
    setRefocus((n) => n + 1);
  };

  const closeLabel = (target: PaneTarget, name: string): string =>
    target.t === "shell"
      ? t("terminal.shell_close", { name: target.member })
      : target.t === "term"
        ? target.member === null
          ? t("terminal.shell_close_lead")
          : t("terminal.shell_close", { name: target.member })
        : t("terminal.split_close", { name });

  // The chooser of sessions; without shells, it ends by telling the owner where plain ones are.
  const chooserBody = (leaf: PaneLeaf, dir: PaneSplit["dir"], done: () => void): ReactNode => (
    <>
      {full || !listed || offers.length === 0 ? (
        <p className="menu-note">
          {full ? t("terminal.split_full") : !listed ? (open.failed ? t("pane.not_loaded") : t("board.loading")) : t("terminal.split_none")}
        </p>
      ) : (
        offers.map((o) => (
          <button
            key={JSON.stringify(o.target)}
            type="button"
            className="menu-item"
            title={o.title}
            onClick={() => {
              done();
              split(leaf, dir, o.target);
            }}
          >
            <Icon name="terminal" size={18} />
            <span>{o.label}</span>
            {o.ref && (
              <span className="ticket-ref">
                <Ltr value={o.ref} />
              </span>
            )}
          </button>
        ))
      )}
      {owner && shellsServed && !partnerOn && <p className="menu-note">{t("terminal.shells_hint")}</p>}
    </>
  );

  // Esc restores a zoomed area, unless a terminal has the key: there it is the session's (Claude
  // Code's own interrupt).
  const onKey = (e: ReactKeyboardEvent) => {
    if (e.key !== "Escape" || zoom === null || e.defaultPrevented) return;
    if ((e.target as HTMLElement).closest(".terminal-place-host")) return;
    e.preventDefault();
    setZoomed(null);
  };

  return (
    <div className="term-panes" ref={area} onKeyDown={onKey} data-zoomed={zoom !== null || undefined}>
      {shownLeaves.map((leaf, index) => {
        const r = zoom === leaf.id ? { x: 0, y: 0, w: 1, h: 1 } : (placed.leaves.get(leaf.id) ?? { x: 0, y: 0, w: 1, h: 1 });
        const behind = zoom !== null && zoom !== leaf.id;
        const it = resolve(leaf.target);
        return (
          <div
            key={leaf.id}
            className="terminal-pane"
            style={place(r)}
            data-start-edge={r.x > 0.0001 || undefined}
            data-top-edge={r.y > 0.0001 || undefined}
            data-behind={behind || undefined}
            data-self={leaf.target.t === "self" || undefined}
            inert={behind}
          >
            <div className="terminal-pane-head">
              <strong className="terminal-pane-name" title={it.name}>
                {(leaf.target.t === "shell" || leaf.target.t === "term") && <Icon name="shell" size={14} />}
                {it.label}
              </strong>
              {it.ref && (
                <span className="ticket-ref terminal-pane-ref">
                  <Ltr value={it.ref} />
                </span>
              )}
              {it.shown && <StatePress shown={it.shown} />}
              <span className="terminal-pane-tools">
                {(["row", "column"] as const).map((dir) => {
                  const label = t(dir === "row" ? "terminal.split_beside" : "terminal.split_below", { name: it.name });
                  const icon = <Icon name={dir === "row" ? "panel" : "panel_below"} size={14} />;
                  return shellsOn ? (
                    <button
                      key={dir}
                      type="button"
                      className="button button-quiet icon-button terminal-pane-tool"
                      aria-label={label}
                      title={full ? t("terminal.split_full") : label}
                      aria-disabled={full || undefined}
                      onClick={() => !full && split(leaf, dir, { t: "term", member: folderOf(leaf.target, self), card: null })}
                    >
                      {icon}
                    </button>
                  ) : (
                    <span key={dir} className="terminal-pane-tool">
                      <Menu label={label} title={label} button={icon} float onOpenChange={setChooser}>
                        {(done) => chooserBody(leaf, dir, done)}
                      </Menu>
                    </span>
                  );
                })}
                {shellsOn && (
                  <span className="terminal-pane-tool">
                    <Menu
                      label={t("terminal.show_session", { name: it.name })}
                      title={t("terminal.show_session", { name: it.name })}
                      button={<Icon name="terminal" size={14} />}
                      float
                      onOpenChange={setChooser}
                    >
                      {(done) => chooserBody(leaf, "row", done)}
                    </Menu>
                  </span>
                )}
                {shownLeaves.length > 1 && (
                  <button
                    type="button"
                    className="button button-quiet icon-button terminal-pane-tool"
                    aria-label={t(zoom === leaf.id ? "terminal.pane_restore" : "terminal.pane_zoom", { name: it.name })}
                    title={t(zoom === leaf.id ? "terminal.pane_restore" : "terminal.pane_zoom", { name: it.name })}
                    aria-pressed={zoom === leaf.id}
                    onClick={() => setZoomed(zoom === leaf.id ? null : leaf.id)}
                  >
                    <Icon name={zoom === leaf.id ? "compact" : "zoom"} size={14} />
                  </button>
                )}
                {leaf.target.t !== "self" && (
                  <button
                    type="button"
                    className="button button-quiet icon-button terminal-pane-tool"
                    aria-label={closeLabel(leaf.target, it.name)}
                    title={closeLabel(leaf.target, it.name)}
                    onClick={() => close(leaf)}
                  >
                    <Icon name="close" size={14} />
                  </button>
                )}
              </span>
            </div>
            {leaf.target.t === "self" ? (
              children
            ) : leaf.target.t === "shell" ? (
              <ShellBody project={project} member={leaf.target.member} title={it.name} notice={notice} leaveTo={() => paneStop(index + 1)} />
            ) : leaf.target.t === "term" ? (
              <TermBody
                user={user}
                project={project}
                leaf={leaf.id}
                member={leaf.target.member}
                card={leaf.target.card}
                title={it.name}
                notice={notice}
                leaveTo={() => paneStop(index + 1)}
              />
            ) : it.why !== null || it.card === null ? (
              <div className="terminal-unavailable">
                <p role="status">{it.why}</p>
              </div>
            ) : (
              <TerminalSurface
                termKey={cardTerminal(it.card.id).key}
                path={cardTerminal(it.card.id).path}
                title={t("terminal.frame_title", { name: it.name })}
                notice={notice}
                leaveTo={() => paneStop(index + 1)}
              />
            )}
          </div>
        );
      })}
      {zoom === null &&
        placed.splits.map(({ split: s, rect }) => (
          <Border
            key={s.id}
            split={s}
            rect={rect}
            area={area}
            box={box}
            minW={coarse() ? MIN_W_COARSE : MIN_W}
            label={t("terminal.pane_resize", { first: nameOf(s.a, true), second: nameOf(s.b, false) })}
            onDone={(ratio) => changeTree(user, project, (now) => setRatio(now, s.id, ratio, 0))}
          />
        ))}
    </div>
  );
}

const pct = (n: number) => `${n * 100}%`;
const place = (r: PaneRect): CSSProperties => ({ insetInlineStart: pct(r.x), insetBlockStart: pct(r.y), inlineSize: pct(r.w), blockSize: pct(r.h) });

/** The line between a split's two children: drag it, or focus it and use the arrow keys (Home and
 *  End go to the limits, Enter back to the middle); a double press puts it back in the middle too.
 *  While dragged only the line moves (the sessions keep their size), and the panes take the new
 *  place once, when it is let go. Follows the pointer in either direction: side by side, the first
 *  child is at the inline start (the right, in Arabic). */
function Border({
  split,
  rect,
  area,
  box,
  minW,
  label,
  onDone,
}: {
  split: PaneSplit;
  rect: PaneRect;
  area: RefObject<HTMLDivElement | null>;
  box: { w: number; h: number };
  minW: number;
  label: string;
  onDone: (ratio: number) => void;
}) {
  const row = split.dir === "row";
  const [ghost, setGhost] = useState<number | null>(null);

  // The ratio's limits, so neither side gets smaller than its panes can use; null when the area is
  // too small for both (the border then stays where it is).
  const size = row ? box.w * rect.w : box.h * rect.h;
  const min = row ? minW : MIN_H;
  const lowest = size > 0 ? Math.max(MIN_RATIO, (span(split.a, split.dir) * min) / size) : MIN_RATIO;
  const highest = size > 0 ? Math.min(1 - MIN_RATIO, 1 - (span(split.b, split.dir) * min) / size) : 1 - MIN_RATIO;
  const range: [number, number] | null = lowest <= highest ? [lowest, highest] : null;
  const clamp = (ratio: number) => (range ? Math.min(range[1], Math.max(range[0], ratio)) : split.ratio);
  const apply = (ratio: number) => {
    if (Math.abs(ratio - split.ratio) > 0.0001) onDone(ratio);
  };
  const rtl = () => (area.current ? getComputedStyle(area.current).direction === "rtl" : false);

  const fromPointer = (x: number, y: number): number | null => {
    const r = area.current?.getBoundingClientRect();
    if (!r) return null;
    if (row) {
      const start = rtl() ? r.right - rect.x * r.width : r.left + rect.x * r.width;
      const offset = rtl() ? start - x : x - start;
      return clamp(offset / (rect.w * r.width));
    }
    return clamp((y - (r.top + rect.y * r.height)) / (rect.h * r.height));
  };

  const at = row ? rect.x + rect.w * (ghost ?? split.ratio) : rect.y + rect.h * (ghost ?? split.ratio);
  const style: CSSProperties = row
    ? { insetInlineStart: `calc(${pct(at)} - 3px)`, insetBlockStart: pct(rect.y), blockSize: pct(rect.h), inlineSize: "6px" }
    : { insetBlockStart: `calc(${pct(at)} - 3px)`, insetInlineStart: pct(rect.x), inlineSize: pct(rect.w), blockSize: "6px" };
  const [low, high] = range ?? [split.ratio, split.ratio];

  const onKeyDown = (e: ReactKeyboardEvent<HTMLDivElement>) => {
    let next: number | null = null;
    const back = row ? (rtl() ? "ArrowRight" : "ArrowLeft") : "ArrowUp";
    const on = row ? (rtl() ? "ArrowLeft" : "ArrowRight") : "ArrowDown";
    if (e.key === back) next = split.ratio - STEP;
    else if (e.key === on) next = split.ratio + STEP;
    else if (e.key === "Home") next = 0;
    else if (e.key === "End") next = 1;
    else if (e.key === "Enter") next = 0.5;
    if (next === null) return;
    e.preventDefault();
    apply(clamp(next));
  };
  const letGo = () => {
    if (ghost !== null) apply(ghost);
    setGhost(null);
  };

  return (
    <div
      className="term-border"
      data-dir={split.dir}
      data-dragging={ghost !== null || undefined}
      style={style}
      role="separator"
      tabIndex={0}
      aria-label={label}
      aria-orientation={row ? "vertical" : "horizontal"}
      aria-valuemin={Math.round(low * 100)}
      aria-valuemax={Math.round(high * 100)}
      aria-valuenow={Math.round(split.ratio * 100)}
      onPointerDown={(e) => {
        if (e.button !== 0) return;
        e.preventDefault();
        e.currentTarget.setPointerCapture(e.pointerId);
        setGhost(split.ratio);
      }}
      onPointerMove={(e) => {
        if (ghost === null) return;
        const ratio = fromPointer(e.clientX, e.clientY);
        if (ratio !== null) setGhost(ratio);
      }}
      onPointerUp={(e) => {
        if (ghost === null) return;
        e.currentTarget.releasePointerCapture(e.pointerId);
        letGo();
      }}
      onPointerCancel={letGo}
      onDoubleClick={() => apply(clamp(0.5))}
      onKeyDown={onKeyDown}
    />
  );
}

type ShellState =
  | { state: "idle" }
  | { state: "opening" }
  | { state: "failed"; message: string }
  | { state: "open"; card: string }
  | { state: "over"; why: "ended" | "forbidden" };

/** The owner's shell in a member's folder, as the partner tool opens it (WorkbenchPanes.tsx): never
 *  the agent's session, and Rubban never types into it. Opened when chosen; a pane remembered from
 *  before waits for a press, so a reload starts nothing by itself. A shell that ended (exit) or was
 *  refused offers the same press again. */
function ShellBody({ project, member, title, notice, leaveTo }: { project: string; member: string; title: string; notice: string | null; leaveTo: () => HTMLElement | null }) {
  const { t } = useTranslation();
  const key = shellKey(project, member);
  const [state, setState] = useState<ShellState>(shells.has(key) ? { state: "opening" } : { state: "idle" });
  const live = useRef(true);
  const failed = (err: unknown) => errorText(t, err, ["workbench.partner.errors", "workbench.errors", "errors"], { name: member });
  const fail = useRef(failed);
  useEffect(() => {
    fail.current = failed;
  });
  const follow = (p: Promise<string>) =>
    p.then(
      (card) => live.current && setState({ state: "open", card }),
      (err: unknown) => live.current && setState({ state: "failed", message: fail.current(err) }),
    );
  useEffect(() => {
    live.current = true;
    shells.get(shellKey(project, member))?.then(
      (card) => live.current && setState({ state: "open", card }),
      (err: unknown) => live.current && setState({ state: "failed", message: fail.current(err) }),
    );
    return () => {
      live.current = false;
    };
  }, [project, member]);

  if (state.state === "open")
    return (
      <ShellTerminal
        card={state.card}
        title={title}
        notice={notice}
        leaveTo={leaveTo}
        onOver={(why) => {
          shells.delete(key); // the next press asks the service again
          setState({ state: "over", why });
        }}
      />
    );
  return (
    <div className="terminal-unavailable">
      {state.state === "opening" ? (
        <p role="status">{t("terminal.opening")}</p>
      ) : (
        <>
          {state.state === "over" && <p role={state.why === "forbidden" ? "alert" : "status"}>{t(state.why === "forbidden" ? "terminal.state.forbidden" : "terminal.state.ended")}</p>}
          <button
            type="button"
            className="button"
            onClick={() => {
              setState({ state: "opening" });
              void follow(openShell(project, member));
            }}
          >
            <Icon name="shell" size={18} />
            <span>{t("workbench.partner.open")}</span>
          </button>
        </>
      )}
      {state.state === "failed" && (
        <p className="thread-result" role="alert">
          {state.message}
        </p>
      )}
    </div>
  );
}

/** An opened shell's terminal, until it ends or is refused: then its pane offers to open it again. */
function ShellTerminal({
  card,
  title,
  notice,
  leaveTo,
  onOver,
}: {
  card: string;
  title: string;
  notice: string | null;
  leaveTo: () => HTMLElement | null;
  onOver: (why: "ended" | "forbidden") => void;
}) {
  const term = cardTerminal(card);
  const status = useTerminal(term.key).status;
  const over = useRef(onOver);
  useEffect(() => {
    over.current = onOver;
  });
  useEffect(() => {
    if (status !== "ended" && status !== "forbidden") return;
    closeTerminal(term.key); // what it showed is gone: opened again, it starts clean
    over.current(status);
  }, [status, term.key]);
  return <TerminalSurface termKey={term.key} path={term.path} title={title} notice={notice} leaveTo={leaveTo} />;
}

/** A plain shell of the owner's own (``term``): opened by the split that made its pane, attached
 *  again after a reload by its card. Never the agent's session, and Rubban never types into it.
 *  A shell that ended (exit) or was refused, or failed to open, offers a fresh one in the same
 *  folder; a pane remembered without a card (closed mid-open) waits for that press. */
function TermBody({
  user,
  project,
  leaf,
  member,
  card,
  title,
  notice,
  leaveTo,
}: {
  user: string;
  project: string;
  leaf: string;
  member: string | null;
  card: string | null;
  title: string;
  notice: string | null;
  leaveTo: () => HTMLElement | null;
}) {
  const { t } = useTranslation();
  const [over, setOver] = useState<{ card: string; why: "ended" | "forbidden" } | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const [asks, setAsks] = useState(0); // a press: the pending shell to follow changed
  const held = pending.get(pendingKey(user, project, leaf));
  const message = (err: unknown) =>
    errorText(t, err, ["terminal.shell_errors", "workbench.partner.errors", "workbench.errors", "errors"], {
      name: member ?? t("room.lead"),
      max: err instanceof ApiError ? err.params.max : undefined,
    });
  const say = useRef(message);
  useEffect(() => {
    say.current = message;
  });
  useEffect(() => {
    if (!held) return;
    let live = true;
    held.catch((err: unknown) => live && setFailed(say.current(err)));
    return () => {
      live = false;
    };
  }, [held, asks]);

  if (held)
    return (
      <div className="terminal-unavailable">
        <p role="status">{t("terminal.opening")}</p>
      </div>
    );
  if (card !== null && over?.card !== card)
    return <ShellTerminal card={card} title={title} notice={notice} leaveTo={leaveTo} onOver={(why) => setOver({ card, why })} />;
  const ended = card !== null && over?.card === card ? over.why : null;
  return (
    <div className="terminal-unavailable">
      {ended && <p role={ended === "forbidden" ? "alert" : "status"}>{t(ended === "forbidden" ? "terminal.state.forbidden" : "terminal.state.ended")}</p>}
      {failed !== null && (
        <p className="thread-result" role="alert">
          {failed}
        </p>
      )}
      <button
        type="button"
        className="button"
        onClick={() => {
          // A refused shell may still run (the terminal was turned off): the fresh one replaces it.
          if (card !== null) void api.closeShell(project, card).catch(() => undefined);
          setFailed(null);
          startShell(user, project, leaf, member, card);
          setAsks((n) => n + 1);
        }}
      >
        <Icon name="shell" size={18} />
        <span>{t(failed !== null ? "terminal.shell_again" : "terminal.shell_new")}</span>
      </button>
    </div>
  );
}
