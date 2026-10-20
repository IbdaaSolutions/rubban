import { useEffect, useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { api, ApiError, type ConversationItem, type ImplementResult, type Preset, type ProjectDetail, type StartMode } from "../api";
import { Ltr } from "../components/Ltr";
import { destination, isHeld, Refusal, refusalText, useLaunch, whereShown } from "./ConversationActions";
import { launchChoice, nameUsable, RemoteControlName } from "./RemoteControl";
import { ROOM, useLive } from "./live";

// Start a new conversation with a member or the lead (002 US2, FR-010, FR-011): Normal or Plan
// first, or one of the project's presets (FR-019), shown in full before it is used. No permission
// choice exists here, by design (Constitution IV), and a preset cannot hold one. The service may
// refuse (the folder is held, starting from the board is off, …): the refusal is said in the
// dialog. When Rubban sees another Claude Code session working in the folder it says so after
// starting (a probe that never blocks). A lead plan conversation may name members (FR-041): each
// starts its own plan conversation linked to the lead's, and each member's outcome is said apart.
// For a member whose separate copies are allowed (US8), it may start in its own copy: where
// Claude Code will create that copy is shown before starting (FR-071).
export function NewConversation({ thread, className = "button button-quiet" }: { thread: string; className?: string }) {
  const { t } = useTranslation();
  const { workspace } = useLive();
  const project = workspace?.workspace ?? null;
  const opener = useRef<HTMLButtonElement>(null);
  const [open, setOpen] = useState(false);
  return (
    <>
      <button ref={opener} type="button" className={className} onClick={() => setOpen(true)} disabled={!project}>
        {t("new.open")}
      </button>
      {open && project && (
        <NewConversationDialog
          project={project}
          thread={thread}
          onClose={() => {
            setOpen(false);
            opener.current?.focus();
          }}
        />
      )}
    </>
  );
}

/** The dialog itself: from a thread's or history's button, or from the command palette. */
export function NewConversationDialog({ project, thread, onClose }: { project: string; thread: string; onClose: () => void }) {
  const { t } = useTranslation();
  const dialog = useRef<HTMLDialogElement>(null);
  const [mode, setMode] = useState<StartMode>("normal");
  const [presets, setPresets] = useState<Preset[]>([]);
  const [preset, setPreset] = useState("");
  const [warned, setWarned] = useState<ConversationItem | null>(null);
  const [members, setMembers] = useState<string[]>([]);
  const [withMembers, setWithMembers] = useState<string[]>([]);
  const [joined, setJoined] = useState<{ lead: ConversationItem; members: ImplementResult[] } | null>(null);
  const [member, setMember] = useState<ProjectDetail["members"][number] | null>(null); // a member thread's own settings
  const [copy, setCopy] = useState<string | null>(null); // the slug when "in its own copy" is chosen
  // Remote Control for this launch (D-27): what the settings give, until the user changes it.
  const [remoteDefault, setRemoteDefault] = useState<boolean | null>(null);
  const [remote, setRemote] = useState<boolean | null>(null);
  const [rcName, setRcName] = useState(""); // its title on claude.ai and in the app; empty: its name
  const { busy, error, run, clear } = useLaunch();
  const title = useId();
  const presetId = useId();
  const name = thread === ROOM ? t("room.lead") : thread;
  const chosen = presets.find((p) => p.name === preset) ?? null;

  useEffect(() => {
    const d = dialog.current;
    if (d && !d.open) d.showModal?.();
  }, []);
  useEffect(() => {
    // Presets are optional: if they cannot be read, the plain choices stay.
    api.presets(project).then(
      (r) => setPresets(r.presets),
      () => setPresets([]),
    );
  }, [project]);
  useEffect(() => {
    // The lead's picker needs the members; a member's own copy option needs its settings. If they
    // cannot be read, the lead starts alone and a member in its own folder: nothing is guessed.
    api.project(project).then(
      (r) => {
        const all = Array.isArray(r.members) ? r.members : [];
        setMembers(all.map((m) => m.name));
        const own = all.find((m) => m.name === thread) ?? null;
        setMember(own);
        const given = thread === ROOM ? r.lead_remote_control_effective : own?.remote_control_effective;
        setRemoteDefault(typeof given === "boolean" ? given : null);
      },
      () => {
        setMembers([]);
        setMember(null);
        setRemoteDefault(null); // unknown: no choice offered, the settings decide
      },
    );
  }, [project, thread]);
  const planWith = thread === ROOM && !chosen && mode === "plan" && members.length > 0;
  const sessionName = thread === ROOM ? "lead" : thread; // its Remote Control title when left empty
  const joining = planWith && withMembers.length > 0; // members start too: each follows its own setting
  // The name counts only while the choice is on (and shown): unticked, a name left behind is not sent.
  const remoteOn = remoteDefault !== null && !joining && (remote ?? remoteDefault);
  // The service's "a copy will be made here" answer: shown once, with its own button, in place of
  // the preview and the plain Start.
  const pending = error ? copyPath(error.err) : null;
  // A held folder's notice carries its own ways on (open, stop and retry, cancel): a plain Start
  // would only be refused again, and a second Cancel would say the same thing twice.
  const held = error !== null && isHeld(error.err);

  const close = () => {
    dialog.current?.close?.();
    setWarned(null);
    setJoined(null);
    clear();
    onClose();
  };

  const start = (confirmCopy = false) => {
    if (remoteOn && !nameUsable(rcName)) return; // the field says why
    void run(
      () =>
        api.startConversation(
          project,
          thread === ROOM ? { lead: true } : { member: thread },
          chosen ? { preset: chosen.name } : planWith && withMembers.length > 0 ? { mode, with: withMembers } : { mode },
          member?.worktrees && copy ? { worktree: copy, confirm: confirmCopy } : null,
          joining ? null : launchChoice(remote, remoteDefault, rcName),
        ),
      (res) => {
        if (res.members?.length) setJoined({ lead: res.conversation, members: res.members }); // each said apart
        else if (res.warning) setWarned(res.conversation); // said before going there
        else {
          close();
          window.location.hash = destination(res.conversation);
        }
      },
    );
  };

  return (
    <dialog
      ref={dialog}
      className="sheet"
      aria-labelledby={title}
      onCancel={(e) => {
        e.preventDefault(); // Escape: close through our own path, so focus returns
        close();
      }}
    >
      <form
        className="sheet-body"
        method="dialog"
        onSubmit={(e) => {
          e.preventDefault();
          start();
        }}
      >
        <h2 id={title} className="sheet-title">
          {thread === ROOM ? t("new.title_room") : t("new.title_agent", { name })}
        </h2>
        {joined ? (
          <>
            <ul className="plan-results" aria-label={t("new.with_results")}>
              {joined.members.map((r) => (
                <li key={r.member} className={`plan-result plan-result-${r.outcome}`}>
                  <strong>
                    <Ltr value={r.member} />
                  </strong>
                  <span>{r.outcome === "started" ? t("new.with_started") : t("new.with_failed")}</span>
                  {r.outcome !== "started" && (
                    <span className="choice-hint">{refusalText(t, new ApiError(0, r.code ?? "unknown_error", r.params ?? {}))}</span>
                  )}
                  {r.outcome === "started" && r.conversation && (
                    <a className="button" href={`#/c/${encodeURIComponent(r.conversation)}`} onClick={close}>
                      {t("new.with_open")}
                    </a>
                  )}
                  {r.outcome !== "started" && r.params?.conversation && (
                    <a className="button" href={`#/c/${encodeURIComponent(r.params.conversation)}`} onClick={close}>
                      {t("conversation.open_holder")}
                    </a>
                  )}
                </li>
              ))}
            </ul>
            <div className="action-buttons">
              <a
                className="button button-primary"
                href={whereShown(joined.lead)}
                onClick={() => {
                  destination(joined.lead); // followed only once taken
                  close();
                }}
              >
                {t("new.go")}
              </a>
            </div>
          </>
        ) : warned ? (
          <>
            <p className="action-card action-waiting" role="alert">
              {t("new.warning_another_session")}
            </p>
            <div className="action-buttons">
              <a
                className="button button-primary"
                href={whereShown(warned)}
                onClick={() => {
                  destination(warned); // followed only once taken
                  close();
                }}
              >
                {t("new.go")}
              </a>
            </div>
          </>
        ) : (
          <>
            {presets.length > 0 && (
              <label className="field" htmlFor={presetId}>
                <span>{t("presets.choose")}</span>
                <select id={presetId} className="select" value={preset} onChange={(e) => setPreset(e.target.value)}>
                  <option value="">{t("presets.none")}</option>
                  {presets.map((p) => (
                    <option key={p.name} value={p.name}>
                      {p.name}
                    </option>
                  ))}
                </select>
              </label>
            )}
            {chosen ? (
              <PresetDetails preset={chosen} />
            ) : (
              <fieldset className="choices">
                <legend className="choices-legend">{t("new.mode")}</legend>
                {(["normal", "plan"] as const).map((m) => (
                  <label key={m} className="choice">
                    <input type="radio" name="mode" value={m} checked={mode === m} onChange={() => setMode(m)} />
                    <span>
                      <strong>{t(`new.mode_${m}`)}</strong>
                      <span className="choice-hint">{t(`new.mode_${m}_hint`)}</span>
                    </span>
                  </label>
                ))}
              </fieldset>
            )}
            {member?.worktrees && (
              <CopyChoice
                root={member.worktree_root ?? null}
                slug={copy}
                preview={pending === null}
                onChange={(slug) => {
                  setCopy(slug);
                  clear(); // a confirmation shown was for the old name: never carried over to a new one
                }}
              />
            )}
            {remoteDefault !== null && !joining && (
              <label className="choice">
                <input
                  type="checkbox"
                  checked={remote ?? remoteDefault}
                  onChange={(e) => setRemote(e.target.checked)}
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
                placeholder={sessionName}
                hint={t("new.remote_control_name_hint", { name: sessionName })}
              />
            )}
            {planWith && (
              <fieldset className="choices">
                <legend className="choices-legend">{t("new.with_legend")}</legend>
                <p className="choice-hint">{t("new.with_hint")}</p>
                {members.map((m) => (
                  <label key={m} className="choice">
                    <input
                      type="checkbox"
                      checked={withMembers.includes(m)}
                      onChange={(e) => setWithMembers((cur) => (e.target.checked ? [...cur, m] : cur.filter((x) => x !== m)))}
                    />
                    <span>
                      <Ltr value={m} />
                    </span>
                  </label>
                ))}
              </fieldset>
            )}
            {pending !== null ? (
              // A copy not made yet: exactly where Claude Code will create it, before anything starts.
              <div className="action-card action-waiting copy-where" role="group" aria-label={t("copy.where_title")}>
                <p className="action-title">{t("copy.where_title")}</p>
                <code className="copy-path">
                  <Ltr value={pending} />
                </code>
                <p className="action-body">{t("copy.where_body")}</p>
                <div className="action-buttons">
                  <button type="button" className="button button-primary" disabled={busy} onClick={() => start(true)}>
                    {t("copy.create_and_start")}
                  </button>
                </div>
              </div>
            ) : (
              error && <Refusal error={error.err} retry={error.retry} onCancel={held ? close : undefined} />
            )}
            {busy && (
              <p className="thread-record-note" role="status">
                {t("conversation.busy")}
              </p>
            )}
            {!held && (
              <div className="action-buttons sheet-buttons">
                {pending === null && (
                  <button type="submit" className="button button-primary" disabled={busy || (copy !== null && !SLUG.test(copy))}>
                    {t("new.start")}
                  </button>
                )}
                <button type="button" className="button" onClick={close}>
                  {t("action.cancel")}
                </button>
              </div>
            )}
          </>
        )}
      </form>
    </dialog>
  );
}

/** Everything a preset will do, before it is used (FR-019). */
export function PresetDetails({ preset }: { preset: Preset }) {
  const { t } = useTranslation();
  return (
    <dl className="preset-details" aria-label={t("presets.details", { name: preset.name })}>
      <dt>{t("presets.mode")}</dt>
      <dd>{t(`new.mode_${preset.mode}`)}</dd>
      <dt>{t("presets.model")}</dt>
      <dd>{preset.model ? <Ltr value={preset.model} /> : t("presets.model_default")}</dd>
      <dt>{t("presets.brief")}</dt>
      <dd>{t(preset.brief ? "presets.on" : "presets.off")}</dd>
      <dt>{t("presets.side_windows")}</dt>
      <dd>{t(preset.side_windows ? "presets.on" : "presets.off")}</dd>
    </dl>
  );
}

const SLUG = /^[a-z0-9][a-z0-9-]{0,31}$/;

/** Where a conversation runs: the member's own folder, or its own copy (US8, FR-070, FR-071). Only
 * for a member whose copies the owner allowed. Where the copy will be is shown as the slug is typed
 * (from the service's worktree_root); before a new copy is made the service also answers with its
 * path, which is shown again, and nothing starts until the user confirms. */
export function CopyChoice({
  root,
  slug,
  preview = true,
  onChange,
}: {
  root: string | null; // where the member's copies go, as the service reports it
  slug: string | null;
  preview?: boolean; // false while the service's own notice for this copy is shown instead
  onChange: (slug: string | null) => void;
}) {
  const { t } = useTranslation();
  const id = useId();
  return (
    <fieldset className="choices">
      <legend className="choices-legend">{t("copy.where")}</legend>
      <label className="choice">
        <input type="radio" name={`${id}-where`} checked={slug === null} onChange={() => onChange(null)} />
        <span>
          <strong>{t("copy.own_folder")}</strong>
        </span>
      </label>
      <label className="choice">
        <input type="radio" name={`${id}-where`} checked={slug !== null} onChange={() => onChange("")} />
        <span>
          <strong>{t("copy.in_copy")}</strong>
          <span className="choice-hint">{t("copy.in_copy_hint")}</span>
        </span>
      </label>
      {slug !== null && (
        <>
          <label className="field" htmlFor={`${id}-slug`}>
            <span>{t("copy.slug")}</span>
            <input
              id={`${id}-slug`}
              dir="ltr"
              required
              pattern="[a-z0-9][a-z0-9\-]{0,31}"
              aria-describedby={`${id}-slug-hint ${id}-where-note`}
              value={slug}
              onChange={(e) => onChange(e.target.value)}
            />
          </label>
          <p id={`${id}-slug-hint`} className="thread-record-note">
            {t("copy.slug_hint")}
          </p>
          {!preview ? null : root && SLUG.test(slug) ? (
            <div id={`${id}-where-note`} className="action-card action-waiting copy-where">
              <p className="action-title">{t("copy.where_title")}</p>
              <code className="copy-path">
                <Ltr value={`${root}/${slug}`} />
              </code>
              <p className="action-body">{t("copy.where_body")}</p>
            </div>
          ) : (
            <p id={`${id}-where-note`} className="thread-record-note">
              {t("copy.where_next")}
            </p>
          )}
        </>
      )}
    </fieldset>
  );
}

/** The path of a copy the service says is not made yet (notice worktree_created_inside_member). */
function copyPath(err: unknown): string | null {
  return err instanceof ApiError && err.code === "worktree_created_inside_member" && typeof err.params.path === "string"
    ? err.params.path
    : null;
}
