import { useEffect, useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { ApiError, RC_NAME_MAX, rcNameProblem, type ProjectDetail } from "../api";

// Claude Code's Remote Control (D-27; 002 research F-rc): its session can be given a name, which
// is its title on claude.ai and in the Claude app. Left empty, it is named after the session.

/** What the next launch of a member (null: the lead) gets for Remote Control by the settings
 * (D-27), or null while unknown: then no choice is offered and the settings decide. */
export function remoteDefaultOf(detail: ProjectDetail, member: string | null): boolean | null {
  const own = (Array.isArray(detail.members) ? detail.members : []).find((m) => m.name === member);
  const value = member === null ? detail.lead_remote_control_effective : own?.remote_control_effective;
  return typeof value === "boolean" ? value : null;
}

/** A launch's one-off choice: null follows the settings, true or false this launch only, and a
 * name turns it on with that title. */
function launchChoice(on: boolean | null, fallback: boolean | null, name: string): boolean | string | null {
  if ((on ?? fallback) && name.trim()) return name.trim();
  return on === null || on === fallback ? null : on;
}

export type LaunchRemoteControl = ReturnType<typeof useLaunchRemoteControl>;

/** Remote Control for one launch (start, resume, branch, related): what the settings give
 * (``given``), until the user changes it. Offered only while ``given`` is known and ``offered``. */
export function useLaunchRemoteControl(given: boolean | null, offered: boolean) {
  const [remote, setRemote] = useState<boolean | null>(null); // null: as the settings give
  const [name, setName] = useState(""); // its title on claude.ai and in the app; empty: its name
  const shown = offered && given !== null;
  // The name counts only while the choice is on (and shown): unticked, a name left behind is not sent.
  const on = shown && (remote ?? given);
  return {
    shown,
    on,
    checked: remote ?? given ?? false,
    // A value is sent only when it differs from what the settings give.
    toggle: (checked: boolean) => setRemote(checked === given ? null : checked),
    name,
    setName,
    /** A name the service would refuse stops the launch: the field says why. */
    blocked: on && !!name.trim() && rcNameProblem(name) !== null,
    choice: (): boolean | string | null => (offered ? launchChoice(remote, given, name) : null),
  };
}

/** "Reachable from the Claude app" for one launch, and its name while on (``session``: the
 * session's own name, the default title). */
export function RemoteControlChoice({ rc, session }: { rc: LaunchRemoteControl; session: string }) {
  const { t } = useTranslation();
  return (
    <>
      {rc.shown && (
        <label className="choice">
          <input type="checkbox" checked={rc.checked} onChange={(e) => rc.toggle(e.target.checked)} />
          <span>
            <strong>{t("new.remote_control")}</strong>
            <span className="choice-hint">{t("new.remote_control_hint")}</span>
          </span>
        </label>
      )}
      {rc.on && (
        <RemoteControlName
          value={rc.name}
          onChange={rc.setName}
          placeholder={session}
          hint={t("new.remote_control_name_hint", { name: session })}
        />
      )}
    </>
  );
}

/** The name field: under a launch's "Reachable from the Claude app" choice while it is on, and in
 * "Turn on Remote Control". Empty is allowed only where ``placeholder`` names the default. */
export function RemoteControlName({
  value,
  onChange,
  hint,
  placeholder,
}: {
  value: string;
  onChange: (name: string) => void;
  hint: string;
  placeholder?: string;
}) {
  const { t } = useTranslation();
  const id = useId();
  const problem = value.trim() || placeholder === undefined ? rcNameProblem(value) : null;
  return (
    <>
      <label className="field" htmlFor={id}>
        <span>{t("new.remote_control_name")}</span>
        <input
          id={id}
          type="text"
          dir="auto"
          value={value}
          placeholder={placeholder}
          aria-describedby={`${id}-hint`}
          aria-invalid={problem !== null}
          onChange={(e) => onChange(e.target.value)}
        />
      </label>
      {/* A polite status, never an alert on every keystroke; a refusal on submit is the alert. */}
      <p id={`${id}-hint`} className={problem ? "error" : "thread-record-note"} role="status">
        {problem ? t(`thread.remote_control.name_problem.${problem}`, { max: RC_NAME_MAX }) : hint}
      </p>
    </>
  );
}

/** "Turn on Remote Control": asks for its name first (default: the session's own, ``session``;
 * ``label`` is how the board names it in words). */
export function RemoteControlDialog({
  session,
  label,
  onTurnOn,
  onClose,
}: {
  session: string;
  label: string;
  onTurnOn: (name: string) => Promise<void>;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const dialog = useRef<HTMLDialogElement>(null);
  const title = useId();
  const [name, setName] = useState(session);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  useEffect(() => {
    const d = dialog.current;
    if (d && !d.open) d.showModal?.();
  }, []);
  const close = () => {
    dialog.current?.close?.();
    onClose();
  };
  const usable = rcNameProblem(name) === null;
  const submit = async () => {
    if (!usable) return;
    setBusy(true);
    setFailed(null);
    try {
      await onTurnOn(name.trim());
      close();
    } catch (err) {
      // Only a name the service refused stays here; anything else is said in the thread.
      if (err instanceof ApiError && err.code.startsWith("rc_name_")) {
        setFailed(t(`thread.remote_control.name_problem.${err.code}`, { max: RC_NAME_MAX }));
      } else {
        close();
      }
    } finally {
      setBusy(false);
    }
  };
  return (
    <dialog
      ref={dialog}
      className="sheet"
      aria-labelledby={title}
      onCancel={(e) => {
        e.preventDefault();
        close();
      }}
    >
      <form
        className="sheet-body"
        onSubmit={(e) => {
          e.preventDefault();
          void submit();
        }}
      >
        <h2 id={title} className="sheet-title">
          {t("thread.remote_control.dialog_title")}
        </h2>
        <p className="choice-hint">{t("thread.remote_control.turn_on_hint", { name: label })}</p>
        <RemoteControlName value={name} onChange={setName} hint={t("thread.remote_control.name_hint", { max: RC_NAME_MAX })} />
        {failed && (
          <p className="error" role="alert">
            {failed}
          </p>
        )}
        <div className="action-buttons sheet-buttons">
          <button type="submit" className="button button-primary" disabled={busy || !usable}>
            {t("thread.remote_control.confirm")}
          </button>
          <button type="button" className="button" onClick={close}>
            {t("action.cancel")}
          </button>
        </div>
      </form>
    </dialog>
  );
}
