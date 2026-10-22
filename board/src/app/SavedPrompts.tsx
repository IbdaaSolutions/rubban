import { useCallback, useEffect, useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { api, type Prompt } from "../api";
import { Icon } from "../components/Icon";
import { Modal } from "../components/Modal";
import { PromptEditor } from "./PromptEditor";

// Saved prompts (006 US1, FR-002, FR-010): short texts the owner sends often, shared by every
// board user. A chip puts its text in the message box at the caret; nothing is ever sent from
// here, only by Send. This thread's own prompts come first (the member's, or the lead's in the
// room), then the project's, then "+ New".

/** Whose thread the composer writes to: the lead's room, or one member. */
export type PromptScope = { kind: "lead" } | { kind: "member"; name: string };

/** The prompts a thread shows, in order: its own scope first, then the project's, each by label
 * (the reader's collation). Other members' and, on a member, the lead's are left out. */
export function orderPrompts(prompts: readonly Prompt[], scope: PromptScope, locale: string): Prompt[] {
  const own = (p: Prompt) => (scope.kind === "lead" ? p.scope === "lead" : p.scope === "member" && p.member === scope.name);
  const collator = new Intl.Collator(locale);
  const byLabel = (a: Prompt, b: Prompt) => collator.compare(a.label, b.label) || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0);
  return [...prompts.filter(own).sort(byLabel), ...prompts.filter((p) => p.scope === "project").sort(byLabel)];
}

/** ``insert`` put into ``value`` over the selection ``start``–``end`` (a caret when equal), or
 * the whole box when it is empty; the text is never altered. Returns the new value and caret. */
export function insertAtCaret(value: string, start: number, end: number, insert: string): { value: string; caret: number } {
  if (value === "") return { value: insert, caret: insert.length };
  const from = Math.max(0, Math.min(start, end, value.length));
  const to = Math.min(value.length, Math.max(start, end, from));
  return { value: value.slice(0, from) + insert + value.slice(to), caret: from + insert.length };
}

/** A project's saved prompts: null until read; ``failed`` when the last read failed. */
export function usePrompts(project: string | null) {
  const [state, setState] = useState<{ project: string | null; prompts: Prompt[] | null; failed: boolean }>({
    project,
    prompts: null,
    failed: false,
  });
  const [revision, setRevision] = useState(0);
  if (state.project !== project) setState({ project, prompts: null, failed: false }); // never another project's
  useEffect(() => {
    if (!project) return;
    let current = true;
    api.prompts.list(project).then(
      (r) => {
        if (current) setState({ project, prompts: Array.isArray(r.prompts) ? r.prompts : [], failed: false });
      },
      () => {
        if (current) setState((s) => ({ ...s, project, failed: true }));
      },
    );
    return () => {
      current = false;
    };
  }, [project, revision]);
  const reload = useCallback(() => setRevision((r) => r + 1), []);
  return { prompts: state.project === project ? state.prompts : null, failed: state.project === project && state.failed, reload };
}

/** The chip row above the message box. ``disabled`` (with ``reasonId``, the element saying why)
 * while the box takes no text; editing stays open, since it types nothing to a session.
 * ``variant="sheet"`` (010 FR-008, a phone): one button in the box's row that opens the prompts
 * as a bottom sheet; a prompt pressed there goes into the box and the sheet closes. */
export function SavedPrompts({
  project,
  scope,
  name,
  disabled,
  reasonId,
  reason = null,
  variant = "row",
  onInsert,
}: {
  project: string;
  scope: PromptScope;
  /** The thread as shown: the member's name, or the lead's label. */
  name: string;
  disabled: boolean;
  reasonId?: string;
  /** Why the prompts are off, in words: shown in the sheet, where the box's own line is hidden. */
  reason?: string | null;
  variant?: "row" | "sheet";
  onInsert: (text: string) => void;
}) {
  const { t, i18n } = useTranslation();
  const id = useId();
  const { prompts, failed, reload } = usePrompts(project);
  const [editing, setEditing] = useState<{ prompt: Prompt | null; opener: HTMLElement } | null>(null);
  const add = useRef<HTMLButtonElement>(null);
  const back = useRef<HTMLElement | null>(null); // where focus goes once the editor has closed
  const shown = prompts === null ? [] : orderPrompts(prompts, scope, i18n.language);
  const [open, setOpen] = useState(false);
  const fold = useRef<HTMLButtonElement>(null);
  const sheet = variant === "sheet";

  const editor = editing && (
    <PromptEditor
      project={project}
      scope={scope}
      name={name}
      prompt={editing.prompt}
      onSaved={reload}
      returnFocus={back}
      onClose={(deleted) => {
        // Back where the editor was opened from; a deleted chip's button goes, so the row's "+ New".
        back.current = sheet ? fold.current : deleted ? add.current : editing.opener;
        setEditing(null);
        back.current?.focus();
      }}
    />
  );
  const failedNote = failed && (
    <p className="saved-prompts-note" role="status">
      <span>{t("prompts.load_failed")}</span>
      <button type="button" className="link-button" onClick={reload}>
        {t("prompts.reload")}
      </button>
    </p>
  );

  if (sheet)
    return (
      <>
        <button
          ref={fold}
          type="button"
          className="button button-quiet icon-button composer-tool saved-prompts-fold touch-target"
          aria-label={t("prompts.title")}
          aria-haspopup="dialog"
          aria-expanded={open}
          onClick={() => setOpen(true)}
        >
          <Icon name="bolt" size={20} />
        </button>
        {open && (
          <Modal variant="sheet" title={t("prompts.title")} className="saved-prompts-sheet" onClose={() => setOpen(false)} returnFocus={fold}>
            {disabled && reason && <p className="saved-prompts-why">{reason}</p>}
            <ul className="saved-prompts-list">
              {shown.map((p) => (
                <li key={p.id} className="saved-prompts-item">
                  <button
                    type="button"
                    className="saved-prompts-use touch-target"
                    disabled={disabled}
                    aria-describedby={[`${id}-text-${p.id}`, disabled ? reasonId : undefined].filter(Boolean).join(" ")}
                    onClick={() => {
                      setOpen(false);
                      onInsert(p.text);
                    }}
                  >
                    <bdi className="saved-prompts-label">{p.label}</bdi>
                    <span id={`${id}-text-${p.id}`} className="saved-prompts-text" dir="auto">
                      {p.text}
                    </span>
                  </button>
                  <button
                    type="button"
                    className="button button-quiet icon-button touch-target"
                    aria-label={t("prompts.edit", { label: p.label })}
                    onClick={(e) => {
                      setOpen(false);
                      setEditing({ prompt: p, opener: e.currentTarget });
                    }}
                  >
                    <Icon name="more" size={18} />
                  </button>
                </li>
              ))}
            </ul>
            {failedNote}
            <button
              type="button"
              className="button saved-prompts-new touch-target"
              onClick={(e) => {
                setOpen(false);
                setEditing({ prompt: null, opener: e.currentTarget });
              }}
            >
              <Icon name="new" size={18} />
              <span>{t("prompts.new_label")}</span>
            </button>
          </Modal>
        )}
        {editor}
      </>
    );

  return (
    <div className="saved-prompts" role="group" aria-labelledby={`${id}-title`}>
      <span id={`${id}-title`} className="saved-prompts-title">
        <Icon name="bolt" size={16} />
        <span>{t("prompts.title")}</span>
      </span>
      <ul className="saved-prompts-row">
        {shown.map((p) => (
          <li key={p.id} className="prompt-chip">
            <button
              type="button"
              className="prompt-chip-use touch-target"
              disabled={disabled}
              aria-describedby={[`${id}-text-${p.id}`, disabled ? reasonId : undefined].filter(Boolean).join(" ")}
              onClick={() => onInsert(p.text)}
            >
              <bdi>{p.label}</bdi>
            </button>
            <span id={`${id}-text-${p.id}`} className="visually-hidden" dir="auto">
              {p.text}
            </span>
            <button
              type="button"
              className="prompt-chip-edit touch-target"
              aria-label={t("prompts.edit", { label: p.label })}
              onClick={(e) => setEditing({ prompt: p, opener: e.currentTarget })}
            >
              <Icon name="more" size={16} />
            </button>
          </li>
        ))}
        <li className="prompt-chip-new">
          <button
            ref={add}
            type="button"
            className="chip chip-add touch-target"
            aria-label={t("prompts.new_label")}
            onClick={(e) => setEditing({ prompt: null, opener: e.currentTarget })}
          >
            <Icon name="new" size={16} />
            <span>{t("prompts.new")}</span>
          </button>
        </li>
      </ul>
      {failedNote}
      {editor}
    </div>
  );
}
