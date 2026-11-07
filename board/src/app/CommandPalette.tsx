import { useEffect, useId, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import { Modal } from "../components/Modal";
import { openAppearance } from "./appearanceStore";
import { openConsole, useConsoleOffered } from "./consoleStore";
import { ROOM, useLive } from "./live";
import { NewConversationDialog } from "./NewConversation";
import { useSessionCommands } from "./sessionCommands";
import { go, navigate, openItem, openProjectHref, type Route } from "./router";
import { parseRef } from "./tickets";

// The command palette (002 US4, FR-037; 016 FR-031): ⌘K or Ctrl+K, or the sidebar's button on touch
// screens. Search, every place the board has, switch project, start a new conversation, open what
// needs you, and what the open session's menu holds. A combobox over a
// listbox: arrow keys move, Enter runs, Escape closes, and the screen reader hears the active
// option. Every action here is also reachable by touch elsewhere on the board.

export const OPEN_PALETTE = "rubban:palette";

function openHash(target: string): void {
  navigate(target);
}

interface Command {
  id: string;
  label: string;
  group: string;
  run: () => void;
}

export function CommandPalette({ owner = false }: { owner?: boolean }) {
  const { t, i18n } = useTranslation();
  const { projects, project, workspace, online } = useLive();
  const session = useSessionCommands();
  const consoleOffered = useConsoleOffered();
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const [active, setActive] = useState(0);
  const [startWith, setStartWith] = useState<{ project: string; thread: string } | null>(null);
  const listId = useId();
  const titleId = useId();

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && !e.altKey && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setOpen((o) => !o);
      }
    };
    const onAsk = () => setOpen(true);
    window.addEventListener("keydown", onKey);
    window.addEventListener(OPEN_PALETTE, onAsk);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener(OPEN_PALETTE, onAsk);
    };
  }, []);

  // Focus goes back to what had it when the palette opened (the Modal), once it has gone.
  const close = () => {
    setOpen(false);
    setQ("");
    setActive(0);
  };

  const commands = useMemo<Command[]>(() => {
    const out: Command[] = [];
    const text = q.trim();
    // 011 FR-005: a conversation's reference (3, HA-3, HA-3-site) opens it, first of all; the
    // conversation address resolves it in the project being viewed (refs/), or says it is not there.
    if (project && parseRef(text))
      out.push({
        id: "ref",
        label: t("palette.open_ref", { ref: text }),
        group: t("palette.go"),
        run: () => go({ name: "ticket", project, ref: text, thread: null }),
      });
    if (text.length >= 2)
      out.push({
        id: "search",
        label: t("palette.search", { q: text }),
        group: t("search.title"),
        run: () => go({ name: "search", query: new URLSearchParams({ q: text }).toString() }),
      });
    // What the open session's menu holds, first among what is always here: it is what is on screen.
    for (const c of session) out.push({ ...c, group: t("palette.session") });
    out.push({ id: "home", label: t("sidebar.overview"), group: t("palette.go"), run: () => go({ name: "home" }) });
    const place = (id: string, label: string, to: Route) => out.push({ id, label, group: t("palette.go"), run: () => go(to) });
    place("search-page", t("inav.search"), { name: "search", query: "" });
    place("usage", t("inav.usage"), { name: "usage", query: "" });
    if (project) place("agents", t("agents.title"), { name: "manage_agents", project });
    if (project) place("history", t("history.title_all"), { name: "history", project, thread: null });
    if (owner) {
      place("spaces", t("inav.projects"), { name: "spaces" });
      place("new-project", t("home.add_project"), { name: "new_project" });
      place("users", t("users.title"), { name: "users" });
      place("readiness", t("readiness.title"), { name: "readiness" });
      place("server", t("server.title"), { name: "server" });
      place("danger", t("danger.title"), { name: "danger" });
      if (project) place("project-settings", t("settings_project.title"), { name: "settings", project });
    }
    // 009: the owner's rub console (opened after the palette has closed and given focus back).
    if (consoleOffered)
      out.push({ id: "console", label: t("console.open"), group: t("palette.go"), run: () => window.setTimeout(() => openConsole(), 0) });
    // 014 FR-016: how the board looks (opened, as the console is, once the palette has closed).
    out.push({ id: "appearance", label: t("settings.appearance"), group: t("inav.settings"), run: () => window.setTimeout(openAppearance, 0) });
    for (const p of projects ?? [])
      out.push({
        id: `p-${p.project}`,
        label: t("palette.go_project", { name: p.project }),
        group: t("palette.go"),
        run: () => openHash(openProjectHref(p.project)),
      });
    if (project && workspace?.workspace === project) {
      const threads = [
        ...(workspace.lead?.enabled === false ? [] : [ROOM]),
        ...(workspace.members ?? []).map((m) => m.name),
      ];
      for (const thread of threads)
        out.push({
          id: `n-${thread}`,
          label: thread === ROOM ? t("new.title_room") : t("new.title_agent", { name: thread }),
          group: t("new.open"),
          run: () => setStartWith({ project, thread }),
        });
    }
    // Offline, what needs you is last known, not current: not offered as if it were.
    if (online)
      for (const p of projects ?? [])
        for (const item of p.needs_you_items)
          out.push({
            id: `w-${p.project}-${item.kind === "agent_request" ? item.request : item.card}`,
            label:
              item.kind === "agent_request"
                ? t("palette.open_request", { agent: item.agent, ref: item.ref, project: p.project })
                : t("palette.open_needs", {
                    name: item.kind === "lead_session" ? t("room.lead") : item.name,
                    project: p.project,
                  }),
            group: t("nav.needs_you"),
            run: () => openItem(item.kind === "agent_request" ? item.request : item.card), // 012 US9: over the page
          });
    const needle = text.toLocaleLowerCase(i18n.language);
    return out.filter((c) => c.id === "search" || c.id === "ref" || !needle || c.label.toLocaleLowerCase(i18n.language).includes(needle)).slice(0, 60);
  }, [q, projects, project, workspace, online, consoleOffered, owner, session, t, i18n.language]);

  const pick = (c: Command | undefined) => {
    if (!c) return;
    close();
    c.run();
  };
  const current = Math.min(active, Math.max(0, commands.length - 1));

  return (
    <>
      {open && (
        <Modal className="sheet palette" labelledBy={titleId} onClose={close} dataHaloTone="tool">
          <div className="sheet-body">
            <h2 id={titleId} className="visually-hidden">
              {t("palette.title")}
            </h2>
            <input
              className="search-input"
              role="combobox"
              aria-expanded="true"
              aria-controls={listId}
              aria-autocomplete="list"
              aria-activedescendant={commands[current] ? `${listId}-${current}` : undefined}
              aria-label={t("palette.label")}
              placeholder={t("palette.placeholder")}
              dir="auto"
              value={q}
              autoFocus
              onChange={(e) => {
                setQ(e.target.value);
                setActive(0);
              }}
              onKeyDown={(e) => {
                if (e.key === "ArrowDown") {
                  e.preventDefault();
                  setActive((a) => Math.min(a + 1, commands.length - 1));
                } else if (e.key === "ArrowUp") {
                  e.preventDefault();
                  setActive((a) => Math.max(a - 1, 0));
                } else if (e.key === "Enter") {
                  e.preventDefault();
                  pick(commands[current]);
                }
              }}
            />
            <ul id={listId} className="palette-list" role="listbox" aria-label={t("palette.label")}>
              {commands.map((c, i) => (
                <li
                  key={c.id}
                  id={`${listId}-${i}`}
                  role="option"
                  aria-selected={i === current}
                  className={`palette-option${i === current ? " is-active" : ""}`}
                  onPointerMove={(e) => {
                    // Only a pointer that really moved: a list drawn under a resting pointer must
                    // not take the keyboard's place.
                    if (e.movementX !== 0 || e.movementY !== 0) setActive(i);
                  }}
                  onClick={() => pick(c)}
                >
                  <span className="palette-label">{c.label}</span>
                  <span className="palette-group">{c.group}</span>
                </li>
              ))}
            </ul>
            {commands.length === 0 && <p className="empty">{t("palette.none")}</p>}
          </div>
        </Modal>
      )}
      {startWith && (
        <NewConversationDialog project={startWith.project} thread={startWith.thread} onClose={() => setStartWith(null)} />
      )}
    </>
  );
}

/** The palette's touch button, for the sidebar's head (search on demand, the audit). */
export function PaletteButton() {
  const { t } = useTranslation();
  return (
    <button
      type="button"
      className="button button-quiet icon-button palette-button touch-target"
      aria-label={t("palette.open")}
      onClick={() => window.dispatchEvent(new Event(OPEN_PALETTE))}
    >
      <svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true" focusable="false">
        <circle cx="10.5" cy="10.5" r="6" fill="none" stroke="currentColor" strokeWidth="2" />
        <path d="M15 15 L20 20" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
      </svg>
    </button>
  );
}
