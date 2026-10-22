import { useId, useState, type RefObject } from "react";
import { useTranslation } from "react-i18next";

import { api, ApiError, type Prompt } from "../api";
import { UserName } from "../components/LockMark";
import { Ltr, slot, withIslands } from "../components/Ltr";
import { Modal } from "../components/Modal";
import { formatCount } from "../components/numbers";
import { Confirm } from "./ConversationActions";
import { errorText } from "./ConversationList";
import type { PromptScope } from "./SavedPrompts";

// The saved-prompt editor (006 US1, FR-010, FR-013): a modal dialog (a sheet on phones), so focus
// stays inside it and Escape closes it. Label and text take their direction from what is typed
// (dir="auto") and are saved exactly as typed: never trimmed or reshaped. Who a prompt is for is
// chosen once, at creation. Refusals are the service's, said in place from the catalogue.
const LABEL_MAX = 80; // the service's limit (data-model.md, saved_prompt.label)
const TEXT_MAX = 8000; // composer.MAX_CHARS
const PROMPT_LIMIT = 50; // per scope (FR-010)
const ALLOWED_COMMAND = "/compact"; // the slash allowlist (FR-003), a code island in the refusal

const LABEL_CODES = new Set(["label_empty", "label_too_long"]);
const TEXT_CODES = new Set(["empty_text", "text_too_long", "control_characters", "slash_not_allowed"]);

export function PromptEditor({
  project,
  scope,
  name,
  prompt,
  onSaved,
  onClose,
  returnFocus,
}: {
  project: string;
  scope: PromptScope;
  name: string;
  /** null: a new prompt. */
  prompt: Prompt | null;
  onSaved: () => void;
  /** ``deleted``: the prompt is gone, so focus cannot go back to its chip. */
  onClose: (deleted?: boolean) => void;
  /** Where focus goes once it has closed (set by ``onClose``); default: what opened it. */
  returnFocus?: RefObject<HTMLElement | null>;
}) {
  const { t, i18n } = useTranslation();
  const id = useId();
  const [label, setLabel] = useState(prompt?.label ?? "");
  const [text, setText] = useState(prompt?.text ?? "");
  const [forOwn, setForOwn] = useState(true); // a new prompt: this thread's own scope, or the project
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<{ code: string; message: string } | null>(null);
  const [confirming, setConfirming] = useState(false);

  const close = (deleted = false) => onClose(deleted);

  const max = (code: string) => (code === "label_too_long" ? LABEL_MAX : code === "prompt_limit" ? PROMPT_LIMIT : TEXT_MAX);
  const fail = (err: unknown) => {
    const code = err instanceof ApiError ? err.code : "unknown_error";
    const raw = err instanceof ApiError && typeof err.params.max === "number" ? err.params.max : max(code);
    setFailure({ code, message: errorText(t, err, ["prompts.errors", "errors"], {
        max: formatCount(raw, i18n.language),
        command: ALLOWED_COMMAND,
      }) });
  };

  const save = async () => {
    if (busy) return;
    setBusy(true);
    setFailure(null);
    try {
      if (prompt) await api.prompts.update(project, prompt.id, { label, text });
      else if (!forOwn) await api.prompts.create(project, { scope: "project", label, text });
      else if (scope.kind === "lead") await api.prompts.create(project, { scope: "lead", label, text });
      else await api.prompts.create(project, { scope: "member", member: scope.name, label, text });
      onSaved();
      close();
    } catch (err) {
      fail(err);
    } finally {
      setBusy(false);
    }
  };

  const remove = async () => {
    if (!prompt || busy) return;
    setBusy(true);
    setFailure(null);
    try {
      await api.prompts.remove(project, prompt.id);
      onSaved();
      close(true);
    } catch (err) {
      setConfirming(false);
      fail(err);
    } finally {
      setBusy(false);
    }
  };

  // "Only {{name}}": the member's name an LTR island inside the reader's sentence (XI).
  const onlyMember = (member: string) =>
    withIslands(t("prompts.editor.scope_member", { name: slot("name") }), { name: <Ltr value={member} /> });
  // Who an existing prompt is for, as words (fixed after creation).
  const scopeText = (p: Prompt) =>
    p.scope === "project"
      ? t("prompts.editor.scope_project")
      : p.scope === "lead"
        ? t("prompts.editor.scope_lead")
        : onlyMember(p.member ?? "");
  const own = scope.kind === "lead" ? t("prompts.editor.scope_lead") : onlyMember(name);
  const labelError = failure !== null && LABEL_CODES.has(failure.code);
  const textError = failure !== null && TEXT_CODES.has(failure.code);
  // Save is off until both are written, and while saving: why, in words, beside it (XII).
  const missing = [label === "" ? "label_empty" : null, text === "" ? "empty_text" : null].filter((c) => c !== null);
  const saveOff = busy || missing.length > 0;

  // The Modal is portalled to the body: the editor is opened from inside the composer's <form>,
  // and a nested <form> would be submitted natively by the browser (a page reload).
  return (
    <Modal className="sheet prompt-editor" labelledBy={`${id}-title`} onClose={() => close()} returnFocus={returnFocus}>
      <form
        className="sheet-body"
        onSubmit={(e) => {
          e.preventDefault();
          void save();
        }}
      >
        <h2 id={`${id}-title`} className="sheet-title">
          {prompt ? t("prompts.editor.title_edit") : t("prompts.editor.title_new")}
        </h2>
        <label className="field" htmlFor={`${id}-label`}>
          <span>{t("prompts.editor.label")}</span>
          <input
            id={`${id}-label`}
            type="text"
            dir="auto"
            value={label}
            autoFocus
            autoComplete="off"
            spellCheck={false}
            aria-invalid={labelError}
            aria-describedby={labelError ? `${id}-error` : `${id}-label-hint`}
            onChange={(e) => setLabel(e.target.value)}
          />
        </label>
        <p id={`${id}-label-hint`} className="choice-hint">
          {t("prompts.editor.label_hint", { max: formatCount(LABEL_MAX, i18n.language) })}
        </p>
        <label className="field" htmlFor={`${id}-text`}>
          <span>{t("prompts.editor.text")}</span>
          <textarea
            id={`${id}-text`}
            className="prompt-editor-text"
            dir="auto"
            rows={4}
            value={text}
            aria-invalid={textError}
            aria-describedby={textError ? `${id}-error` : `${id}-text-hint`}
            onChange={(e) => setText(e.target.value)}
          />
        </label>
        <p id={`${id}-text-hint`} className="choice-hint">
          {t("prompts.editor.text_hint")}
        </p>
        {prompt ? (
          <p className="choice-hint">
            <strong>{t("prompts.editor.scope")}</strong> <span>{scopeText(prompt)}</span>
          </p>
        ) : (
          <fieldset className="choices">
            <legend className="choices-legend">{t("prompts.editor.scope")}</legend>
            <label className="choice">
              <input type="radio" name={`${id}-scope`} checked={forOwn} onChange={() => setForOwn(true)} />
              <span>{own}</span>
            </label>
            <label className="choice">
              <input type="radio" name={`${id}-scope`} checked={!forOwn} onChange={() => setForOwn(false)} />
              <span>{t("prompts.editor.scope_project")}</span>
            </label>
            <span className="choice-hint">{t("prompts.editor.scope_fixed")}</span>
          </fieldset>
        )}
        {prompt && (
          <p className="choice-hint">
            {withIslands(t("prompts.editor.saved_by", { user: slot("user") }), {
              user: <UserName name={prompt.created_by} removed={prompt.created_by_removed ?? false} />,
            })}
          </p>
        )}
        {failure && (
          <p id={`${id}-error`} className="error" role="alert">
            {failure.message}
          </p>
        )}
        {confirming && prompt ? (
          <Confirm
            text={t("prompts.editor.delete_confirm", { label: prompt.label })}
            confirmLabel={t("prompts.editor.delete")}
            onConfirm={() => void remove()}
            onCancel={() => setConfirming(false)}
          />
        ) : (
          <div className="action-buttons sheet-buttons">
            <button
              type="submit"
              className="button button-primary"
              disabled={saveOff}
              aria-busy={busy}
              aria-describedby={saveOff ? `${id}-save-why` : undefined}
            >
              {t("prompts.editor.save")}
            </button>
            <button type="button" className="button" onClick={() => close()}>
              {t("action.cancel")}
            </button>
            {prompt && (
              <button type="button" className="button button-danger prompt-editor-delete" disabled={busy} onClick={() => setConfirming(true)}>
                {t("prompts.editor.delete")}
              </button>
            )}
          </div>
        )}
        {!confirming && saveOff && (
          // One sentence per reason, each whole (never joined in code).
          <div id={`${id}-save-why`} className="choice-hint prompt-editor-why">
            {busy ? <p>{t("brief.saving")}</p> : missing.map((code) => <p key={code}>{t(`prompts.errors.${code}`)}</p>)}
          </div>
        )}
      </form>
    </Modal>
  );
}
