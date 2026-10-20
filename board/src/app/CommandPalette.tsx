import { useEffect, useId, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { itemHref } from "./Home";
import { ROOM, useLive } from "./live";
import { NewConversationDialog } from "./NewConversation";
import { go, projectHref } from "./router";

// The command palette (002 US4, FR-037): ⌘K or Ctrl+K, or the header's button on touch screens.
// Search, switch project, start a new conversation, open what needs you. A combobox over a
// listbox: arrow keys move, Enter runs, Escape closes, and the screen reader hears the active
// option. Every action here is also reachable by touch elsewhere on the board.

export const OPEN_PALETTE = "rubban:palette";

function openHash(target: string): void {
  window.location.hash = target;
}

interface Command {
  id: string;
  label: string;
  group: string;
  run: () => void;
}

export function CommandPalette() {
  const { t, i18n } = useTranslation();
  const { projects, project, workspace, online } = useLive();
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const [active, setActive] = useState(0);
  const [startWith, setStartWith] = useState<{ project: string; thread: string } | null>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  const returnTo = useRef<Element | null>(null);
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

  useEffect(() => {
    const d = dialog.current;
    if (open && d && !d.open) {
      returnTo.current = document.activeElement;
      d.showModal?.();
    }
  }, [open]);

  const close = () => {
    dialog.current?.close?.();
    setOpen(false);
    setQ("");
    setActive(0);
    if (returnTo.current instanceof HTMLElement) returnTo.current.focus();
  };

  const commands = useMemo<Command[]>(() => {
    const out: Command[] = [];
    const text = q.trim();
    if (text.length >= 2)
      out.push({
        id: "search",
        label: t("palette.search", { q: text }),
        group: t("search.title"),
        run: () => go({ name: "search", query: new URLSearchParams({ q: text }).toString() }),
      });
    out.push({ id: "home", label: t("home.title"), group: t("palette.go"), run: () => go({ name: "home" }) });
    for (const p of projects ?? [])
      out.push({
        id: `p-${p.project}`,
        label: t("palette.go_project", { name: p.project }),
        group: t("palette.go"),
        run: () => openHash(projectHref(p.project)),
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
            id: `w-${p.project}-${item.card}`,
            label: t("palette.open_needs", {
              name: item.kind === "lead_session" ? t("room.lead") : item.name,
              project: p.project,
            }),
            group: t("nav.needs_you"),
            run: () => openHash(itemHref(p.project, item)),
          });
    const needle = text.toLocaleLowerCase(i18n.language);
    return out.filter((c) => c.id === "search" || !needle || c.label.toLocaleLowerCase(i18n.language).includes(needle)).slice(0, 40);
  }, [q, projects, project, workspace, online, t, i18n.language]);

  const pick = (c: Command | undefined) => {
    if (!c) return;
    close();
    c.run();
  };
  const current = Math.min(active, Math.max(0, commands.length - 1));

  return (
    <>
      {open && (
        <dialog
          ref={dialog}
          className="sheet palette"
          aria-labelledby={titleId}
          onCancel={(e) => {
            e.preventDefault();
            close();
          }}
        >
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
        </dialog>
      )}
      {startWith && (
        <NewConversationDialog project={startWith.project} thread={startWith.thread} onClose={() => setStartWith(null)} />
      )}
    </>
  );
}

/** The palette's touch button, for the header. */
export function PaletteButton() {
  const { t } = useTranslation();
  return (
    <button
      type="button"
      className="button button-quiet palette-button"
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
