import { useEffect, useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { api, type InheritedFile } from "../api";
import { Ltr } from "../components/Ltr";
import { countOptions, formatCount } from "../components/numbers";
import { Signals } from "./FolderPicker";
import { setupErrorText } from "./setupErrors";
import { agentProblems, ROLE_MAX, type AgentDraft, type SideWindow } from "./wizardRules";

// One agent's settings (012 FR-011 to FR-013), shared by the wizard's review step and, later, the
// Agents page's Edit (plan design note 8). Every rule is the CLI's (wizardRules.ts), said at the field
// it concerns. Inherited instruction files are listed with what each does; nothing is kept unless
// the owner ticks it, and a file that cannot be excluded is shown as loaded, with why (FR-013,
// Principle III). A folder Claude Code has never opened carries the trust-prompt notice: Rubban
// never answers it. A side window that would skip Claude's permission prompts is refused, as the
// CLI refuses it (Principle IV).

type T = (key: string, options?: Record<string, unknown>) => string;

function nameText(t: T, code: string): string {
  return code === "string_pattern_mismatch" ? t("agent_editor.name_invalid") : t(`errors.${code}`, { defaultValue: t("errors.unknown_error") });
}

function windowText(t: T, code: string): string {
  if (code === "string_pattern_mismatch") return t("agent_editor.window_name_invalid");
  if (code === "string_too_short") return t("agent_editor.window_command_empty");
  return t(`errors.${code}`, { defaultValue: t("errors.unknown_error") });
}

/** Where an inherited file comes from: the user's own settings, or a folder above. */
function originText(t: T, origin: string): string {
  if (origin === "user") return t("agent_editor.origin_user");
  return t("agent_editor.origin_parent", { path: origin.replace(/^parent:/, "") });
}

/** What else `rub member` sets for an agent (012 US3: Edit covers all of it): the project brief,
 *  separate working copies, and Remote Control (null: as the project). */
export interface AgentOptions {
  brief: boolean;
  worktrees: boolean;
  remote_control: boolean | null;
}

export function AgentEditor({
  agent,
  otherNames,
  onChange,
  onRemove,
  focus = null,
  undecided = [],
  options,
}: {
  agent: AgentDraft;
  otherNames: readonly string[];
  onChange: (next: AgentDraft) => void;
  onRemove?: () => void;
  /** Take the focus (review W2): to the field the service refused ("name", "role", "model"), or
   *  to the agent's heading for any other ("" or a field without its own box). */
  focus?: string | null;
  /** 012 FR-018: inherited files found since the owner last decided (shown as new, excluded). */
  undecided?: readonly string[];
  /** The Agents page's Edit: brief, separate copies and Remote Control (the wizard sets them later). */
  options?: { value: AgentOptions; onChange: (next: AgentOptions) => void };
}) {
  const { t, i18n } = useTranslation();
  const id = useId();
  const heading = useRef<HTMLHeadingElement>(null);
  const nameBox = useRef<HTMLInputElement>(null);
  const roleBox = useRef<HTMLTextAreaElement>(null);
  const modelBox = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (focus === null) return;
    const box = focus === "name" ? nameBox : focus === "role" ? roleBox : focus === "model" ? modelBox : null;
    const el = box?.current ?? heading.current;
    el?.focus();
    el?.scrollIntoView?.({ block: "center" });
  }, [focus, nameBox, roleBox, modelBox]);
  const problems = agentProblems(agent, otherNames);
  const set = (change: Partial<AgentDraft>) => onChange({ ...agent, ...change });
  const setWindow = (i: number, change: Partial<SideWindow>) =>
    set({ start_commands: agent.start_commands.map((w, j) => (j === i ? { ...w, ...change } : w)) });

  return (
    <section className="agent-editor" aria-labelledby={`${id}-h`}>
      <header className="agent-editor-head">
        <h3 id={`${id}-h`} ref={heading} tabIndex={-1} className="agent-editor-title">
          <Ltr value={agent.name || agent.path} />
        </h3>
        <code className="path">
          <Ltr value={agent.path} />
        </code>
        {agent.detected.length > 0 && <Signals signals={agent.detected} />}
      </header>
      {agent.seen_before === false && (
        <p className="thread-notice notice-block" role="note">
          <strong>{t("agent_editor.never_opened_label")}</strong> {t("agent_editor.never_opened")}
        </p>
      )}
      <div className="field">
        <label htmlFor={`${id}-name`}>{t("agent_editor.name")}</label>
        <input
          id={`${id}-name`}
          ref={nameBox}
          dir="ltr"
          autoCapitalize="none"
          spellCheck={false}
          value={agent.name}
          aria-invalid={problems.name !== null}
          aria-describedby={`${id}-name-hint${problems.name ? ` ${id}-name-error` : ""}`}
          onChange={(e) => set({ name: e.target.value })}
        />
        <span id={`${id}-name-hint`} className="field-hint">
          {t("agent_editor.name_hint")}
        </span>
        {problems.name && (
          <span id={`${id}-name-error`} className="field-error">
            {nameText(t, problems.name)}
          </span>
        )}
      </div>
      <div className="field">
        <label htmlFor={`${id}-role`}>{t("agent_editor.role")}</label>
        <textarea
          id={`${id}-role`}
          ref={roleBox}
          rows={3}
          value={agent.role}
          aria-invalid={problems.role !== null}
          aria-describedby={`${id}-role-hint${problems.role ? ` ${id}-role-error` : ""}`}
          onChange={(e) => set({ role: e.target.value })}
        />
        <span id={`${id}-role-hint`} className="field-hint">
          {t("agent_editor.role_hint")}
        </span>
        {problems.role && (
          <span id={`${id}-role-error`} className="field-error">
            {t("agent_editor.role_too_long", countOptions(ROLE_MAX, i18n.language))}
          </span>
        )}
      </div>
      <div className="field">
        <label htmlFor={`${id}-model`}>{t("presets.model")}</label>
        <input
          id={`${id}-model`}
          ref={modelBox}
          dir="ltr"
          autoCapitalize="none"
          spellCheck={false}
          value={agent.model}
          aria-describedby={`${id}-model-hint`}
          onChange={(e) => set({ model: e.target.value })}
        />
        <span id={`${id}-model-hint`} className="field-hint">
          {t("agent_editor.model_hint")}
        </span>
      </div>
      <fieldset className="agent-editor-group">
        <legend>{t("agent_editor.windows")}</legend>
        <p className="thread-record-note">{t("agent_editor.windows_note")}</p>
        {agent.start_commands.map((w, i) => {
          const problem = problems.windows[i] ?? null;
          return (
            <div key={i} className="side-window" role="group" aria-label={t("agent_editor.window_label", { n: formatCount(i + 1, i18n.language) })}>
              <label className="field" htmlFor={`${id}-w${i}-name`}>
                <span>{t("agent_editor.window_name")}</span>
                <input
                  id={`${id}-w${i}-name`}
                  dir="ltr"
                  autoCapitalize="none"
                  spellCheck={false}
                  value={w.name}
                  aria-invalid={problem !== null}
                  aria-describedby={problem ? `${id}-w${i}-error` : undefined}
                  onChange={(e) => setWindow(i, { name: e.target.value })}
                />
              </label>
              <label className="field" htmlFor={`${id}-w${i}-cmd`}>
                <span>{t("agent_editor.window_command")}</span>
                <input
                  id={`${id}-w${i}-cmd`}
                  className="mono"
                  dir="ltr"
                  autoCapitalize="none"
                  spellCheck={false}
                  value={w.command}
                  aria-invalid={problem !== null}
                  aria-describedby={problem ? `${id}-w${i}-error` : undefined}
                  onChange={(e) => setWindow(i, { command: e.target.value })}
                />
              </label>
              <button
                type="button"
                className="button button-quiet"
                onClick={() => set({ start_commands: agent.start_commands.filter((_, j) => j !== i) })}
              >
                {t("agent_editor.window_remove")}
              </button>
              {problem && (
                <p id={`${id}-w${i}-error`} className="field-error">
                  {windowText(t, problem)}
                </p>
              )}
            </div>
          );
        })}
        <div className="action-buttons">
          <button type="button" className="button" onClick={() => set({ start_commands: [...agent.start_commands, { name: "", command: "" }] })}>
            {t("agent_editor.window_add")}
          </button>
        </div>
      </fieldset>
      {options && (
        <fieldset className="agent-editor-group">
          <legend>{t("agent_editor.options")}</legend>
          <label className="filter-toggle" htmlFor={`${id}-brief`}>
            <input
              id={`${id}-brief`}
              type="checkbox"
              checked={options.value.brief}
              onChange={(e) => options.onChange({ ...options.value, brief: e.target.checked })}
            />
            <span>{t("settings_project.member_brief")}</span>
          </label>
          <label className="filter-toggle" htmlFor={`${id}-copies`}>
            <input
              id={`${id}-copies`}
              type="checkbox"
              checked={options.value.worktrees}
              onChange={(e) => options.onChange({ ...options.value, worktrees: e.target.checked })}
            />
            <span>{t("settings_project.member_worktrees")}</span>
          </label>
          <div className="field">
            <label htmlFor={`${id}-rc`}>{t("settings_project.member_remote_control")}</label>
            <select
              id={`${id}-rc`}
              className="select"
              value={options.value.remote_control === null ? "project" : options.value.remote_control ? "on" : "off"}
              onChange={(e) => options.onChange({ ...options.value, remote_control: e.target.value === "project" ? null : e.target.value === "on" })}
            >
              <option value="project">{t("agent_editor.rc_project")}</option>
              <option value="on">{t("settings_project.member_rc_on")}</option>
              <option value="off">{t("settings_project.member_rc_off")}</option>
            </select>
          </div>
        </fieldset>
      )}
      <InheritedFiles folder={agent.path} kept={agent.inherit} undecided={undecided} onKeep={(inherit) => set({ inherit })} />
      {onRemove && (
        <div className="action-buttons">
          <button type="button" className="button button-quiet" onClick={onRemove}>
            {t("agent_editor.untick")}
          </button>
        </div>
      )}
    </section>
  );
}

/** The instruction files a session in the folder would load from outside it (GET /inherited):
 *  each excludable one unticked unless kept, the others shown as loaded with why. Shared by an
 *  agent and a chosen lead folder (012 FR-036a). */
export function InheritedFiles({
  folder,
  kept: keptList,
  undecided = [],
  onKeep,
  readOnly = false,
}: {
  folder: string;
  kept: readonly string[];
  undecided?: readonly string[];
  onKeep: (kept: string[]) => void;
  readOnly?: boolean;
}) {
  const { t } = useTranslation();
  const id = useId();
  const [asked, setAsked] = useState(0);
  // The answer for the question it was asked for (this folder, this attempt), never an older one.
  const [got, setGot] = useState<{ key: string; files: InheritedFile[] | null; failed: string | null } | null>(null);
  const key = `${asked}:${folder}`;

  useEffect(() => {
    let live = true;
    api.inherited(folder).then(
      (files) => live && setGot({ key, files, failed: null }),
      (err: unknown) => live && setGot({ key, files: null, failed: setupErrorText(t, err) }),
    );
    return () => {
      live = false;
    };
  }, [folder, key, t]);
  const files = got?.key === key ? got.files : null;
  const failed = got?.key === key ? got.failed : null;

  const kept = new Set(keptList);
  const toggle = (path: string, keep: boolean) => {
    const listed = new Set((files ?? []).filter((f) => f.excludable).map((f) => f.path));
    const next = new Set([...kept].filter((p) => listed.has(p))); // never a file no longer there
    if (keep) next.add(path);
    else next.delete(path);
    onKeep([...next]);
  };

  return (
    <fieldset className="agent-editor-group">
      <legend>{t("agent_editor.inherited")}</legend>
      {failed && (
        <div className="thread-result" role="alert">
          <p>{failed}</p>
          <button type="button" className="button" onClick={() => setAsked((n) => n + 1)}>
            {t("wizard.try_again")}
          </button>
        </div>
      )}
      {files === null && !failed && (
        <p className="thread-record-note" role="status">
          {t("board.loading")}
        </p>
      )}
      {files && files.length === 0 && <p className="thread-record-note">{t("agent_editor.inherited_none")}</p>}
      {files && files.length > 0 && (
        <>
          <p className="thread-record-note">{t("agent_editor.inherited_note")}</p>
          <ul className="inherited-list">
            {files.map((f, i) => (
              <li key={f.path} className="inherited-item">
                {f.excludable ? (
                  <label className="filter-toggle" htmlFor={`${id}-${i}`}>
                    {/* Named with its path too: two files of one kind are never two equal names. */}
                    <input
                      id={`${id}-${i}`}
                      type="checkbox"
                      checked={kept.has(f.path)}
                      disabled={readOnly}
                      aria-labelledby={`${id}-${i}-label ${id}-${i}-path`}
                      aria-describedby={`${id}-${i}-what`}
                      onChange={(e) => toggle(f.path, e.target.checked)}
                    />
                    <span id={`${id}-${i}-label`}>{t("agent_editor.keep", { kind: t(`inherited_kind.${f.kind}`) })}</span>
                  </label>
                ) : (
                  <p className="inherited-fixed">
                    <strong>{t("agent_editor.always_loaded", { kind: t(`inherited_kind.${f.kind}`) })}</strong>{" "}
                    {t(`agent_editor.why.${f.why ?? "other"}`, { defaultValue: t("agent_editor.why.other") })}
                  </p>
                )}
                <div id={`${id}-${i}-what`} className="inherited-what">
                  <code id={`${id}-${i}-path`} className="path">
                    <Ltr value={f.path} />
                  </code>
                  <span className="thread-record-note">{originText(t, f.origin)}</span>
                  {f.effects.map((e) => (
                    <span key={e} className="thread-record-note">
                      {t(`agent_editor.effect.${e}`)}
                    </span>
                  ))}
                  {f.excludable && undecided.includes(f.path) && <span className="inherited-state">{t("agents.undecided_file")}</span>}
                  {f.excludable && (
                    <span className="inherited-state">{t(kept.has(f.path) ? "agent_editor.state_kept" : "agent_editor.state_excluded")}</span>
                  )}
                </div>
              </li>
            ))}
          </ul>
        </>
      )}
    </fieldset>
  );
}
