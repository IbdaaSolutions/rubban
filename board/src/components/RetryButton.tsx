import { useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { api } from "../api";
import { errorText } from "../app/ConversationList";
import { Icon } from "./Icon";

// Retry after a rate limit (006 US3, FR-006): one press sends "continue" to the session, through
// the composer's guards. Rubban never retries on its own and never says when the limit lifts
// (Constitution V): the result is what the service did with this press, from the catalogue. The
// message box's draft is not touched. Shown only where the card says Retry may be pressed now.
export function RetryButton({
  card,
  name,
  compact = false,
  onResult,
}: {
  card: string;
  /** The session's name as shown (the Lead's label in the room). */
  name: string;
  /** In a row, tile or queue item: a small button named for its session. */
  compact?: boolean;
  onResult?: (text: string) => void;
}) {
  const { t } = useTranslation();
  const [pending, setPending] = useState(false);
  const [result, setResult] = useState<{ text: string; failed: boolean } | null>(null);
  const sent = useRef(false); // one press, one request, whatever the pointer repeats

  const press = async () => {
    if (sent.current) return;
    sent.current = true;
    setPending(true);
    setResult(null);
    let said: { text: string; failed: boolean };
    try {
      await api.retry(card);
      said = { text: t("retry.result.delivered", { name }), failed: false };
    } catch (err) {
      said = { text: errorText(t, err, ["retry.errors", "composer.result", "errors"], { name }), failed: true };
    } finally {
      sent.current = false;
      setPending(false);
    }
    setResult(said);
    onResult?.(said.text);
  };

  return (
    <span className={`retry${compact ? " retry-compact" : ""}`}>
      <button
        type="button"
        className={`button retry-button touch-target${compact ? " button-quiet" : " button-primary"}`}
        disabled={pending}
        aria-busy={pending}
        aria-label={compact && !pending ? t("retry.button_named", { name }) : undefined}
        onClick={() => void press()}
      >
        <Icon name="retry" size={18} />
        <span>{pending ? t("retry.pending") : t("retry.button")}</span>
      </button>
      <span className={`retry-result${result?.failed ? " is-error" : ""}`} role="status">
        {result?.text}
      </span>
    </span>
  );
}
