import { useEffect, useRef, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { api, ApiError, type BusyLaunchChoice, type ConversationItem } from "../api";
import { CopyIsYours, shownState } from "../components/ConversationState";
import { threadOf } from "./ConversationList";
import { RemoteControlChoice, remoteDefaultOf, useLaunchRemoteControl } from "./RemoteControl";
import { BusyChoiceDialog, busyOf, type Busy } from "./AgentChoice";
import { navigate, recordHref, threadHref, ticketHref } from "./router";

// Resume, branch, start a related conversation, stop (002 US2, FR-010 to FR-016). Every action
// goes through the service, which refuses with a code; every code is catalogue text. Stopping
// asks first. A refusal because another conversation holds the folder offers to open that
// conversation, or to stop it (after confirming) and try again. Nothing here says "Running"
// itself: after an action the board goes where the service's answer points.

type T = (key: string, options?: Record<string, unknown>) => string;

/** The words for a resumable signal: a candidate ("can probably be resumed"), never a promise. */
export function resumableText(t: T, r: ConversationItem["resumable"]): string | null {
  if (r === null) return null;
  if (r.value === "available") return t("conversation.resumable.available");
  if (r.value === "unknown") return t("conversation.resumable.unknown");
  return t(`conversation.resumable.no_${r.reason ?? ""}`, { defaultValue: t("conversation.resumable.no") });
}

/** Any refusal from a start, resume, branch, related or stop, as catalogue text. */
export function refusalText(t: T, err: unknown): string {
  if (!(err instanceof ApiError)) return t("errors.unknown_error");
  if (err.code === "not_resumable") {
    const reason = typeof err.params.reason === "string" ? err.params.reason : "";
    return t(`conversation.resumable.no_${reason}`, { defaultValue: t("conversation.resumable.no") });
  }
  if (err.code === "unsupported")
    return t("errors.unsupported", { capability: String(err.params.capability ?? "") });
  const holder = holderName(err);
  if (holder) return t("errors.folder_held_by", { title: holder });
  return t(`errors.${err.code}`, { defaultValue: t("errors.unknown_error") });
}

/** The conversation holding a folder, as a refusal names it: its title, else a short id (the CLI's
 * shortest form), else nothing. Data from the service, never invented. */
const SHORT_ID = 8;
function holderName(err: ApiError): string | null {
  if (err.code !== "folder_held") return null;
  const { title, conversation } = err.params;
  if (typeof title === "string" && title.trim()) return title;
  return typeof conversation === "string" && conversation ? conversation.slice(0, SHORT_ID) : null;
}

/** A held folder's refusal with its holder to open or stop: the only way on while it is shown. */
export function isHeld(err: unknown): boolean {
  return err instanceof ApiError && err.code === "folder_held" && typeof err.params.conversation === "string";
}

/** Conversations this board just started or resumed and is sending to their record while
 * starting. The record view that opens next takes the id at once (Conversation), and follows the
 * session to its live thread only from there: after Back, or once the start is seen to fail, it
 * is forgotten, so a later visit to that record stays on it. */
export const followWhenRunning = new Set<string>();

/** Where a conversation the service answered with is shown: the live thread only when it says
 * running. Pure: for links that may never be followed. */
export function whereShown(c: ConversationItem): string {
  // 011: inside its conversation, by its thread's reference, once it has one.
  if (c.running) return c.ref ? ticketHref(c.project, c.ref) : threadHref(c.project, threadOf(c));
  return recordHref(c.id);
}

/** Going there now: a conversation still starting is followed from its record (see above). */
export function destination(c: ConversationItem): string {
  if (!c.running && c.starting) followWhenRunning.add(c.id);
  return whereShown(c);
}

/** Ask before doing something that ends a session. Focus goes to the question's first button. */
export function Confirm({
  text,
  confirmLabel,
  onConfirm,
  onCancel,
  children,
}: {
  text: string;
  confirmLabel: string;
  onConfirm: () => void;
  onCancel: () => void;
  children?: ReactNode; // more to know before confirming
}) {
  const { t } = useTranslation();
  const first = useRef<HTMLButtonElement>(null);
  useEffect(() => first.current?.focus(), []);
  return (
    <div className="confirm" role="group" aria-label={text}>
      <p className="confirm-text">{text}</p>
      {children}
      <div className="action-buttons">
        <button ref={first} type="button" className="button button-danger" onClick={onConfirm}>
          {confirmLabel}
        </button>
        <button type="button" className="button" onClick={onCancel}>
          {t("action.cancel")}
        </button>
      </div>
    </div>
  );
}

/** A refused action, said plainly; a held folder offers its way out. */
export function Refusal({
  error,
  retry,
  choose,
  onCancel,
}: {
  error: unknown;
  retry: () => Promise<void>;
  /** 011: the same launch again with the user's answer to a busy agent (the service switches). */
  choose?: (choice: "switch" | "alongside") => Promise<void>;
  /** In a dialog whose own buttons give way to this notice: its one way to back out. */
  onCancel?: () => void;
}) {
  const { t } = useTranslation();
  const [confirming, setConfirming] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  const holder = error instanceof ApiError && isHeld(error) ? String(error.params.conversation) : null;
  // 011 FR-020: an agent busy in another conversation (or a full folder naming its holders):
  // switch it here (its threads there stop, records kept) or run it alongside.
  const busy = busyOf(error);
  const stopHolderAndRetry = async () => {
    if (!holder) return;
    setConfirming(false);
    try {
      await api.conversationAction(holder, "stop");
    } catch (err) {
      // Already stopped is what we wanted; anything else is said, and nothing is retried.
      if (!(err instanceof ApiError && err.code === "not_running")) {
        setFailed(refusalText(t, err));
        return;
      }
    }
    await retry();
  };
  if (busy) return <BusyRefusal busy={busy} choose={choose} onCancel={onCancel} />;
  return (
    <div className="action-card action-failed refusal" role="alert">
      <p className="action-title">{refusalText(t, error)}</p>
      {failed && <p className="action-body">{failed}</p>}
      {holder &&
        (confirming ? (
          <Confirm
            text={t("conversation.confirm_stop_holder")}
            confirmLabel={t("conversation.stop_holder_confirm")}
            onConfirm={() => void stopHolderAndRetry()}
            onCancel={() => setConfirming(false)}
          />
        ) : (
          <div className="action-buttons">
            <a className="button" href={recordHref(holder)}>
              {t("conversation.open_holder")}
            </a>
            <button type="button" className="button" onClick={() => setConfirming(true)}>
              {t("conversation.stop_holder")}
            </button>
            {onCancel && (
              <button type="button" className="button" onClick={onCancel}>
                {t("action.cancel")}
              </button>
            )}
          </div>
        ))}
    </div>
  );
}

/** 011 FR-020: the refusal says who holds the agent; the choice itself is a dialog (it opens at
 *  once, and again from here), so running alongside is confirmed in its own dialog too. */
function BusyRefusal({
  busy,
  choose,
  onCancel,
}: {
  busy: Busy;
  choose?: (choice: "switch" | "alongside") => Promise<void>;
  onCancel?: () => void;
}) {
  const { t, i18n } = useTranslation();
  const [open, setOpen] = useState(true);
  const name = busy.agent === "" ? t("room.lead") : busy.agent;
  const refs = new Intl.ListFormat(i18n.language, { type: "conjunction" }).format(
    busy.holders.map((h) => h.ref ?? h.title ?? "").filter(Boolean),
  );
  return (
    <div className="action-card action-failed refusal" role="alert">
      <p className="action-title">{t(`choice.${busy.code}`, { name, refs })}</p>
      <div className="action-buttons">
        {choose && (
          <button type="button" className="button button-primary" onClick={() => setOpen(true)}>
            {t("choice.choose")}
          </button>
        )}
        {onCancel && (
          <button type="button" className="button" onClick={onCancel}>
            {t("action.cancel")}
          </button>
        )}
      </div>
      {open && choose && <BusyChoiceDialog busy={busy} onChoose={choose} onClose={() => setOpen(false)} />}
    </div>
  );
}

/** One launch-type action at a time: busy while it runs, its refusal kept to show. */
export function useLaunch() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<{
    err: unknown;
    retry: () => Promise<void>;
    choose: (choice: "switch" | "alongside") => Promise<void>;
  } | null>(null);
  // fn gets the user's answer to a busy agent (011), when there was one: switch or alongside.
  const run = async <R,>(fn: (choice?: BusyLaunchChoice) => Promise<R>, done: (r: R) => void): Promise<void> => {
    setBusy(true);
    setError(null);
    try {
      done(await fn());
    } catch (err) {
      setError({ err, retry: () => run(fn, done), choose: (choice) => run(() => fn(choice), done) });
    } finally {
      setBusy(false);
    }
  };
  return { busy, error, run, clear: () => setError(null) };
}

/** What the next launch of this conversation's member (or the lead) gets for Remote Control by
 * the settings (D-27), or null while unknown: then no choice is offered and the settings decide. */
function useRemoteDefault(project: string, member: string | null, wanted: boolean): boolean | null {
  const [given, setGiven] = useState<boolean | null>(null);
  useEffect(() => {
    if (!wanted) return;
    let live = true;
    api.project(project).then(
      (r) => live && setGiven(remoteDefaultOf(r, member)),
      () => live && setGiven(null),
    );
    return () => {
      live = false;
    };
  }, [project, member, wanted]);
  return given;
}

/** The actions a conversation offers, by its observed state (never assumed). */
export function ConversationActions({
  conversation,
  onChanged,
}: {
  conversation: ConversationItem;
  onChanged: (c: ConversationItem) => void;
}) {
  const { t } = useTranslation();
  const { busy, error, run } = useLaunch();
  const [confirmStop, setConfirmStop] = useState(false);
  const state = shownState(conversation);
  const r = conversation.resumable;
  const stopped = state === "stopped" || state === "not_live";
  // Only a probable candidate gets a plain Resume; "unknown" needs the user's explicit choice.
  const canResume = stopped && r?.value === "available";
  const unknown = stopped && r?.value === "unknown";
  const [confirmUnknown, setConfirmUnknown] = useState(false);
  // Resume keeps this conversation; branch and related answer with the new one. Either way the
  // board goes where the answer points: its record while starting, the live thread once running.
  // Resuming, branching or a related conversation is a new launch: Remote Control may be chosen
  // for it alone, starting from what the settings give (D-27).
  const launching = stopped || state === "archived";
  const remoteDefault = useRemoteDefault(conversation.project, conversation.member, launching);
  const rc = useLaunchRemoteControl(remoteDefault, launching);
  const act = (action: "resume" | "branch" | "related", anyway = false) => {
    if (rc.blocked) return; // the field says why
    void run(
      (choice: BusyLaunchChoice = null) => api.conversationAction(conversation.id, action, anyway, rc.choice(), choice),
      (res) => {
        if (res.conversation.id === conversation.id) onChanged(res.conversation);
        navigate(destination(res.conversation));
      },
    );
  };
  const resumable = stopped || state === "archived" ? resumableText(t, r) : null;

  return (
    <div className="conversation-actions">
      {resumable && <p className="thread-record-note conversation-resumable">{resumable}</p>}
      {confirmUnknown ? (
        <Confirm
          text={t("conversation.confirm_resume_unknown")}
          confirmLabel={t("conversation.resume_anyway_confirm")}
          onCancel={() => setConfirmUnknown(false)}
          onConfirm={() => {
            setConfirmUnknown(false);
            act("resume", true);
          }}
        />
      ) : confirmStop ? (
        <Confirm
          text={t("conversation.confirm_stop")}
          confirmLabel={t("conversation.stop")}
          onCancel={() => setConfirmStop(false)}
          onConfirm={() => {
            setConfirmStop(false);
            void run(() => api.conversationAction(conversation.id, "stop"), (res) => onChanged(res.conversation));
          }}
        >
          <CopyIsYours conversation={conversation} />
        </Confirm>
      ) : (
        <>
          <RemoteControlChoice rc={rc} session={conversation.member ?? "lead"} />
          <div className="action-buttons">
            {(state === "running" || state === "starting") && (
              <button type="button" className="button button-danger" disabled={busy} onClick={() => setConfirmStop(true)}>
                {t("conversation.stop")}
              </button>
            )}
            {canResume && (
              <>
                <button type="button" className="button button-primary" disabled={busy} onClick={() => act("resume")}>
                  {t("conversation.resume")}
                </button>
                <button type="button" className="button" disabled={busy} onClick={() => act("branch")}>
                  {t("conversation.branch")}
                </button>
              </>
            )}
            {(stopped || state === "archived") && !canResume && (
              <button type="button" className="button button-primary" disabled={busy} onClick={() => act("related")}>
                {t("conversation.related")}
              </button>
            )}
            {unknown && (
              <button type="button" className="button" disabled={busy} onClick={() => setConfirmUnknown(true)}>
                {t("conversation.resume_anyway")}
              </button>
            )}
          </div>
        </>
      )}
      {busy && (
        <p className="thread-record-note" role="status">
          {t("conversation.busy")}
        </p>
      )}
      {error && <Refusal error={error.err} retry={error.retry} choose={error.choose} />}
    </div>
  );
}
