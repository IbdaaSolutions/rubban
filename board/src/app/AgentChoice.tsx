import { useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { ApiError, type TicketHolder, type WriteState } from "../api";
import { Icon } from "../components/Icon";
import { Ltr } from "../components/Ltr";
import { Modal } from "../components/Modal";
import { errorText } from "./ConversationList";
import { useOpenTickets } from "./LeftPane";
import { useLive } from "./live";
import { aboutKey } from "./tickets";

// 011 FR-020, FR-020a: an agent asked for here already runs in another conversation, or its
// folder already holds as many running threads as the project allows. The user chooses, on
// purpose: switch (its threads elsewhere stop, their records kept, then it starts here) or run
// alongside (another thread in the same folder, with the shared-folder warning). A full folder
// offers only switch. Nothing starts until one is pressed.

export interface Busy {
  code: "busy_elsewhere" | "folder_held";
  agent: string; // "" = the lead
  holders: TicketHolder[];
}

/** The busy agent or full folder a refusal names; null for any other refusal (or a folder
 *  refusal without holders, as from before conversations, which has its own way out). */
export function busyOf(err: unknown, agent?: string): Busy | null {
  if (!(err instanceof ApiError) || (err.code !== "busy_elsewhere" && err.code !== "folder_held")) return null;
  const holders = Array.isArray(err.params.holders) ? (err.params.holders as TicketHolder[]) : [];
  if (holders.length === 0) return null;
  const who = typeof err.params.member === "string" ? err.params.member : (agent ?? "");
  return { code: err.code, agent: who, holders };
}

/** The choice itself, in place (a refusal in a dialog) or inside its own dialog (below). */
export function BusyChoice({
  busy,
  onSwitch,
  onAlongside,
  onCancel,
  labelledBy,
}: {
  busy: Busy;
  onSwitch: () => Promise<void>;
  /** Absent where running alongside is not possible (a full folder). */
  onAlongside?: () => Promise<void>;
  onCancel?: () => void;
  labelledBy?: string;
}) {
  const { t, i18n } = useTranslation();
  const [working, setWorking] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  const [confirming, setConfirming] = useState(false); // alongside: asked once more, in a dialog
  const name = busy.agent === "" ? t("room.lead") : busy.agent;
  const refs = new Intl.ListFormat(i18n.language, { type: "conjunction" }).format(
    busy.holders.map((h) => h.ref ?? h.title ?? "").filter(Boolean),
  );
  const alongside = busy.code === "busy_elsewhere" ? onAlongside : undefined;
  const go = async (fn: () => Promise<void>) => {
    setWorking(true);
    setFailed(null);
    try {
      await fn();
    } catch (err) {
      setFailed(errorText(t, err, ["roster.add_refused", "errors"], { name }));
    } finally {
      setWorking(false);
    }
  };
  return (
    <div className="action-card action-waiting busy-choice" role="group" aria-labelledby={labelledBy}>
      <p className="action-title">
        <Icon name="flag" size={16} />
        <span>{t(`choice.${busy.code}`, { name, refs })}</span>
      </p>
      <ul className="busy-holders" aria-label={t(aboutKey("choice.holders", busy.agent))}>
        {busy.holders.map((h) => (
          <li key={h.conversation}>
            {h.ref && (
              <span className="ticket-ref">
                <Ltr value={h.ref} />
              </span>
            )}
            {h.title && <span dir="auto">{h.title}</span>}
          </li>
        ))}
      </ul>
      <div className="busy-options">
        <div className="busy-option">
          <button type="button" className="button button-primary" disabled={working} onClick={() => void go(onSwitch)}>
            {t("choice.switch")}
          </button>
          <p className="choice-hint">{t("choice.switch_hint", { name })}</p>
        </div>
        {alongside && (
          <div className="busy-option">
            <button type="button" className="button" disabled={working} onClick={() => setConfirming(true)}>
              {t("choice.alongside")}
            </button>
            <p className="choice-hint">{t("choice.alongside_hint", { name })}</p>
          </div>
        )}
      </div>
      {onCancel && (
        <div className="action-buttons">
          <button type="button" className="button" disabled={working} onClick={onCancel}>
            {t("action.cancel")}
          </button>
        </div>
      )}
      {working && (
        <p className="thread-record-note" role="status">
          {t("conversation.busy")}
        </p>
      )}
      {failed && (
        <p className="roster-result is-refused" role="alert">
          {failed}
        </p>
      )}
      {confirming && alongside && (
        <SharedStartConfirm
          name={name}
          holders={busy.holders}
          onCancel={() => setConfirming(false)}
          onConfirm={() => {
            setConfirming(false);
            void go(alongside);
          }}
        />
      )}
    </div>
  );
}

/** Whether a running thread may change files, as Rubban last observed it in its folder's warning
 *  (any open conversation's); null where nothing was observed (said as not known). */
function useWriteStates(): (conversation: string) => WriteState | null {
  const { project } = useLive();
  const { items } = useOpenTickets(project);
  return (conversation) => {
    for (const c of items ?? [])
      for (const a of c.roster)
        for (const o of a.shared_folder?.others ?? []) if (o.conversation === conversation) return o.write_state;
    return null;
  };
}

const WRITE_KEYS: Record<WriteState, string> = {
  read_only: "shared.write.read_only",
  changing_now: "shared.write.changing_now",
  may_change: "shared.write.may_change",
  unknown: "shared.write.unknown",
};

/** 011 FR-023: before a thread starts in a folder where others already run, the user sees them
 *  (reference, title, whether each may change files) and confirms; nothing starts otherwise. */
export function SharedStartConfirm({
  name,
  holders,
  onConfirm,
  onCancel,
}: {
  name: string;
  holders: readonly TicketHolder[];
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const { t } = useTranslation();
  const title = useId();
  const writeOf = useWriteStates();
  return (
    <Modal className="sheet shared-start" labelledBy={title} onClose={onCancel}>
      <div className="sheet-body">
        <h2 id={title} className="sheet-title">
          {t("shared_start.title", { name })}
        </h2>
        <p className="shared-full is-caution shared-title">
          <Icon name="flag" size={16} />
          <span>{t("shared_start.body")}</span>
        </p>
        <ul className="busy-holders" aria-label={t("choice.holders")}>
          {holders.map((h) => (
            <li key={h.conversation}>
              {h.ref && (
                <span className="ticket-ref">
                  <Ltr value={h.ref} />
                </span>
              )}
              {h.title && <span dir="auto">{h.title}</span>}
              <span className="shared-write">{t(WRITE_KEYS[writeOf(h.conversation) ?? "unknown"])}</span>
            </li>
          ))}
        </ul>
        <div className="action-buttons sheet-buttons">
          {/* Cancel first: the dialog opens on it (the first control), so Enter starts nothing. */}
          <button type="button" className="button shared-start-cancel" onClick={onCancel}>
            {t("action.cancel")}
          </button>
          <button type="button" className="button button-primary" onClick={onConfirm}>
            {t("shared_start.confirm")}
          </button>
        </div>
      </div>
    </Modal>
  );
}

/** The choice as its own dialog (adding from the roster, a mention in the message box). */
export function BusyChoiceDialog({
  busy,
  onChoose,
  onClose,
}: {
  busy: Busy;
  /** Called with the user's choice; the dialog closes once it succeeds. */
  onChoose: (choice: "switch" | "alongside") => Promise<void>;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const title = useId();
  const name = busy.agent === "" ? t("room.lead") : busy.agent;
  const pick = (choice: "switch" | "alongside") => async () => {
    await onChoose(choice);
    onClose();
  };
  return (
    <Modal className="sheet busy-dialog" labelledBy={title} onClose={onClose}>
      <div className="sheet-body">
        <h2 id={title} className="sheet-title">
          {t(aboutKey("choice.title", busy.agent), { name })}
        </h2>
        <BusyChoice busy={busy} labelledBy={title} onSwitch={pick("switch")} onAlongside={pick("alongside")} onCancel={onClose} />
      </div>
    </Modal>
  );
}
