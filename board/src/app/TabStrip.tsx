import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import { useTranslation } from "react-i18next";

import { Icon } from "../components/Icon";
import { Identity } from "../components/Identity";
import { LockMark } from "../components/LockMark";
import { Ltr } from "../components/Ltr";
import { StateBadge } from "../components/StateBadge";
import { needsYou, ROOM, cardFor, shownFor, useLive } from "./live";
import { go, threadHref } from "./router";

// Open threads as tabs (005 FR-017), from 1280px: each with its identity, state and name. The list
// is this browser tab's own (sessionStorage), per project. Closing a tab only takes it off this
// list: it stops nothing. They open pages, so they are links in a navigation list (the current one
// marked), not ARIA tabs; the arrow keys still move between them (mirrored in right-to-left text).
const KEY = (project: string) => `rubban.tabs.${project}`;

function read(project: string): string[] {
  try {
    const raw = sessionStorage.getItem(KEY(project));
    const list: unknown = raw ? JSON.parse(raw) : [];
    return Array.isArray(list) ? list.filter((x): x is string => typeof x === "string") : [];
  } catch {
    return [];
  }
}

function write(project: string, tabs: string[]): void {
  try {
    sessionStorage.setItem(KEY(project), JSON.stringify(tabs));
  } catch {
    // private mode or full storage: tabs last only while the page is open
  }
}

export function TabStrip({ current }: { current: string }) {
  const { t } = useTranslation();
  const { cards, workspace, project } = useLive();
  const members = (workspace?.members ?? []).map((m) => m.name);
  const [tabs, setTabs] = useState<string[]>(() => (project ? read(project) : []));
  const [forProject, setForProject] = useState(project);
  if (forProject !== project) {
    setForProject(project);
    setTabs(project ? read(project) : []);
  }
  // A thread opened is a tab (when the address moves to it, not on every render, so a tab just
  // closed is not put back before the address follows); one whose member left is dropped.
  const known = (thread: string) => thread === ROOM || members.includes(thread);
  const isKnown = known(current);
  const [seen, setSeen] = useState<string | null>(null); // the thread last added, while known
  const arrived = isKnown ? current : null;
  if (arrived !== seen) {
    setSeen(arrived);
    if (arrived !== null && !tabs.includes(arrived)) setTabs([...tabs, arrived]);
  }
  const shown = tabs.filter(known);
  useEffect(() => {
    if (project && workspace?.workspace === project) write(project, shown);
  }, [project, workspace?.workspace, shown.join("\u0000")]); // eslint-disable-line react-hooks/exhaustive-deps

  const strip = useRef<HTMLElement>(null);
  const onKey = (e: KeyboardEvent<HTMLElement>) => {
    const items = Array.from(strip.current?.querySelectorAll<HTMLAnchorElement>("a.tab-link") ?? []);
    const i = items.indexOf(document.activeElement as HTMLAnchorElement);
    if (i < 0) return;
    const rtl = getComputedStyle(e.currentTarget).direction === "rtl";
    const step = e.key === "ArrowRight" ? (rtl ? -1 : 1) : e.key === "ArrowLeft" ? (rtl ? 1 : -1) : 0;
    const to = e.key === "Home" ? 0 : e.key === "End" ? items.length - 1 : step ? (i + step + items.length) % items.length : -1;
    if (to < 0) return;
    e.preventDefault();
    items[to]?.focus();
  };
  const close = (thread: string) => {
    const left = shown.filter((x) => x !== thread);
    setTabs(left);
    if (thread !== current || !project) return;
    // The open tab closed: the last one left, or the project's deck when none is.
    const next = left.at(-1);
    go(next ? { name: "thread", project, thread: next, terminal: false } : { name: "list", project });
  };
  // 016 FR-028: on demand, only with two or more open; the list keeps counting beneath.
  if (!project || shown.length < 2) return null; // FR-028: only with two or more open
  return (
    <nav className="tabstrip" aria-label={t("tabs.label")} ref={strip} onKeyDown={onKey}>
      <ul>
      {shown.map((thread) => {
        const name = thread === ROOM ? t("room.lead") : thread;
        const selected = thread === current;
        const card = cardFor(cards, thread);
        const waiting = needsYou(card);
        const lock = card?.session_lock ?? null;
        const state = t(`display.${shownFor(cards, workspace, thread).state}`);
        return (
          <li key={thread} className={`tab${selected ? " is-selected" : ""}`}>
            <a
              className="tab-link"
              aria-label={t(lock ? "tabs.tab_locked" : "tabs.tab", { name, state })}
              aria-current={selected ? "page" : undefined}
              href={threadHref(project, thread)}
            >
              <Identity index={thread === ROOM ? "lead" : members.indexOf(thread)} />
              <StateBadge shown={shownFor(cards, workspace, thread)} variant="tab" />
              <span className="tab-name">{thread === ROOM ? name : <Ltr value={name} />}</span>
              <LockMark lock={lock} />
              {waiting && <span className="tab-flag" title={t("nav.needs_you")}><Icon name="flag" size={14} /><span className="visually-hidden">{t("nav.needs_you")}</span></span>}
            </a>
            <button type="button" className="tab-close" aria-label={t("tabs.close", { name })} onClick={() => close(thread)}>
              <Icon name="close" size={14} />
            </button>
          </li>
        );
      })}
      </ul>
    </nav>
  );
}
