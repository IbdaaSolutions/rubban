import { useEffect, useRef, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { api, ApiError, type ConversationItem } from "../api";
import { CopyIsYours, shownState } from "../components/ConversationState";
import { threadOf } from "./ConversationList";
import { launchChoice, nameUsable, RemoteControlName } from "./RemoteControl";
import { threadHref } from "./router";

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
  if (c.running) return threadHref(c.project, threadOf(c));
  return `#/c/${encodeURIComponent(c.id)}`;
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
  onCancel,
}: {
  error: unknown;
  retry: () => Promise<void>;
  /** In a dialog whose own buttons give way to this notice: its one way to back out. */
  onCancel?: () => void;
}) {
  const { t } = useTranslation();
  const [confirming, setConfirming] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  const holder = error instanceof ApiError && isHeld(error) ? String(error.params.conversation) : null;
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
            <a className="button" href={`#/c/${encodeURIComponent(holder)}`}>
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

/** One launch-type action at a time: busy while it runs, its refusal kept to show. */
export function useLaunch() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<{ err: unknown; retry: () => Promise<void> } | null>(null);
  const run = async <R,>(fn: () => Promise<R>, done: (r: R) => void): Promise<void> => {
    setBusy(true);
    setError(null);
    try {
      done(await fn());
    } catch (err) {
      setError({ err, retry: () => run(fn, done) });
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
      (r) => {
        const own = (Array.isArray(r.members) ? r.members : []).find((m) => m.name === member);
        const value = member === null ? r.lead_remote_control_effective : own?.remote_control_effective;
        if (live) setGiven(typeof value === "boolean" ? value : null);
      },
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
  const [remote, setRemote] = useState<boolean | null>(null);
  const [rcName, setRcName] = useState(""); // its title on claude.ai and in the app; empty: its name
  const session = conversation.member ?? "lead";
  // The name counts only while the choice is on (and shown): unticked, a name left behind is not sent.
  const remoteOn = launching && remoteDefault !== null && (remote ?? remoteDefault);
  const act = (action: "resume" | "branch" | "related", anyway = false) => {
    if (remoteOn && !nameUsable(rcName)) return; // the field says why
    void run(
      () => api.conversationAction(conversation.id, action, anyway, launchChoice(remote, remoteDefault, rcName)),
      (res) => {
        if (res.conversation.id === conversation.id) onChanged(res.conversation);
        window.location.hash = destination(res.conversation);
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
          {launching && remoteDefault !== null && (
            <label className="choice">
              <input
                type="checkbox"
                checked={remote ?? remoteDefault}
                onChange={(e) => setRemote(e.target.checked === remoteDefault ? null : e.target.checked)}
              />
              <span>
                <strong>{t("new.remote_control")}</strong>
                <span className="choice-hint">{t("new.remote_control_hint")}</span>
              </span>
            </label>
          )}
          {remoteOn && (
            <RemoteControlName
              value={rcName}
              onChange={setRcName}
              placeholder={session}
              hint={t("new.remote_control_name_hint", { name: session })}
            />
          )}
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
      {error && <Refusal error={error.err} retry={error.retry} />}
    </div>
  );
}
