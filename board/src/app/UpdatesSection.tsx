import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { api, ApiError, type UpdateChannel, type UpdateSettingsChange, type UpdatesView, type UpdateWhenFound } from "../api";
import { Ltr, slot, withIslands } from "../components/Ltr";
import { relativeAge } from "../components/time";
import { useLive } from "./live";
import { ReleaseNotes } from "./ReleaseNotes";
import { progressOf, shownOffer, useUpdates, type UpdateProgress } from "./updates";
import { setupErrorText } from "./setupErrors";

// Server settings → Updates (017 US2, US3; contracts/updates-api.md). The desktop app checks and
// installs; this section shows what it last wrote, with when, and changes the settings it reads.
// From the release host: version strings, the notes link (the project's own release pages) and,
// since 018, the release's notes, shown only in the ReleaseNotes overlay through the board's safe
// Markdown renderer. Without change rights everything is shown,
// nothing can be changed. The anchor `#updates` is where the update notice and the menu send you.

const POLL_MS = 3000; // as Server settings
export const UPDATES_ANCHOR = "updates";
const WHEN_FOUND: readonly UpdateWhenFound[] = ["notify", "download", "install_next_start"];
const CHANNELS: readonly UpdateChannel[] = ["stable", "prerelease"];
// Commands: never translated, shown left to right.
const CLONE_COMMAND = "uv tool install --reinstall .";
const debCommand = (file: string) => `sudo apt install ./${file}`;

type T = (key: string, options?: Record<string, unknown>) => string;

/** A refusal in the reader's words: the updates routes' own codes, else the board's general ones. */
function errorText(t: T, err: unknown): string {
  const general = setupErrorText(t, err);
  return err instanceof ApiError ? t(`updates.error.${err.code}`, { defaultValue: general }) : general;
}

/** 018 US1: how far the desktop app has got, as a bar (no value while the step has no percent)
 *  and the sizes. The step is announced by the caller's status region, never the percent: it
 *  changes too often for that. */
function UpdateProgressView({ progress }: { progress: UpdateProgress }) {
  const { t, i18n } = useTranslation();
  const mb = new Intl.NumberFormat(i18n.language, { style: "unit", unit: "megabyte", maximumFractionDigits: 1 });
  const pct = new Intl.NumberFormat(i18n.language, { style: "percent", maximumFractionDigits: 0 });
  const { done, total, percent } = progress;
  const islands = {
    done: done === null ? null : <Ltr value={mb.format(done / 1e6)} />,
    total: total ? <Ltr value={mb.format(total / 1e6)} /> : null,
    percent: percent === null ? null : <Ltr value={pct.format(percent / 100)} />,
  };
  // One catalogue sentence per case (XI), each value its own left-to-right island.
  let line: ReactNode = null;
  // A percent exists exactly when both sizes do (progressOf).
  if (percent !== null) line = withIslands(t("updates.progress_line", { done: slot("done"), total: slot("total"), percent: slot("percent") }), islands);
  else if (done !== null) line = islands.done;
  return (
    <div className="update-progress">
      {percent === null ? (
        <progress className="update-progress-bar" aria-label={t("updates.progress_label")} />
      ) : (
        <progress className="update-progress-bar" max={100} value={percent} aria-label={t("updates.progress_label")} />
      )}
      {line && <p className="thread-record-note">{line}</p>}
    </div>
  );
}

const island = (value: string, className = "path") => (
  <span className={className}>
    <Ltr value={value} />
  </span>
);

const command = (value: string) => (
  <code className="command-island" dir="ltr">
    <Ltr value={value} />
  </code>
);

export function UpdatesSection() {
  const { t, i18n } = useTranslation();
  const id = useId();
  const ref = useRef<HTMLElement>(null);
  const { view, readAt, checkedAt, failed, show } = useUpdates(POLL_MS);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [confirming, setConfirming] = useState(false);
  const loaded = view !== null;

  // Sent here by the notice or the menu: brought into view once there is something to show.
  useEffect(() => {
    if (loaded && window.location.hash === `#${UPDATES_ANCHOR}`) ref.current?.scrollIntoView({ block: "start" });
  }, [loaded]);

  const run = async (fn: () => Promise<UpdatesView>) => {
    if (busy) return false; // one change at a time; the controls stay focusable meanwhile
    setBusy(true);
    setError(null);
    try {
      show(await fn());
      return true;
    } catch (err) {
      setError(errorText(t, err));
      return false;
    } finally {
      setBusy(false);
    }
  };
  const change = (c: UpdateSettingsChange) => void run(() => api.setUpdateSettings(c));

  const age = readAt === null || checkedAt === null ? null : relativeAge(Math.max(0, (checkedAt - readAt) / 1000), i18n.language);

  return (
    <section ref={ref} id={UPDATES_ANCHOR} tabIndex={-1} className="settings-section server-section" aria-labelledby={`${id}-title`}>
      <h2 id={`${id}-title`} className="wizard-subtitle">
        {t("updates.title")}
      </h2>
      {view === null && !failed && (
        <p className="thread-record-note" role="status">
          {t("board.loading")}
        </p>
      )}
      {view === null && failed !== null && (
        <p className="thread-result" role="alert">
          {errorText(t, failed)}
        </p>
      )}
      {view !== null && failed !== null && age && <p className="thread-result">{t("history.not_refreshed", { age })}</p>}
      {view !== null && failed === null && age && <p className="thread-record-note">{t("server.read_at", { age })}</p>}
      {view && (
        <Body
          view={view}
          busy={busy}
          error={error}
          confirming={confirming}
          setConfirming={setConfirming}
          change={change}
          request={(action) => void run(() => api.requestUpdate(action)).then(() => setConfirming(false))}
        />
      )}
    </section>
  );
}

function Body({
  view,
  busy,
  error,
  confirming,
  setConfirming,
  change,
  request,
}: {
  view: UpdatesView;
  busy: boolean;
  error: string | null;
  confirming: boolean;
  setConfirming: (on: boolean) => void;
  change: (c: UpdateSettingsChange) => void;
  request: (action: "check" | "install") => void;
}) {
  const { t, i18n } = useTranslation();
  const id = useId();
  const { serviceNow } = useLive();
  const { managed, settings, settings_error: settingsError, state, can_change: canChange } = view;
  // Disabled only without the rights: a change in flight keeps focus where it is (run ignores more).
  const off = !canChange;
  const offered = shownOffer(view);
  const [notesFor, setNotesFor] = useState<string | null>(null); // the version whose notes are open
  const canInstall = state?.app === "rust-macos" && state.can_install && canChange && managed;
  const cannotInstall = state?.app === "rust-macos" && !state.can_install;
  const checkedAt = state?.checked_at ? Date.parse(state.checked_at) : NaN;
  const checkedAgo = Number.isNaN(checkedAt) ? null : relativeAge(Math.max(0, (serviceNow().getTime() - checkedAt) / 1000), i18n.language);
  const version = (v: string) => island(v);
  // The desktop app is downloading or installing, or has a request to pick up: nothing more to ask.
  // Only while the desktop app runs: with none running, a left-over working state means nothing.
  const progress = progressOf(view);
  // Notes opened for an offer that has gone stay closed when it comes back.
  if (notesFor !== null && notesFor !== offered?.version) setNotesFor(null);
  const working = progress !== null || view.request !== null;

  let nextStep: ReactNode = null;
  if (offered && state?.app === "python-macos" && offered.file_name)
    nextStep = withIslands(t("updates.next.python_macos", { file: slot("file") }), { file: island(offered.file_name) });
  else if (offered && state?.app === "python-deb" && offered.file_name)
    nextStep = withIslands(t("updates.next.python_deb", { file: slot("file"), command: slot("command") }), {
      file: island(offered.file_name),
      command: command(debCommand(offered.file_name)),
    });
  else if (offered && state?.app === "python-clone")
    nextStep = withIslands(t("updates.next.python_clone", { command: slot("command") }), { command: command(CLONE_COMMAND) });

  return (
    <>
      {settingsError && (
        <p className="notice-block server-warning" role="alert">
          <span className="readiness-mark" aria-hidden="true">
            !
          </span>
          {t(`updates.settings_error.${settingsError}`, { defaultValue: t("display.unknown") })}
        </p>
      )}
      {!managed && <p className="thread-record-note">{t("updates.not_managed")}</p>}
      {!canChange && <p className="thread-record-note">{t("updates.read_only")}</p>}

      {state?.installed && <p>{withIslands(t("updates.installed", { version: slot("version") }), { version: version(state.installed) })}</p>}
      <p className="thread-record-note">{checkedAgo ? t("updates.last_checked", { time: checkedAgo }) : t("updates.never_checked")}</p>
      {/* "An update is available" only while the offer itself is shown (not skipped, checks on). */}
      {state?.result && (state.result !== "available" || offered) && <p>{t(`updates.result.${state.result}`, { defaultValue: t("display.unknown") })}</p>}
      {state?.result === "failed" && state.failure && <p className="thread-result">{t(`updates.failure.${state.failure}`, { defaultValue: t("display.unknown") })}</p>}

      <div role="status">{view.request && <p className="thread-record-note">{t("updates.request_pending")}</p>}</div>

      {offered && (
        <div className="notice-block server-notice">
          <p>{withIslands(t("updates.available", { version: slot("version") }), { version: version(offered.version) })}</p>
          {/* No desktop app polls to clear it: say how old the offer is. */}
          {!managed && checkedAgo && <p className="thread-record-note">{t("updates.last_checked", { time: checkedAgo })}</p>}
          <p>
            <button type="button" className="button button-quiet" onClick={() => setNotesFor(offered.version)}>
              {t("updates.notes")}
            </button>
          </p>
          {notesFor === offered.version && <ReleaseNotes offer={offered} onClose={() => setNotesFor(null)} />}
          {nextStep && <p>{nextStep}</p>}
          {cannotInstall && <p className="thread-record-note">{t("updates.cannot_install")}</p>}
          {confirming && canInstall ? (
            <div className="server-warning" role="alert">
              <p>{withIslands(t("updates.install_confirm", { version: slot("version") }), { version: version(offered.version) })}</p>
              <div className="action-buttons">
                <button type="button" className="button button-primary" disabled={off || working} onClick={() => request("install")}>
                  {t("updates.install")}
                </button>
                <button type="button" className="button" onClick={() => setConfirming(false)}>
                  {t("action.cancel")}
                </button>
              </div>
            </div>
          ) : (
            <div className="action-buttons">
              {canInstall && (
                <button type="button" className="button button-primary" disabled={off || working} onClick={() => setConfirming(true)}>
                  {t("updates.install")}
                </button>
              )}
              <button type="button" className="button" disabled={off} onClick={() => change({ skipped: offered.version })}>
                {t("updates.skip")}
              </button>
            </div>
          )}
        </div>
      )}
      {settings.skipped && (
        <div className="action-buttons">
          <p className="thread-record-note">{withIslands(t("updates.skipped", { version: slot("version") }), { version: version(settings.skipped) })}</p>
          {canChange && (
            <button type="button" className="button" onClick={() => change({ skipped: null })}>
              {t("updates.unskip")}
            </button>
          )}
        </div>
      )}
      {state?.pending && !progress && (
        <p className="thread-record-note">
          {/* "Installs when the app next starts" only when that is the setting; otherwise Install does it. */}
          {withIslands(t(settings.when_found === "install_next_start" ? "updates.downloaded" : "updates.downloaded_ready", { version: slot("version") }), {
            version: version(state.pending.version),
          })}
        </p>
      )}
      {state?.pending && !state.pending.signed_by_team && (
        <p className="notice-block server-warning" role="status">
          <span className="readiness-mark" aria-hidden="true">
            !
          </span>
          {t("updates.unsigned")}
        </p>
      )}
      {progress && <UpdateProgressView progress={progress} />}
      <div role="status">{progress && <p className="thread-record-note">{t(`updates.step.${progress.step ?? "working"}`)}</p>}</div>
      {state?.install?.state === "failed" && (
        <p className="thread-result" role="alert">
          {t(state.install.reason === "not_verified" ? "updates.not_verified" : "updates.install_failed")}
        </p>
      )}
      {state?.install?.state === "rolled_back" && (
        <p className="thread-result" role="alert">
          {t("updates.rolled_back")}
        </p>
      )}

      <div className="danger-form">
        <label className="wizard-root" htmlFor={`${id}-check`}>
          <input id={`${id}-check`} type="checkbox" checked={settings.check === true} disabled={off} onChange={(e) => change({ check: e.target.checked })} />
          <span className="server-option">
            <span>{t("updates.check_label")}</span>
            <span className="field-hint">{t("updates.check_hint")}</span>
          </span>
        </label>
        <fieldset className="wizard-roots" disabled={off}>
          <legend>{t("updates.when_found.label")}</legend>
          {WHEN_FOUND.map((w) => (
            <label key={w} className="wizard-root" htmlFor={`${id}-${w}`}>
              <input id={`${id}-${w}`} type="radio" name={`${id}-when`} checked={settings.when_found === w} onChange={() => change({ when_found: w })} />
              <span>{t(`updates.when_found.${w}`)}</span>
            </label>
          ))}
        </fieldset>
        <fieldset className="wizard-roots" disabled={off}>
          <legend>{t("updates.channel.label")}</legend>
          {CHANNELS.map((c) => (
            <label key={c} className="wizard-root" htmlFor={`${id}-${c}`}>
              <input id={`${id}-${c}`} type="radio" name={`${id}-channel`} checked={settings.channel === c} onChange={() => change({ channel: c })} />
              <span>{t(`updates.channel.${c}`)}</span>
            </label>
          ))}
        </fieldset>
        {managed && settings.check === true && (
          <div className="action-buttons">
            <button type="button" className="button" disabled={off || busy || working} onClick={() => request("check")}>
              {t("updates.check_now")}
            </button>
          </div>
        )}
        {error && (
          <p className="thread-result" role="alert">
            {error}
          </p>
        )}
      </div>
    </>
  );
}
