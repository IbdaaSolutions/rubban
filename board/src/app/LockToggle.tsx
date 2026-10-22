import { useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { api, type CardData } from "../api";
import { Icon } from "../components/Icon";
import { useLockLine } from "../components/LockMark";
import { errorText } from "./ConversationList";

// Lock and Unlock a session's conversation from the board (006 US5, FR-008). Neither asks for a
// confirm; both are recorded and listed in the conversation's Timeline. While locked, nothing
// the board can do types into the session (Stop, Restart, the terminal and the Claude app stay).
// The state shown is the card's (what the service recorded), never this press's hope: the mark
// and line follow the next card.

/** Lock or unlock ``card``'s conversation; ``onNotice`` hears what happened, in words. */
export function useLockAction(card: CardData | null, name: string, onNotice: (text: string) => void) {
  const { t } = useTranslation();
  const [busy, setBusy] = useState(false);
  const sent = useRef(false);
  const locked = card?.session_lock != null;
  const toggle = async () => {
    if (!card || sent.current) return;
    sent.current = true;
    setBusy(true);
    try {
      if (locked) await api.unlock(card.id);
      else await api.lock(card.id);
      onNotice(t(locked ? "lock.result.unlocked" : "lock.result.locked", { name }));
    } catch (err) {
      onNotice(errorText(t, err, ["lock.errors", "errors"], { name }));
    } finally {
      sent.current = false;
      setBusy(false);
    }
  };
  return { locked, busy, toggle };
}

/** The toolbar's Lock (the 005 slot, last): a toggle button, pressed while locked. */
export function LockToggle({ card, name, onNotice }: { card: CardData; name: string; onNotice: (text: string) => void }) {
  const { t } = useTranslation();
  const { locked, busy, toggle } = useLockAction(card, name, onNotice);
  const line = useLockLine(card.session_lock);
  return (
    <button
      type="button"
      className="tool tool-lock touch-target"
      aria-pressed={locked}
      aria-busy={busy}
      disabled={busy}
      title={line ? line.text : t("lock.hint", { name })}
      onClick={() => void toggle()}
    >
      <Icon name="lock" size={18} />
      <span className="label">{t("lock.lock")}</span>
    </button>
  );
}
