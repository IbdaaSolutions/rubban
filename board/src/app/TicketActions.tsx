import { useEffect, useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { api, ApiError, CLOSE_OUTCOMES, type CloseOutcome, type OutcomeBody, type TicketDetail, type TicketItem, type TicketLink } from "../api";
import { Ltr } from "../components/Ltr";
import { Modal } from "../components/Modal";
import { useTicker } from "../components/ticker";
import { relativeAge } from "../components/time";
import { errorText } from "./ConversationList";
import { useLive } from "./live";
import { TicketRefLink } from "./TicketLine";
import { outcomeKey, outcomeSourceKey, parseRef, rosterOrder } from "./tickets";

// 011: what a conversation (ticket) itself offers, from its thread's ⋯: rename it (T028), close
// it, stopping its running threads after one confirmation that lists them, and reopen it, alone
// or resuming each agent's latest thread (T034, FR-040), and, for the owner, whether the Lead may
// bring agents in without asking (FR-014). That switch only lets the Lead start agents; it never
// changes a session's permission mode and never answers a prompt (FR-014a, Principle IV), so it
// shares no word and no badge with Claude Code's own modes.
// 013: closing asks how it ended (Done, Dropped, Replaced by), with an optional note, filled in
// from the Lead's suggestion when the user chose "Close as suggested"; a closed or archived
// conversation's outcome can be changed from ⋯. A suggestion never closes anything by itself.

export type TicketDialogKind = "rename" | "close" | "close_suggested" | "outcome" | "reopen" | "lead";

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
        <>
          <button type="button" className="menu-item" onClick={() => onOpen("reopen")}>
            {t("ticket_menu.reopen_open")}
          </button>
          <button type="button" className="menu-item" onClick={() => onOpen("outcome")}>
            {t("outcome.change")}
          </button>
        </>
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
function leadAddState(ticket: Pick<TicketDetail, "lead_may_add_effective" | "lead_may_add_source">): string {
  const on = ticket.lead_may_add_effective;
  if (ticket.lead_may_add_source === "server") return on ? "lead_add.state_server_on" : "lead_add.state_server_off";
  if (ticket.lead_may_add_source === "project") return on ? "lead_add.state_project_on" : "lead_add.state_project_off";
  return on ? "lead_add.state_on" : "lead_add.state_off";
}

export function TicketDialog({ kind, ticket, onClose }: { kind: TicketDialogKind; ticket: TicketDetail; onClose: () => void }) {
  if (kind === "rename") return <RenameDialog ticket={ticket} onClose={onClose} />;
  if (kind === "close" || kind === "close_suggested")
    return <CloseDialog ticket={ticket} suggested={kind === "close_suggested"} onClose={onClose} />;
  if (kind === "outcome") return <OutcomeDialog ticket={ticket} onClose={onClose} />;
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

function CloseDialog({ ticket, suggested, onClose }: { ticket: TicketDetail; suggested: boolean; onClose: () => void }) {
  const { t } = useTranslation();
  const title = useId();
  const { busy, failed, run } = useAction();
  const fields = useOutcomeFields(ticket, suggested && ticket.suggestion ? ticket.suggestion : null);
  const running = rosterOrder(ticket).filter((a) => a.state === "running" || a.state === "starting");
  return (
    <Modal className="sheet" labelledBy={title} onClose={onClose}>
      <form
        className="sheet-body"
        onSubmit={(e) => {
          e.preventDefault();
          if (!fields.ready) return;
          void run(async () => {
            await api.tickets.close(ticket.id, { ...fields.body(), ...(fields.suggested ? { suggested: true } : {}) });
            onClose();
          });
        }}
      >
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
        <OutcomeFields fields={fields} />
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
          {/* FR-001: not confirmable until an outcome is chosen (and, for Replaced by, its conversation). */}
          <button
            type="submit"
            className="button button-danger"
            disabled={busy || !fields.ready}
            aria-describedby={fields.ready ? undefined : fields.hintId}
          >
            {t("ticket_menu.close_confirm")}
          </button>
          <button type="button" className="button" onClick={onClose}>
            {t("action.cancel")}
          </button>
        </div>
      </form>
    </Modal>
  );
}

/** 013 FR-005: how a closed or archived conversation ended, changed; kept in its history. */
function OutcomeDialog({ ticket, onClose }: { ticket: TicketDetail; onClose: () => void }) {
  const { t } = useTranslation();
  const title = useId();
  const { busy, failed, run } = useAction();
  const now = ticket.outcome ?? null;
  const fields = useOutcomeFields(ticket, null, now && { outcome: now.value, note: now.note, replaced_by: now.replaced_by });
  return (
    <Modal className="sheet" labelledBy={title} onClose={onClose}>
      <form
        className="sheet-body"
        onSubmit={(e) => {
          e.preventDefault();
          if (!fields.ready) return;
          void run(async () => {
            await api.tickets.setOutcome(ticket.id, fields.body());
            onClose();
          });
        }}
      >
        <h2 id={title} className="sheet-title">
          {t("outcome.change_title", { ref: ticket.ref })}
        </h2>
        <OutcomeFields fields={fields} />
        {failed && (
          <p className="roster-result is-refused" role="alert">
            {failed}
          </p>
        )}
        <div className="action-buttons sheet-buttons">
          <button
            type="submit"
            className="button button-primary"
            disabled={busy || !fields.ready}
            aria-describedby={fields.ready ? undefined : fields.hintId}
          >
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

const NOTE_MAX = 500; // the service's limit (FR-002)
const PICK_SHOWN = 6; // conversations offered at once for Replaced by

type Prefill = { outcome: string; note: string | null; replaced_by: TicketLink | null };

/** The outcome being chosen: nothing in advance unless a suggestion (or the current outcome, when
 *  changing it) fills it in. `suggested` holds while the Lead's suggestion is kept as it was. */
function useOutcomeFields(ticket: TicketDetail, suggestion: Prefill | null, current: Prefill | null = null) {
  const start = suggestion ?? current;
  const known = (CLOSE_OUTCOMES as readonly string[]).includes(start?.outcome ?? "") ? (start?.outcome as CloseOutcome) : null;
  const [outcome, setOutcome] = useState<CloseOutcome | null>(known);
  const [by, setBy] = useState<TicketLink | null>(known === "replaced" ? (start?.replaced_by ?? null) : null);
  const [note, setNote] = useState(start?.note ?? "");
  const hintId = useId(); // what to choose: also why Close (or Save) is off until then
  const ready = outcome !== null && (outcome !== "replaced" || by !== null) && note.length <= NOTE_MAX;
  const suggested =
    suggestion !== null && outcome === suggestion.outcome && (outcome !== "replaced" || by?.id === suggestion.replaced_by?.id);
  const body = (): OutcomeBody => ({
    outcome: outcome as CloseOutcome,
    ...(outcome === "replaced" && by ? { replaced_by: by.id } : {}),
    note: note.trim() ? note : null,
  });
  return { ticket, outcome, setOutcome, by, setBy, note, setNote, ready, suggested, body, hintId };
}

type Fields = ReturnType<typeof useOutcomeFields>;

/** "How did it end?": Done, Dropped, Replaced by (with its conversation), and a note. */
function OutcomeFields({ fields }: { fields: Fields }) {
  const { t } = useTranslation();
  const name = useId();
  const noteId = useId();
  const { outcome, setOutcome, note, setNote, suggested } = fields;
  return (
    <>
      <fieldset className="choices outcome-choices" role="radiogroup" aria-required="true" aria-describedby={fields.hintId}>
        <legend className="choices-legend">{t("outcome.question")}</legend>
        <p className="choice-hint" id={fields.hintId}>
          {t("outcome.required_hint")}
        </p>
        {suggested && <p className="outcome-suggested">{t("outcome.suggested_label")}</p>}
        {CLOSE_OUTCOMES.map((o) => (
          <label key={o} className="choice">
            <input type="radio" name={name} required checked={outcome === o} onChange={() => setOutcome(o)} />
            <span>
              <strong>{t(`outcome.choice.${o}`)}</strong>
              <span className="choice-hint">{t(`outcome.choice_hint.${o}`)}</span>
            </span>
          </label>
        ))}
      </fieldset>
      {outcome === "replaced" && <ReplacedByPicker fields={fields} />}
      <label className="field" htmlFor={noteId}>
        <span>{t("outcome.note_label")}</span>
        {/* FR-002: kept exactly as written, in its own direction. */}
        <textarea id={noteId} dir="auto" rows={3} maxLength={NOTE_MAX} value={note} onChange={(e) => setNote(e.target.value)} />
      </label>
    </>
  );
}

/** Replaced by: another conversation of this project, found by its reference or its title among
 *  the recent ones, or a typed reference the service resolves (FR-003). Never this one. */
function ReplacedByPicker({ fields }: { fields: Fields }) {
  const { t } = useTranslation();
  const id = useId();
  const { ticket, by, setBy } = fields;
  const [query, setQuery] = useState("");
  const [recent, setRecent] = useState<TicketItem[] | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const [finding, setFinding] = useState(false);
  const [noTitle, setNoTitle] = useState<ReadonlySet<string>>(new Set()); // resolved, title not read
  const lastFind = useRef(0); // only the latest find's answer is kept
  useEffect(() => {
    let gone = false;
    api.tickets.list(ticket.project, "all").then(
      (r) => !gone && setRecent(r.items),
      (err: unknown) => !gone && setFailed(errorText(t, err)),
    );
    return () => {
      gone = true;
    };
  }, [ticket.project, t]);
  const q = query.trim().toLowerCase();
  const others = (recent ?? []).filter((o) => o.id !== ticket.id);
  const matches = others.filter((o) => !q || o.ref.toLowerCase().includes(q) || o.title.toLowerCase().includes(q)).slice(0, PICK_SHOWN);
  // The chosen one stays offered while the list is narrowed to others.
  const shown = by && !matches.some((m) => m.id === by.id) ? [by, ...matches] : matches;
  const typed = parseRef(query) ? query.trim() : null;
  const find = async () => {
    if (!typed) return;
    const seq = ++lastFind.current;
    setFinding(true);
    setFailed(null);
    try {
      const r = await api.tickets.resolve(ticket.project, typed);
      if (seq !== lastFind.current) return;
      if (r.ticket === ticket.id) setFailed(t("errors.replaced_by_invalid"));
      else {
        // Its title as the service has it: one outside the list's first page is read; unread, the
        // reference alone is shown, never "Untitled".
        const listed = others.find((o) => o.id === r.ticket);
        const title = listed ? listed.title : await api.tickets.get(r.ticket).then((d) => d.title, () => null);
        if (seq !== lastFind.current) return;
        if (title === null) setNoTitle((old) => new Set(old).add(r.ticket));
        setBy({ id: r.ticket, ref: r.ref, title: title ?? "" });
      }
    } catch (err) {
      if (seq !== lastFind.current) return;
      setFailed(err instanceof ApiError && err.status === 404 ? t("roster.not_found", { ref: typed }) : errorText(t, err));
    } finally {
      if (seq === lastFind.current) setFinding(false);
    }
  };
  return (
    <div className="outcome-picker">
      <label className="field" htmlFor={id}>
        <span>{t("outcome.by_label")}</span>
        <input
          id={id}
          className="input"
          dir="auto"
          value={query}
          autoComplete="off"
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={(e) => {
            // Enter in the search never submits the dialog: it finds a typed reference, if any.
            if (e.key === "Enter") {
              e.preventDefault();
              if (typed) void find();
            }
          }}
        />
      </label>
      <p className="choice-hint">{t("outcome.by_hint")}</p>
      {typed && !shown.some((o) => o.ref.toLowerCase() === typed.toLowerCase()) && (
        <button type="button" className="button" disabled={finding} onClick={() => void find()}>
          {t("outcome.by_find")}
        </button>
      )}
      {recent === null && !failed && <p className="choice-hint">{t("board.loading")}</p>}
      {recent !== null && shown.length === 0 && <p className="choice-hint">{t("outcome.by_none")}</p>}
      {shown.length > 0 && (
        <fieldset className="choices">
          <legend className="visually-hidden">{t("outcome.by_label")}</legend>
          {shown.map((o) => (
            <label key={o.id} className="choice">
              <input type="radio" name={`${id}-by`} checked={by?.id === o.id} onChange={() => setBy({ id: o.id, ref: o.ref, title: o.title })} />
              <span>
                <strong>
                  <Ltr value={o.ref} />
                </strong>
                {!noTitle.has(o.id) && <span dir="auto">{o.title || t("history.untitled")}</span>}
              </span>
            </label>
          ))}
        </fieldset>
      )}
      {failed && (
        <p className="roster-result is-refused" role="alert">
          {failed}
        </p>
      )}
    </div>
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
              {/* Resuming is the usual way on; Reopen alone leaves each agent to resume from its thread. */}
              <button type="button" className="button button-primary" disabled={busy} onClick={() => void reopen(true)}>
                {t("ticket_menu.reopen_resume")}
              </button>
              <button type="button" className="button" disabled={busy} onClick={() => void reopen(false)}>
                {t("ticket_menu.reopen")}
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

/** 013 FR-011: the Lead's current suggestion, under the conversation's heading: what it suggests,
 *  its note as written, its age on the service clock, "Close as suggested" (the usual Close
 *  confirmation, filled in) and "Dismiss". Nothing closes or stops from here alone. */
export function SuggestionBar({ ticket, onClose }: { ticket: TicketDetail; onClose: () => void }) {
  const { t, i18n } = useTranslation();
  const { serviceNow } = useLive();
  useTicker(60_000);
  const { busy, failed, run } = useAction();
  const s = ticket.suggestion;
  if (!s || ticket.state !== "open") return null;
  const age = relativeAge(Math.max(0, (serviceNow().getTime() - new Date(s.at).getTime()) / 1000), i18n.language);
  return (
    <section className="thread-notice notice-block suggestion-bar" aria-label={t("outcome.suggestion_label")}>
      <p className="suggestion-what">
        {/* Replaced is said once, by the link ("Replaced by HA-9"), not also as the outcome word. */}
        <strong>{t("outcome.suggests", { outcome: s.outcome === "replaced" ? "" : t(...outcomeKey({ value: s.outcome })) })}</strong>
        {s.outcome === "replaced" && <TicketRefLink project={ticket.project} link={s.replaced_by} keyName="outcome.replaced_by" />}
        <time className="suggestion-age" dateTime={s.at}>
          {age}
        </time>
      </p>
      {s.note && (
        <p className="suggestion-note" dir="auto">
          {s.note}
        </p>
      )}
      {failed && (
        <p className="roster-result is-refused" role="alert">
          {failed}
        </p>
      )}
      <div className="action-buttons">
        <button type="button" className="button button-primary" disabled={busy} onClick={onClose}>
          {t("outcome.close_as_suggested")}
        </button>
        <button
          type="button"
          className="button"
          disabled={busy}
          onClick={() =>
            void run(async () => {
              await api.tickets.dismissSuggestion(ticket.id); // the live ticket message drops the bar
            })
          }
        >
          {t("outcome.dismiss")}
        </button>
      </div>
    </section>
  );
}

/** 013 FR-002, Constitution V: where a closed conversation's outcome (in its heading) came from
 *  and when, and its note as written (plain, in its own direction). */
export function OutcomeNote({ ticket }: { ticket: TicketDetail }) {
  const { t, i18n } = useTranslation();
  const { serviceNow } = useLive();
  useTicker(60_000);
  const o = ticket.outcome;
  if (!o || ticket.state === "open") return null;
  const age = o.at ? relativeAge(Math.max(0, (serviceNow().getTime() - new Date(o.at).getTime()) / 1000), i18n.language) : null;
  return (
    <div className="thread-record-note outcome-note">
      <p className="outcome-source">
        <span>{t(outcomeSourceKey(o))}</span>
        {age && o.at && <time dateTime={o.at}>{age}</time>}
      </p>
      {o.note && (
        <p className="outcome-note-text" dir="auto">
          {o.note}
        </p>
      )}
    </div>
  );
}
