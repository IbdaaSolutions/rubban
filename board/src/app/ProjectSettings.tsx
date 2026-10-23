import { useEffect, useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { api, ApiError, TOOL_NAMES, type Preset, type ProjectDetail, type SettingsChange, type ToolName, type Tools } from "../api";
import { UserName } from "../components/LockMark";
import { formatCount } from "../components/numbers";
import { messageTime } from "../components/time";
import { BriefEditor } from "./BriefEditor";
import { BackLink } from "../components/BackLink";
import { Ltr } from "../components/Ltr";
import { Confirm, refusalText } from "./ConversationActions";
import { errorText } from "./ConversationList";
import { PresetDetails } from "./NewConversation";
import { projectHref } from "./router";

// A project's settings (002 US4, FR-006, FR-018, FR-019; owner only): how long records are kept,
// whether the board may start sessions, launch presets, and per-member switches. Every change is
// saved by the service into the project's own configuration and said back; nothing is assumed.
// A preset has no permission field: there is none to set (Constitution IV). The project brief is
// edited here too, and ticked per member (FR-051). 008: whether cost estimates show. 007: the
// workbench tools, each off until turned on, and the project's recent settings changes.

const RANGE = { days: [1, 3650], messages: [50, 20000] } as const;

type Saved = "saved" | null;

export function ProjectSettings({ project }: { project: string }) {
  const { t } = useTranslation();
  const [detail, setDetail] = useState<ProjectDetail | null>(null);
  const [presets, setPresets] = useState<Preset[]>([]);
  const [failed, setFailed] = useState<string | null>(null);

  useEffect(() => {
    let stale = false;
    Promise.all([api.project(project), api.presets(project)]).then(
      ([d, p]) => {
        if (stale) return;
        setDetail(d);
        setPresets(p.presets);
      },
      (err: unknown) => {
        if (!stale) setFailed(errorText(t, err));
      },
    );
    return () => {
      stale = true;
    };
  }, [project, t]);

  return (
    <section className="thread settings" aria-labelledby="settings-title">
      <header className="thread-head">
        <BackLink href={projectHref(project)}>
          <Ltr value={project} />
        </BackLink>
        <div className="thread-title-block">
          <h1 id="settings-title" className="thread-title">
            {t("settings_project.title")}
          </h1>
        </div>
      </header>
      <div className="history-body settings-body">
        {failed && (
          <p className="thread-result" role="alert">
            {failed}
          </p>
        )}
        {detail === null ? (
          !failed && <p className="empty">{t("board.loading")}</p>
        ) : (
          <>
            <Retention project={project} detail={detail} onSaved={setDetail} />
            <BoardStart project={project} detail={detail} onSaved={setDetail} />
            <RemoteControl project={project} detail={detail} onSaved={setDetail} />
            <ShowCost project={project} detail={detail} onSaved={setDetail} />
            <Conversations project={project} detail={detail} onSaved={setDetail} />
            <ToolSwitches project={project} detail={detail} onSaved={setDetail} />
            <Presets project={project} presets={presets} onSaved={setPresets} />
            <BriefEditor project={project} />
            <Members project={project} detail={detail} onSaved={setDetail} />
          </>
        )}
      </div>
    </section>
  );
}

function Result({ saved, failed }: { saved: Saved; failed: string | null }) {
  const { t } = useTranslation();
  if (failed)
    return (
      <p className="thread-result" role="alert">
        {failed}
      </p>
    );
  return saved ? (
    <p className="thread-record-note" role="status">
      {t("settings_project.saved")}
    </p>
  ) : null;
}

function Retention({ project, detail, onSaved }: { project: string; detail: ProjectDetail; onSaved: (d: ProjectDetail) => void }) {
  const { t } = useTranslation();
  const [days, setDays] = useState(String(detail.history.max_age_days));
  const [messages, setMessages] = useState(String(detail.history.max_messages));
  const [saved, setSaved] = useState<Saved>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const daysId = useId();
  const messagesId = useId();
  const save = async () => {
    setSaved(null);
    setFailed(null);
    try {
      const r = await api.projectSettings(project, { history: { max_age_days: Number(days), max_messages: Number(messages) } });
      onSaved({ ...detail, history: r.history, board: r.board });
      setSaved("saved");
    } catch (err) {
      setFailed(refusalText(t, err));
    }
  };
  return (
    <form
      className="panel panel-wide settings-section"
      aria-labelledby={`${daysId}-h`}
      onSubmit={(e) => {
        e.preventDefault();
        void save();
      }}
    >
      <h2 id={`${daysId}-h`} className="sheet-title">
        {t("settings_project.retention")}
      </h2>
      <p className="thread-record-note">{t("settings_project.retention_note")}</p>
      <label className="field" htmlFor={daysId}>
        <span>{t("settings_project.max_age_days")}</span>
        <input
          id={daysId}
          type="number"
          inputMode="numeric"
          min={RANGE.days[0]}
          max={RANGE.days[1]}
          required
          value={days}
          onChange={(e) => setDays(e.target.value)}
        />
      </label>
      <label className="field" htmlFor={messagesId}>
        <span>{t("settings_project.max_messages")}</span>
        <input
          id={messagesId}
          type="number"
          inputMode="numeric"
          min={RANGE.messages[0]}
          max={RANGE.messages[1]}
          required
          value={messages}
          onChange={(e) => setMessages(e.target.value)}
        />
      </label>
      <div className="action-buttons">
        <button type="submit" className="button button-primary">
          {t("organise.save")}
        </button>
      </div>
      <Result saved={saved} failed={failed} />
    </form>
  );
}

function BoardStart({ project, detail, onSaved }: { project: string; detail: ProjectDetail; onSaved: (d: ProjectDetail) => void }) {
  const { t } = useTranslation();
  const [saved, setSaved] = useState<Saved>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const id = useId();
  const change = async (on: boolean) => {
    setSaved(null);
    setFailed(null);
    try {
      const r = await api.projectSettings(project, { start_conversations: on });
      onSaved({ ...detail, history: r.history, board: r.board });
      setSaved("saved");
    } catch (err) {
      setFailed(refusalText(t, err));
    }
  };
  return (
    <section className="panel panel-wide settings-section" aria-labelledby={`${id}-h`}>
      <h2 id={`${id}-h`} className="sheet-title">
        {t("settings_project.board_start")}
      </h2>
      <label className="filter-toggle" htmlFor={id}>
        <input
          id={id}
          type="checkbox"
          checked={detail.board.start_conversations}
          onChange={(e) => void change(e.target.checked)}
        />
        <span>{t("settings_project.board_start_label")}</span>
      </label>
      <p className="thread-record-note">{t("settings_project.board_start_note")}</p>
      <Result saved={saved} failed={failed} />
    </section>
  );
}

/** Claude Code's Remote Control for the project's sessions (D-27): off unless the owner turns it
 * on. New sessions only; a running one keeps what it started with. */
function RemoteControl({ project, detail, onSaved }: { project: string; detail: ProjectDetail; onSaved: (d: ProjectDetail) => void }) {
  const { t } = useTranslation();
  const [saved, setSaved] = useState<Saved>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const id = useId();
  const change = async (on: boolean) => {
    setSaved(null);
    setFailed(null);
    try {
      const r = await api.projectSettings(project, { remote_control: on });
      // What each member's next session gets follows the project unless it chose for itself.
      onSaved({
        ...detail,
        remote_control: r.remote_control,
        members: detail.members.map((m) =>
          m.remote_control == null ? { ...m, remote_control_effective: r.remote_control } : m,
        ),
      });
      setSaved("saved");
    } catch (err) {
      setFailed(refusalText(t, err));
    }
  };
  return (
    <section className="panel panel-wide settings-section" aria-labelledby={`${id}-h`}>
      <h2 id={`${id}-h`} className="sheet-title">
        {t("settings_project.remote_control")}
      </h2>
      <label className="filter-toggle" htmlFor={id}>
        <input
          id={id}
          type="checkbox"
          checked={detail.remote_control === true}
          onChange={(e) => void change(e.target.checked)}
        />
        <span>{t("settings_project.remote_control_label")}</span>
      </label>
      <p className="thread-record-note">{t("settings_project.remote_control_note")}</p>
      <Result saved={saved} failed={failed} />
    </section>
  );
}

/** Claude Code's own cost estimate for this project's sessions (008 FR-005): off unless the owner
 * turns it on. It shows in the status bar and on the usage page, always labelled as an estimate. */
function ShowCost({ project, detail, onSaved }: { project: string; detail: ProjectDetail; onSaved: (d: ProjectDetail) => void }) {
  const { t } = useTranslation();
  const [saved, setSaved] = useState<Saved>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const id = useId();
  const change = async (on: boolean) => {
    setSaved(null);
    setFailed(null);
    try {
      const r = await api.projectSettings(project, { show_cost: on });
      // What the service saved, never what was asked for: read back when the answer leaves it out.
      const saved = typeof r.show_cost === "boolean" ? r.show_cost : (await api.project(project)).show_cost === true;
      onSaved({ ...detail, show_cost: saved });
      setSaved("saved");
    } catch (err) {
      setFailed(refusalText(t, err));
    }
  };
  return (
    <section className="panel panel-wide settings-section" aria-labelledby={`${id}-h`}>
      <h2 id={`${id}-h`} className="sheet-title">
        {t("settings_project.show_cost")}
      </h2>
      <label className="filter-toggle" htmlFor={id}>
        <input
          id={id}
          type="checkbox"
          checked={detail.show_cost === true}
          aria-describedby={`${id}-note`}
          onChange={(e) => void change(e.target.checked)}
        />
        <span>{t("settings_project.show_cost_label")}</span>
      </label>
      <p id={`${id}-note`} className="thread-record-note">
        {t("settings_project.show_cost_note")}
      </p>
      <Result saved={saved} failed={failed} />
    </section>
  );
}

/** 011: whether the Lead may bring agents into its conversations without asking (FR-014; each
 *  conversation may say otherwise), and how many running threads one folder may hold (FR-020a).
 *  Never worded like Claude Code's permission modes (FR-014a). */
function Conversations({ project, detail, onSaved }: { project: string; detail: ProjectDetail; onSaved: (d: ProjectDetail) => void }) {
  const { t } = useTranslation();
  const [saved, setSaved] = useState<Saved>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const known = detail.tickets;
  const [limit, setLimit] = useState(String(known.folder_limit));
  const id = useId();
  const save = async (change: { lead_may_add_agents?: boolean; folder_limit?: number }) => {
    setSaved(null);
    setFailed(null);
    try {
      const r = await api.projectSettings(project, { tickets: change });
      if (r.tickets) {
        onSaved({ ...detail, tickets: r.tickets });
        setLimit(String(r.tickets.folder_limit));
      }
      setSaved("saved");
    } catch (err) {
      setFailed(refusalText(t, err));
    }
  };
  const n = Number(limit);
  const limitOk = Number.isInteger(n) && n >= 1 && n <= 8;
  return (
    <section className="panel panel-wide settings-section" aria-labelledby={`${id}-h`}>
      <h2 id={`${id}-h`} className="sheet-title">
        {t("settings_project.conversations")}
      </h2>
      <label className="filter-toggle" htmlFor={`${id}-lead`}>
        <input
          id={`${id}-lead`}
          type="checkbox"
          checked={known.lead_may_add_agents}
          aria-describedby={`${id}-lead-note`}
          onChange={(e) => void save({ lead_may_add_agents: e.target.checked })}
        />
        <span>{t("settings_project.lead_may_add")}</span>
      </label>
      <p id={`${id}-lead-note`} className="thread-record-note">
        {t("settings_project.lead_may_add_note")}
      </p>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          if (limitOk) void save({ folder_limit: n });
        }}
      >
        <label className="field" htmlFor={`${id}-limit`}>
          <span>{t("settings_project.folder_limit")}</span>
          <input
            id={`${id}-limit`}
            type="number"
            inputMode="numeric"
            min={1}
            max={8}
            value={limit}
            aria-describedby={`${id}-limit-note`}
            onChange={(e) => setLimit(e.target.value)}
          />
        </label>
        <div className="action-buttons">
          <button type="submit" className="button button-primary" disabled={!limitOk || n === known.folder_limit}>
            {t("organise.save")}
          </button>
        </div>
      </form>
      <p id={`${id}-limit-note`} className="thread-record-note">
        {t("settings_project.folder_limit_note")}
      </p>
      <Result saved={saved} failed={failed} />
    </section>
  );
}

const NO_TOOLS: Tools = { files: false, notes: false, prs: false, memory: false, partner: false };

/** 007 (research W1, W9.13): the project's workbench tools, each with what it does. Notes are
 *  pinned on files, so the Notes switch is off, with why, while Files is off; turning Files off
 *  turns Notes off with it (said in Files' own help). Below: the last 20 settings changes. */
export function ToolSwitches({ project, detail, onSaved }: { project: string; detail: ProjectDetail; onSaved: (d: ProjectDetail) => void }) {
  const { t } = useTranslation();
  const [saved, setSaved] = useState<Saved>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [changes, setChanges] = useState<SettingsChange[] | null>(null);
  const [changesFailed, setChangesFailed] = useState<string | null>(null);
  const [asked, setAsked] = useState(0);
  const id = useId();
  const tools = detail.tools ?? NO_TOOLS;

  useEffect(() => {
    let live = true;
    api.settingsHistory(project).then(
      (r) => {
        if (!live) return;
        setChanges(r.changes);
        setChangesFailed(null);
      },
      (err: unknown) => live && setChangesFailed(errorText(t, err)),
    );
    return () => {
      live = false;
    };
  }, [project, asked, t]);

  const change = async (name: ToolName, on: boolean) => {
    setSaved(null);
    setFailed(null);
    setBusy(true);
    // Notes cannot stay on without files: both go off together.
    const ask: Partial<Tools> = name === "files" && !on && tools.notes ? { files: false, notes: false } : { [name]: on };
    try {
      const r = await api.projectSettings(project, { tools: ask });
      // What the service saved, never what was asked for: read back when the answer leaves it out.
      const now = r.tools ?? (await api.project(project)).tools ?? NO_TOOLS;
      onSaved({ ...detail, tools: now });
      setSaved("saved");
    } catch (err) {
      setFailed(refusalText(t, err));
    } finally {
      setBusy(false);
      setAsked((n) => n + 1);
    }
  };

  return (
    <section className="panel panel-wide settings-section" aria-labelledby={`${id}-h`}>
      <h2 id={`${id}-h`} className="sheet-title">
        {t("settings_project.tools")}
      </h2>
      <p className="thread-record-note">{t("settings_project.tools_note")}</p>
      <ul className="tool-switches">
        {TOOL_NAMES.map((name) => {
          const off = name === "notes" && !tools.files;
          return (
            <li key={name} className="tool-switch">
              <label className="filter-toggle" htmlFor={`${id}-${name}`}>
                <input
                  id={`${id}-${name}`}
                  type="checkbox"
                  role="switch"
                  checked={tools[name] && !off}
                  disabled={busy || off}
                  aria-describedby={`${id}-${name}-help${off ? ` ${id}-${name}-why` : ""}`}
                  onChange={(e) => void change(name, e.target.checked)}
                />
                <span>{t(`settings_project.tool.${name}`)}</span>
              </label>
              <p id={`${id}-${name}-help`} className="thread-record-note">
                {t(`settings_project.tool_help.${name}`)}
              </p>
              {off && (
                <p id={`${id}-${name}-why`} className="thread-record-note">
                  {t("settings_project.notes_needs_files")}
                </p>
              )}
            </li>
          );
        })}
      </ul>
      <Result saved={saved} failed={failed} />
      <h3 className="settings-subtitle">{t("settings_project.changes")}</h3>
      {changesFailed ? (
        <p className="thread-result" role="alert">
          {changesFailed}
        </p>
      ) : changes === null ? (
        <p className="empty">{t("board.loading")}</p>
      ) : changes.length === 0 ? (
        <p className="empty">{t("settings_project.changes_empty")}</p>
      ) : (
        <SettingsChanges changes={changes} />
      )}
    </section>
  );
}

/** The project's newest settings changes, as the service recorded them: what, to what, who, when. */
function SettingsChanges({ changes }: { changes: SettingsChange[] }) {
  const { t, i18n } = useTranslation();
  const value = (v: unknown) =>
    typeof v === "boolean" ? (
      t(v ? "settings_project.change_on" : "settings_project.change_off")
    ) : typeof v === "number" ? (
      formatCount(v, i18n.language)
    ) : v === null || v === undefined ? (
      t("context.unknown")
    ) : (
      <Ltr value={typeof v === "string" ? v : JSON.stringify(v)} />
    );
  return (
    <table className="settings-changes">
      <thead>
        <tr>
          <th scope="col">{t("settings_project.change_setting")}</th>
          <th scope="col">{t("settings_project.change_value")}</th>
          <th scope="col">{t("settings_project.change_by")}</th>
          <th scope="col">{t("settings_project.change_at")}</th>
        </tr>
      </thead>
      <tbody>
        {changes.map((c, i) => (
          <tr key={`${c.at}-${c.key}-${i}`}>
            {/* A setting the board has no words for is shown by its own name, as an LTR code. */}
            <td>{i18n.exists(`settings_project.change_key.${c.key.replace(/\./g, "_")}`) ? t(`settings_project.change_key.${c.key.replace(/\./g, "_")}`) : <Ltr value={c.key} />}</td>
            <td>{value(c.value)}</td>
            <td>
              <UserName name={c.user} removed={c.user_removed} />
            </td>
            <td>
              <time dateTime={c.at}>{messageTime(c.at, i18n.language)}</time>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

const EMPTY: Preset = { name: "", mode: "normal", model: null, brief: false, side_windows: true };

function Presets({ project, presets, onSaved }: { project: string; presets: Preset[]; onSaved: (p: Preset[]) => void }) {
  const { t } = useTranslation();
  const [editing, setEditing] = useState<{ preset: Preset; existing: string | null } | null>(null);
  const [removing, setRemoving] = useState<string | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const id = useId();
  const remove = async (name: string) => {
    setRemoving(null);
    setFailed(null);
    try {
      onSaved((await api.deletePreset(project, name)).presets);
    } catch (err) {
      setFailed(refusalText(t, err));
    }
  };
  return (
    <section className="panel panel-wide settings-section" aria-labelledby={`${id}-h`}>
      <h2 id={`${id}-h`} className="sheet-title">
        {t("presets.title")}
      </h2>
      <p className="thread-record-note">{t("presets.note")}</p>
      {presets.length === 0 ? (
        <p className="empty">{t("presets.empty")}</p>
      ) : (
        <ul className="preset-list">
          {presets.map((p) => (
            <li key={p.name} className="preset-item">
              <strong>
                <Ltr value={p.name} />
              </strong>
              <PresetDetails preset={p} />
              {removing === p.name ? (
                <Confirm
                  text={t("presets.confirm_delete", { name: p.name })}
                  confirmLabel={t("presets.delete")}
                  onConfirm={() => void remove(p.name)}
                  onCancel={() => setRemoving(null)}
                />
              ) : (
                <div className="action-buttons">
                  <button type="button" className="button" onClick={() => setEditing({ preset: p, existing: p.name })}>
                    {t("presets.edit")}
                  </button>
                  <button type="button" className="button button-danger" onClick={() => setRemoving(p.name)}>
                    {t("presets.delete")}
                  </button>
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
      {editing ? (
        <PresetForm
          project={project}
          start={editing.preset}
          existing={editing.existing}
          onDone={(next) => {
            if (next) onSaved(next);
            setEditing(null);
          }}
        />
      ) : (
        <div className="action-buttons">
          <button type="button" className="button" onClick={() => setEditing({ preset: EMPTY, existing: null })}>
            {t("presets.add")}
          </button>
        </div>
      )}
      {failed && (
        <p className="thread-result" role="alert">
          {failed}
        </p>
      )}
    </section>
  );
}

function PresetForm({
  project,
  start,
  existing,
  onDone,
}: {
  project: string;
  start: Preset;
  existing: string | null;
  onDone: (presets: Preset[] | null) => void;
}) {
  const { t } = useTranslation();
  const [p, setP] = useState<Preset>(start);
  const [failed, setFailed] = useState<string | null>(null);
  const ids = { name: useId(), mode: useId(), model: useId(), brief: useId(), side: useId() };
  const save = async () => {
    setFailed(null);
    try {
      onDone((await api.savePreset(project, { ...p, model: p.model?.trim() || null }, existing)).presets);
    } catch (err) {
      setFailed(refusalText(t, err));
    }
  };
  return (
    <form
      className="preset-form"
      onSubmit={(e) => {
        e.preventDefault();
        void save();
      }}
    >
      <label className="field" htmlFor={ids.name}>
        <span>{t("presets.name")}</span>
        <input
          id={ids.name}
          dir="ltr"
          required
          pattern="[a-z0-9][a-z0-9_-]*"
          aria-describedby={`${ids.name}-hint`}
          value={p.name}
          onChange={(e) => setP({ ...p, name: e.target.value })}
        />
      </label>
      <p id={`${ids.name}-hint`} className="thread-record-note">
        {t("presets.name_hint")}
      </p>
      <label className="field" htmlFor={ids.mode}>
        <span>{t("presets.mode")}</span>
        <select
          id={ids.mode}
          className="select"
          value={p.mode}
          onChange={(e) => setP({ ...p, mode: e.target.value === "plan" ? "plan" : "normal" })}
        >
          <option value="normal">{t("new.mode_normal")}</option>
          <option value="plan">{t("new.mode_plan")}</option>
        </select>
      </label>
      <label className="field" htmlFor={ids.model}>
        <span>{t("presets.model")}</span>
        <input
          id={ids.model}
          dir="ltr"
          value={p.model ?? ""}
          placeholder={t("presets.model_default")}
          onChange={(e) => setP({ ...p, model: e.target.value })}
        />
      </label>
      <label className="filter-toggle" htmlFor={ids.brief}>
        <input id={ids.brief} type="checkbox" checked={p.brief} onChange={(e) => setP({ ...p, brief: e.target.checked })} />
        <span>{t("presets.brief")}</span>
      </label>
      <label className="filter-toggle" htmlFor={ids.side}>
        <input
          id={ids.side}
          type="checkbox"
          checked={p.side_windows}
          onChange={(e) => setP({ ...p, side_windows: e.target.checked })}
        />
        <span>{t("presets.side_windows")}</span>
      </label>
      <div className="action-buttons">
        <button type="submit" className="button button-primary">
          {t("organise.save")}
        </button>
        <button type="button" className="button" onClick={() => onDone(null)}>
          {t("action.cancel")}
        </button>
      </div>
      {failed && (
        <p className="thread-result" role="alert">
          {failed}
        </p>
      )}
    </form>
  );
}

function Members({ project, detail, onSaved }: { project: string; detail: ProjectDetail; onSaved: (d: ProjectDetail) => void }) {
  const { t } = useTranslation();
  const [notice, setNotice] = useState<string | null>(null); // a member whose copies need the notice confirmed
  const [failed, setFailed] = useState<string | null>(null);
  const id = useId();
  const change = async (
    member: string,
    update: { brief?: boolean; worktrees?: boolean; confirm?: boolean; remote_control?: boolean | null },
  ) => {
    setFailed(null);
    try {
      const r = await api.memberSettings(project, member, update);
      onSaved({ ...detail, members: detail.members.map((m) => (m.name === member ? { ...m, ...r } : m)) });
      setNotice(null);
    } catch (err) {
      // Turning separate copies on writes inside the member (Constitution II): said, then confirmed.
      if (err instanceof ApiError && err.code === "worktrees_write_inside_member") setNotice(member);
      else setFailed(refusalText(t, err));
    }
  };
  return (
    <section className="panel panel-wide settings-section" aria-labelledby={`${id}-h`}>
      <h2 id={`${id}-h`} className="sheet-title">
        {t("settings_project.members")}
      </h2>
      <p className="thread-record-note">{t("brief.members_note")}</p>
      <ul className="preset-list">
        {detail.members.map((m) => (
          <li key={m.name} className="preset-item">
            <strong>
              <Ltr value={m.name} />
            </strong>
            <label className="filter-toggle">
              <input type="checkbox" checked={m.brief} onChange={(e) => void change(m.name, { brief: e.target.checked })} />
              <span>{t("settings_project.member_brief")}</span>
            </label>
            <label className="filter-toggle">
              <input
                type="checkbox"
                checked={m.worktrees}
                onChange={(e) => void change(m.name, { worktrees: e.target.checked })}
              />
              <span>{t("settings_project.member_worktrees")}</span>
            </label>
            <label className="field">
              <span>{t("settings_project.member_remote_control")}</span>
              <select
                className="select select-small"
                value={m.remote_control == null ? "project" : m.remote_control ? "on" : "off"}
                onChange={(e) =>
                  void change(m.name, {
                    remote_control: e.target.value === "project" ? null : e.target.value === "on",
                  })
                }
              >
                <option value="project">
                  {t(detail.remote_control ? "settings_project.member_rc_project_on" : "settings_project.member_rc_project_off")}
                </option>
                <option value="on">{t("settings_project.member_rc_on")}</option>
                <option value="off">{t("settings_project.member_rc_off")}</option>
              </select>
            </label>
            {notice === m.name && (
              <Confirm
                text={t("settings_project.worktrees_notice")}
                confirmLabel={t("settings_project.worktrees_confirm")}
                onConfirm={() => void change(m.name, { worktrees: true, confirm: true })}
                onCancel={() => setNotice(null)}
              />
            )}
          </li>
        ))}
      </ul>
      {failed && (
        <p className="thread-result" role="alert">
          {failed}
        </p>
      )}
    </section>
  );
}
