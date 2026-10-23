import { useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { api, type TicketDetail } from "../api";
import { Ltr } from "../components/Ltr";
import { Modal } from "../components/Modal";
import { errorText } from "./ConversationList";
import { rosterOrder } from "./tickets";

// 011: what a conversation (ticket) itself offers, from its thread's ⋯: rename it (T028), close
// it, stopping its running threads after one confirmation that lists them, and reopen it, alone
// or resuming each agent's latest thread (T034, FR-040), and, for the owner, whether the Lead may
// bring agents in without asking (FR-014). That switch only lets the Lead start agents; it never
// changes a session's permission mode and never answers a prompt (FR-014a, Principle IV), so it
// shares no word and no badge with Claude Code's own modes.

export type TicketDialogKind = "rename" | "close" | "reopen" | "lead";

/** The ⋯ menu's entries for the conversation; each opens its dialog. */
export function TicketMenuItems({
  ticket,
  owner,
  onOpen,
}: {
  ticket: TicketDetail;
  owner: boolean;
  onOpen: (kind: TicketDialogKind) => void;
}) {
  const { t } = useTranslation();
  return (
    <>
      <p className="menu-note menu-ticket">
        <Ltr value={ticket.ref} />
      </p>
      <button type="button" className="menu-item" onClick={() => onOpen("rename")}>
        {t("ticket_menu.rename")}
      </button>
      {ticket.state === "open" ? (
        <button type="button" className="menu-item" onClick={() => onOpen("close")}>
          {t("ticket_menu.close")}
        </button>
      ) : (
        <button type="button" className="menu-item" onClick={() => onOpen("reopen")}>
          {t("ticket_menu.reopen_open")}
        </button>
      )}
      {owner && (
        <>
          <button type="button" className="menu-item" onClick={() => onOpen("lead")}>
            {t("lead_add.open")}
          </button>
          <p className="menu-note">{t(leadAddState(ticket))}</p>
        </>
      )}
      <hr className="menu-rule" />
    </>
  );
}

/** What the switch is now, and whether it follows the project. */
function leadAddState(ticket: Pick<TicketDetail, "lead_may_add" | "lead_may_add_effective">): string {
  const on = ticket.lead_may_add_effective;
  if (ticket.lead_may_add === null) return on ? "lead_add.state_project_on" : "lead_add.state_project_off";
  return on ? "lead_add.state_on" : "lead_add.state_off";
}

export function TicketDialog({ kind, ticket, onClose }: { kind: TicketDialogKind; ticket: TicketDetail; onClose: () => void }) {
  if (kind === "rename") return <RenameDialog ticket={ticket} onClose={onClose} />;
  if (kind === "close") return <CloseDialog ticket={ticket} onClose={onClose} />;
  if (kind === "reopen") return <ReopenDialog ticket={ticket} onClose={onClose} />;
  return <LeadAddDialog ticket={ticket} onClose={onClose} />;
}

function useAction() {
  const { t } = useTranslation();
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  const run = async (fn: () => Promise<void>) => {
    setBusy(true);
    setFailed(null);
    try {
      await fn();
    } catch (err) {
      setFailed(errorText(t, err));
    } finally {
      setBusy(false);
    }
  };
  return { busy, failed, run };
}

const TITLE_MAX = 200; // the service's limit (FR-034)

function RenameDialog({ ticket, onClose }: { ticket: TicketDetail; onClose: () => void }) {
  const { t } = useTranslation();
  const title = useId();
  const input = useId();
  const [value, setValue] = useState(ticket.title);
  const { busy, failed, run } = useAction();
  const save = () =>
    run(async () => {
      await api.tickets.rename(ticket.id, value.trim()); // every view follows the live ticket message
      onClose();
    });
  return (
    <Modal className="sheet" labelledBy={title} onClose={onClose}>
      <form
        className="sheet-body"
        onSubmit={(e) => {
          e.preventDefault();
          void save();
        }}
      >
        <h2 id={title} className="sheet-title">
          {t("ticket_menu.rename_title", { ref: ticket.ref })}
        </h2>
        <label className="field" htmlFor={input}>
          <span>{t("organise.title_label")}</span>
          <input
            id={input}
            className="input"
            dir="auto"
            value={value}
            maxLength={TITLE_MAX}
            autoFocus
            onChange={(e) => setValue(e.target.value)}
          />
        </label>
        <p className="choice-hint">{t("ticket_menu.rename_hint")}</p>
        {failed && (
          <p className="roster-result is-refused" role="alert">
            {failed}
          </p>
        )}
        <div className="action-buttons sheet-buttons">
          <button type="submit" className="button button-primary" disabled={busy || !value.trim()}>
            {t("organise.save")}
          </button>
          <button type="button" className="button" onClick={onClose}>
            {t("action.cancel")}
          </button>
        </div>
      </form>
    </Modal>
  );
}

function CloseDialog({ ticket, onClose }: { ticket: TicketDetail; onClose: () => void }) {
  const { t } = useTranslation();
  const title = useId();
  const { busy, failed, run } = useAction();
  const running = rosterOrder(ticket).filter((a) => a.state === "running" || a.state === "starting");
  return (
    <Modal className="sheet" labelledBy={title} onClose={onClose}>
      <div className="sheet-body">
        <h2 id={title} className="sheet-title">
          {t("ticket_menu.close_title", { ref: ticket.ref })}
        </h2>
        {running.length > 0 ? (
          <>
            <p>{t("ticket_menu.close_stops")}</p>
            <ul className="close-threads">
              {running.map((a) => (
                <li key={a.agent}>
                  <strong>{a.agent === "" ? t("room.lead") : <Ltr value={a.agent} />}</strong>
                  {a.thread_id && <Ltr value={a.thread_id} />}
                </li>
              ))}
            </ul>
          </>
        ) : (
          <p>{t("ticket_menu.close_none")}</p>
        )}
        <p className="choice-hint">{t("ticket_menu.close_hint")}</p>
        {failed && (
          <p className="roster-result is-refused" role="alert">
            {failed}
          </p>
        )}
        {busy && (
          <p className="thread-record-note" role="status">
            {t("conversation.busy")}
          </p>
        )}
        <div className="action-buttons sheet-buttons">
          <button
            type="button"
            className="button button-danger"
            disabled={busy}
            onClick={() =>
              void run(async () => {
                await api.tickets.close(ticket.id);
                onClose();
              })
            }
          >
            {t("ticket_menu.close_confirm")}
          </button>
          <button type="button" className="button" onClick={onClose}>
            {t("action.cancel")}
          </button>
        </div>
      </div>
    </Modal>
  );
}

const OUTCOME_KEYS: Record<string, string> = {
  resumed: "ticket_menu.outcome.resumed",
  running: "ticket_menu.outcome.running",
  not_resumable: "ticket_menu.outcome.not_resumable",
};

function ReopenDialog({ ticket, onClose }: { ticket: TicketDetail; onClose: () => void }) {
  const { t } = useTranslation();
  const title = useId();
  const { busy, failed, run } = useAction();
  const [outcomes, setOutcomes] = useState<{ agent: string; conversation: string; outcome: string }[] | null>(null);
  const reopen = (resume: boolean) =>
    run(async () => {
      const r = await api.tickets.reopen(ticket.id, resume);
      if (resume) setOutcomes(r.result.threads);
      else onClose();
    });
  return (
    <Modal className="sheet" labelledBy={title} onClose={onClose}>
      <div className="sheet-body">
        <h2 id={title} className="sheet-title">
          {t("ticket_menu.reopen_title", { ref: ticket.ref })}
        </h2>
        {outcomes ? (
          <>
            <ul className="reopen-outcomes" aria-label={t("ticket_menu.outcomes")}>
              {outcomes.map((o) => (
                <li key={o.conversation} data-outcome={o.outcome}>
                  <strong>{o.agent === "" ? t("room.lead") : <Ltr value={o.agent} />}</strong>
                  <span>{t(OUTCOME_KEYS[o.outcome] ?? `errors.${o.outcome}`, { defaultValue: t("errors.unknown_error") })}</span>
                </li>
              ))}
            </ul>
            {outcomes.length === 0 && <p>{t("ticket_menu.outcome.none")}</p>}
            <div className="action-buttons sheet-buttons">
              <button type="button" className="button button-primary" onClick={onClose}>
                {t("ticket_menu.done")}
              </button>
            </div>
          </>
        ) : (
          <>
            <p>{t("ticket_menu.reopen_hint")}</p>
            {failed && (
              <p className="roster-result is-refused" role="alert">
                {failed}
              </p>
            )}
            {busy && (
              <p className="thread-record-note" role="status">
                {t("conversation.busy")}
              </p>
            )}
            <div className="action-buttons sheet-buttons">
              <button type="button" className="button button-primary" disabled={busy} onClick={() => void reopen(false)}>
                {t("ticket_menu.reopen")}
              </button>
              <button type="button" className="button" disabled={busy} onClick={() => void reopen(true)}>
                {t("ticket_menu.reopen_resume")}
              </button>
              <button type="button" className="button" onClick={onClose}>
                {t("action.cancel")}
              </button>
            </div>
          </>
        )}
      </div>
    </Modal>
  );
}

function LeadAddDialog({ ticket, onClose }: { ticket: TicketDetail; onClose: () => void }) {
  const { t } = useTranslation();
  const title = useId();
  const { busy, failed, run } = useAction();
  const [value, setValue] = useState<boolean | null>(ticket.lead_may_add);
  const choices: { value: boolean | null; key: string }[] = [
    { value: null, key: "lead_add.follow" },
    { value: false, key: "lead_add.ask" },
    { value: true, key: "settings_project.lead_may_add" },
  ];
  return (
    <Modal className="sheet" labelledBy={title} onClose={onClose}>
      <form
        className="sheet-body"
        onSubmit={(e) => {
          e.preventDefault();
          void run(async () => {
            await api.tickets.setLeadMayAdd(ticket.id, value);
            onClose();
          });
        }}
      >
        <h2 id={title} className="sheet-title">
          {t("lead_add.title")}
        </h2>
        <p className="choice-hint">{t("lead_add.what")}</p>
        <fieldset className="choices">
          <legend className="visually-hidden">{t("lead_add.title")}</legend>
          {choices.map((c) => (
            <label key={String(c.value)} className="choice">
              <input type="radio" name="lead-add" checked={value === c.value} onChange={() => setValue(c.value)} />
              <span>
                <strong>{t(c.key)}</strong>
              </span>
            </label>
          ))}
        </fieldset>
        <p className="choice-hint">{t(leadAddState(ticket))}</p>
        {failed && (
          <p className="roster-result is-refused" role="alert">
            {failed}
          </p>
        )}
        <div className="action-buttons sheet-buttons">
          <button type="submit" className="button button-primary" disabled={busy}>
            {t("organise.save")}
          </button>
          <button type="button" className="button" onClick={onClose}>
            {t("action.cancel")}
          </button>
        </div>
      </form>
    </Modal>
  );
}
