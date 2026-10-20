import { useEffect, useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { api, ApiError, type Preset, type ProjectDetail } from "../api";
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
// edited here too, and ticked per member (FR-051).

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
