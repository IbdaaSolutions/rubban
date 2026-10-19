import { useId, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";

import { api, ApiError, type CardData } from "../api";

// Native text input, so Arabic (or any RTL text) displays correctly while typing (FR-052).
// The text is sent exactly as typed; the service decides whether it is safe to submit.
// Closed by default: a card shows a single "write" button only while the session can take text.
// An open form stays open (keeping the draft) if the session gets busy meanwhile, and says why.
export function Composer({ card }: { card: CardData }) {
  const { t } = useTranslation();
  const id = useId();
  const [open, setOpen] = useState(false);
  const [text, setText] = useState("");
  const [status, setStatus] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const blocked = card.composer_available ? null : card.composer_block_reason;

  const send = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    try {
      await api.compose(card.id, text);
      setText("");
      setOpen(false);
      setStatus(t("composer.sent"));
    } catch (err) {
      const code = err instanceof ApiError ? err.code : "unknown_error";
      setStatus(t(`composer.result.${code}`, { defaultValue: t("errors.unknown_error") }));
    } finally {
      setBusy(false);
    }
  };

  if (!open) {
    if (blocked !== null) return null; // the card's lane and reason already say why
    return (
      <div className="composer">
        {status && (
          <p className="card-meta" role="status">
            {status}
          </p>
        )}
        <button
          type="button"
          className="button"
          onClick={() => {
            setStatus(null);
            setOpen(true);
          }}
        >
          {t("composer.label")}
        </button>
      </div>
    );
  }

  return (
    <form className="composer" onSubmit={send}>
      <label htmlFor={id}>{t("composer.label")}</label>
      <textarea
        id={id}
        dir="auto"
        rows={3}
        value={text}
        maxLength={8000}
        autoFocus
        onChange={(e) => setText(e.target.value)}
        disabled={busy}
        aria-describedby={`${id}-status`}
      />
      <p id={`${id}-status`} className="card-meta" role="status" aria-live="polite">
        {blocked ? t(`composer.blocked.${blocked}`, { defaultValue: t("composer.blocked.unknown") }) : status}
      </p>
      <div className="composer-row">
        <button type="button" className="button" onClick={() => setOpen(false)}>
          {t("action.cancel")}
        </button>
        <button type="submit" className="button button-primary" disabled={blocked !== null || busy || !text.trim()}>
          {t("composer.send")}
        </button>
      </div>
    </form>
  );
}
