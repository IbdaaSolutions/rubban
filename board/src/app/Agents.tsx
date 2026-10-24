import { useCallback, useEffect, useId, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { api, ApiError, type AgentSettings, type AgentsView, type FolderObservation, type LeadSettings, type LiveThread, type OverlapItem } from "../api";
import { BackLink } from "../components/BackLink";
import { Ltr } from "../components/Ltr";
import { countOptions } from "../components/numbers";
import { relativeAge } from "../components/time";
import { AgentEditor, InheritedFiles, type AgentOptions } from "./AgentEditor";
import { changesOf, draftOf, liveRefusal, needs, optionChanges, optionsOf, overlapsOf, seenBefore } from "./agentsRules";
import { Confirm } from "./ConversationActions";
import { ScanFolderPicker } from "./FolderPicker";
import { useLive } from "./live";
import { OverlapNote } from "./OverlapNote";
import { href, projectHref, recordHref } from "./router";
import { setupErrorText } from "./setupErrors";
import { agentOk, baseName, overlapKind, slugify, uniqueName, type AgentDraft } from "./wizardRules";

// A project's agents and its lead (012 US3, US5, US7; FR-013 to FR-019, FR-027, FR-035 to FR-039).
// Everyone signed in reads it; only the owner sees actions, and the service refuses anyone else.
// Every agent's folder is shown as last observed, with when (V): present, missing, unreadable or
// refused, what changed since it was set up, and inherited files not decided yet (excluded until
// kept). Each save carries the revision it was made against: a save after another change (the CLI,
// another browser) is refused and the current settings are shown (FR-016). Archiving or removing
// an agent with a live thread is refused with the threads named and a Stop for each (FR-014); an
// edit of a running agent applies to new threads, and the page says the running one keeps its
// earlier settings.

type T = (key: string, options?: Record<string, unknown>) => string;

type Problem =
  | { kind: "text"; text: string }
  | { kind: "live"; live: ReturnType<typeof liveRefusal> }
  | { kind: "overlap"; items: OverlapItem[]; retry: (confirmed: OverlapItem[]) => Promise<unknown> }
  /** Separate copies write inside the agent's folder (Constitution II): said, then confirmed. */
  | { kind: "worktrees" };

/** One action's state: running, and what refused it. A stale save reloads the page's view. */
function useAction(onStale: () => void, onDone: () => void) {
  const { t } = useTranslation();
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<Problem | null>(null);
  const run = useCallback(
    async (act: (confirmed: OverlapItem[]) => Promise<unknown>, confirmed: OverlapItem[] = []): Promise<boolean> => {
      setBusy(true);
      setProblem(null);
      try {
        await act(confirmed);
        onDone();
        return true;
      } catch (err) {
        if (err instanceof ApiError && err.code === "stale") onStale();
        else if (err instanceof ApiError && err.code === "agent_live") setProblem({ kind: "live", live: liveRefusal(err.params) });
        else if (err instanceof ApiError && err.code === "overlap_unconfirmed") setProblem({ kind: "overlap", items: overlapsOf(err.params), retry: act });
        else if (err instanceof ApiError && err.code === "worktrees_write_inside_member") setProblem({ kind: "worktrees" });
        else setProblem({ kind: "text", text: setupErrorText(t as T, err) });
        return false;
      } finally {
        setBusy(false);
      }
    },
    [t, onStale, onDone],
  );
  return { busy, problem, run, clear: () => setProblem(null) };
}

export function Agents({ project, owner }: { project: string; owner: boolean }) {
  const { t } = useTranslation();
  const [view, setView] = useState<AgentsView | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const [stale, setStale] = useState(false);
  const [asked, setAsked] = useState(0);
  const reload = useCallback(() => setAsked((n) => n + 1), []);
  const onStale = useCallback(() => {
    setStale(true);
    reload();
  }, [reload]);
  const onDone = useCallback(() => {
    setStale(false);
    reload();
  }, [reload]);

  useEffect(() => {
    let live = true;
    api.agents(project).then(
      (v) => {
        if (!live) return;
        setView(v);
        setFailed(null);
      },
      (err: unknown) => live && setFailed(setupErrorText(t as T, err)),
    );
    return () => {
      live = false;
    };
  }, [project, asked, t]);

  const active = view?.agents.filter((a) => a.archived_at === null) ?? [];
  const archived = view?.agents.filter((a) => a.archived_at !== null) ?? [];
  const ctx: Ctx | null = view ? { project, owner, view, onStale, onDone, reload } : null;
  return (
    <section className="thread settings agents-page" aria-labelledby="agents-title">
      <header className="thread-head">
        <BackLink href={owner ? href({ name: "settings", project }) : projectHref(project)}>
          <Ltr value={project} />
        </BackLink>
        <div className="thread-title-block">
          <h1 id="agents-title" className="thread-title">
            {t("agents.title")}
          </h1>
        </div>
      </header>
      <div className="history-body settings-body">
        {!owner && <p className="thread-record-note">{t("agents.read_only")}</p>}
        {stale && (
          <p className="thread-notice notice-block" role="alert">
            {t("agents.stale")}
          </p>
        )}
        {failed && (
          <p className="thread-result" role="alert">
            {failed}
          </p>
        )}
        {ctx === null ? (
          !failed && <p className="empty">{t("board.loading")}</p>
        ) : (
          <>
            <LeadSection ctx={ctx} lead={ctx.view.lead} />
            <section className="panel panel-wide settings-section" aria-labelledby="agents-list-h">
              <h2 id="agents-list-h" className="sheet-title">
                {t("agents.list")}
              </h2>
              {active.length === 0 ? (
                <p className="empty">{t("agents.none")}</p>
              ) : (
                <ul className="agent-cards">
                  {active.map((a) => (
                    <AgentCard key={a.id} ctx={ctx} agent={a} />
                  ))}
                </ul>
              )}
              {owner && <AddAgent ctx={ctx} />}
            </section>
            {archived.length > 0 && (
              <section className="panel panel-wide settings-section" aria-labelledby="agents-archived-h">
                <h2 id="agents-archived-h" className="sheet-title">
                  {t("agents.archived")}
                </h2>
                <ul className="agent-cards">
                  {archived.map((a) => (
                    <ArchivedCard key={a.id} ctx={ctx} agent={a} />
                  ))}
                </ul>
              </section>
            )}
            {owner && (
              <p className="thread-record-note">
                <a className="touch-link" href={href({ name: "settings", project })}>
                  {t("agents.changes_link")}
                </a>
              </p>
            )}
          </>
        )}
      </div>
    </section>
  );
}

interface Ctx {
  project: string;
  owner: boolean;
  view: AgentsView;
  onStale: () => void;
  onDone: () => void;
  /** Read the agents again, as written (after a refused save, which may have applied a part). */
  reload: () => void;
}

/** What the service last saw of a folder, with when; unknown and never-observed said as such. */
export function ObservationLine({ o }: { o: FolderObservation | null }) {
  const { t, i18n } = useTranslation();
  const { serviceNow } = useLive();
  if (o === null) return <p className="thread-record-note observation">{t("agents.not_observed")}</p>;
  const at = o.observed_at ? Date.parse(o.observed_at) : NaN;
  const age = Number.isNaN(at) ? null : relativeAge(Math.max(0, (serviceNow().getTime() - at) / 1000), i18n.language);
  const seen = seenBefore(o);
  return (
    <ul className="signal-list observation" aria-label={t("agents.observed_label")}>
      <li className="chip chip-static chip-marked observation-state" data-state={o.state}>
        <span className="chip-mark" aria-hidden="true">
          {o.state === "present" ? "✓" : o.state === "missing" ? "✕" : "!"}
        </span>
        <span>{t(`agents.folder_state.${o.state}`)}</span>
      </li>
      {o.signals_changed && <li className="chip chip-static">{t("agents.signals_changed")}</li>}
      {o.undecided.length > 0 && <li className="chip chip-static">{t("agents.undecided", countOptions(o.undecided.length, i18n.language))}</li>}
      <li className="chip chip-static">{t(`agents.seen_before.${seen}`)}</li>
      <li className="thread-record-note">
        {age ? t("agents.observed_at", { age }) : t("agents.observed_unknown")} <span className="observation-src">{t("readiness.from.filesystem")}</span>
      </li>
    </ul>
  );
}

/** What refused an action, with the way on: Stop for each live thread (FR-014), the overlap's
 *  three answers (FR-037), or the refusal's own words. */
function ProblemView({
  problem,
  busy,
  onKeep,
  onPickAnother,
  onDrop,
  onStopped,
}: {
  problem: Problem | null;
  busy: boolean;
  onKeep: (items: OverlapItem[]) => void;
  onPickAnother: () => void;
  onDrop?: (agent: string) => void;
  onStopped: () => void;
}) {
  if (problem === null || problem.kind === "worktrees") return null;
  if (problem.kind === "text")
    return (
      <p className="thread-result" role="alert">
        {problem.text}
      </p>
    );
  if (problem.kind === "overlap")
    return (
      <OverlapNote
        busy={busy}
        items={problem.items.map((o, i) => ({
          key: `${o.project}/${o.agent}/${i}`,
          agent: o.agent,
          project: o.project === "" ? null : o.project,
          path: o.path,
          kind: overlapKind(o.subject_path, o.path),
        }))}
        onKeep={() => onKeep(problem.items)}
        onPickAnother={onPickAnother}
        onDrop={onDrop ? (o) => onDrop(o.agent) : undefined}
      />
    );
  return <LiveRefusal live={problem.live} onStopped={onStopped} />;
}

function LiveRefusal({ live, onStopped }: { live: ReturnType<typeof liveRefusal>; onStopped: () => void }) {
  const { t, i18n } = useTranslation();
  return (
    <div className="action-card action-failed" role="alert">
      <p className="action-title">{t("errors.agent_live")}</p>
      {live.threads.length > 0 && (
        <ul className="not-started">
          {live.threads.map((th) => (
            <StopRow key={th.conversation} thread={th} onStopped={onStopped} />
          ))}
        </ul>
      )}
      {live.side_windows.length > 0 && (
        <p className="action-body">
          {t("agents.live_side_windows", countOptions(live.side_windows.length, i18n.language, { names: new Intl.ListFormat(i18n.language).format(live.side_windows) }))}
        </p>
      )}
      {live.requests > 0 && <p className="action-body">{t("agents.live_requests", countOptions(live.requests, i18n.language))}</p>}
      {live.starting && <p className="action-body">{t("agents.live_starting")}</p>}
    </div>
  );
}

function StopRow({ thread, onStopped }: { thread: LiveThread; onStopped: () => void }) {
  const { t } = useTranslation();
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  const stop = async () => {
    setBusy(true);
    setFailed(null);
    try {
      await api.conversationAction(thread.conversation, "stop");
      onStopped();
    } catch (err) {
      setFailed(setupErrorText(t as T, err));
    } finally {
      setBusy(false);
    }
  };
  const label = thread.ref ?? thread.conversation.slice(0, 8);
  return (
    <li>
      <a href={recordHref(thread.conversation)}>
        <Ltr value={label} />
      </a>
      <button type="button" className="button button-danger" disabled={busy} onClick={() => void stop()} aria-label={t("agents.stop_thread", { ref: label })}>
        {t("home.stop")}
      </button>
      {failed && <span className="field-error">{failed}</span>}
    </li>
  );
}

/** A running thread's label: its reference, else its conversation's id, else (a session with no
 *  conversation recorded yet) the agent's own name, so the tag is never an empty circle. */
function ThreadLabel({ th, fallback }: { th: LiveThread; fallback: ReactNode }) {
  const label = th.ref || (th.conversation ? th.conversation.slice(0, 8) : "");
  return label ? <Ltr value={label} /> : <>{fallback}</>;
}

function RunningLine({ live, edited, name }: { live: readonly LiveThread[]; edited: boolean; name: ReactNode }) {
  const { t, i18n } = useTranslation();
  if (live.length === 0) return <p className="thread-record-note">{t("agents.not_running")}</p>;
  return (
    <div className="agent-running">
      <p>{t("agents.running", countOptions(live.length, i18n.language))}</p>
      <ul className="agent-threads">
        {live.map((th, i) => (
          <li key={th.conversation || i}>
            {th.conversation ? (
              <a className="conv-tag agent-thread" href={recordHref(th.conversation)}>
                <ThreadLabel th={th} fallback={name} />
              </a>
            ) : (
              <span className="conv-tag agent-thread">
                <ThreadLabel th={th} fallback={name} />
              </span>
            )}
          </li>
        ))}
      </ul>
      {edited && (
        <p className="thread-notice notice-block" role="status">
          {t("agents.earlier_settings")}
        </p>
      )}
    </div>
  );
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="wizard-fact-row">
      <dt>{label}</dt>
      <dd>{children}</dd>
    </div>
  );
}

// --- one agent ---------------------------------------------------------------------------------

type Mode = null | "edit" | "relocate" | "archive" | "remove";

function AgentCard({ ctx, agent }: { ctx: Ctx; agent: AgentSettings }) {
  const { t, i18n } = useTranslation();
  const id = useId();
  const { project, owner, view } = ctx;
  const [mode, setMode] = useState<Mode>(null);
  const [draft, setDraft] = useState<AgentDraft>(() => draftOf(agent));
  const [opts, setOpts] = useState<AgentOptions>(() => optionsOf(agent));
  const [edited, setEdited] = useState(false);
  const [clear, setClear] = useState(false);
  const { busy, problem, run, clear: clearProblem } = useAction(ctx.onStale, ctx.onDone);
  const n = needs(agent.observation);
  const others = view.agents.filter((a) => a.id !== agent.id && a.archived_at === null).map((a) => a.name);
  const open = (m: Mode) => {
    clearProblem();
    if (m === "edit") {
      setDraft(draftOf(agent));
      setOpts(optionsOf(agent));
    }
    setMode(m);
  };
  // A refused save may still have applied a part (a rename): on any refusal the page reads the
  // agents again, so it shows the state as written. Separate copies write inside the agent's
  // folder: the service asks first (409), and the save is sent again once the owner agrees.
  const save = async (confirm = false) => {
    const changes = { ...changesOf(agent, draft), ...optionChanges(agent, opts) };
    if (Object.keys(changes).length === 0) return setMode(null);
    let appliesNew = false;
    // A rename goes on its own (the service refuses a name sent with other fields): the other
    // changes first, then the name against the revision they left.
    const { name, ...rest } = changes;
    const ok = await run(async () => {
      let revision = view.revision;
      if (Object.keys(rest).length > 0) {
        const r = await api.editAgent(project, agent.id, revision, rest, confirm);
        appliesNew = r.applies_to === "new_threads";
        revision = r.revision ?? revision;
      }
      if (name !== undefined) {
        const r = await api.editAgent(project, agent.id, revision, { name });
        appliesNew = appliesNew || r.applies_to === "new_threads";
      }
    });
    if (ok) {
      setEdited(appliesNew || agent.live.length > 0);
      setMode(null);
    } else ctx.reload();
  };
  const heading = `${id}-h`;
  return (
    <li className="agent-card">
      <section aria-labelledby={heading}>
        <h3 id={heading} className="agent-card-name">
          <Ltr value={agent.name} />
        </h3>
        <dl className="wizard-summary">
          <Fact label={t("agents.folder")}>
            <code className="path">
              <Ltr value={agent.path} />
            </code>
          </Fact>
          <Fact label={t("agent_editor.role")}>{agent.role.trim() ? agent.role : t("wizard.create.no_role")}</Fact>
          <Fact label={t("presets.model")}>{agent.model ? <Ltr value={agent.model} /> : t("presets.model_default")}</Fact>
          <Fact label={t("agents.loads")}>{t("agents.loads_value", countOptions(agent.inherit.length, i18n.language))}</Fact>
        </dl>
        <ObservationLine o={agent.observation} />
        <RunningLine live={agent.live} edited={edited} name={<Ltr value={agent.name} />} />
        {owner && mode === null && (
          <div className="action-buttons">
            <button type="button" className="button" onClick={() => open("edit")}>
              {n.decide ? t("agents.decide") : t("presets.edit")}
            </button>
            {n.relocate && (
              <button type="button" className="button button-primary" onClick={() => open("relocate")}>
                {t("agents.relocate")}
              </button>
            )}
            {n.refresh && (
              <button type="button" className="button" disabled={busy} onClick={() => void run(() => api.refreshAgent(project, agent.id, view.revision))}>
                {t("agents.refresh")}
              </button>
            )}
            <button type="button" className="button" onClick={() => open("archive")}>
              {t("agents.archive")}
            </button>
            <button type="button" className="button button-danger" onClick={() => open("remove")}>
              {t("agents.remove")}
            </button>
          </div>
        )}
        {owner && n.refresh && mode === null && <p className="thread-record-note">{t("agents.refresh_note")}</p>}
        {mode === "edit" && (
          <div className="agent-edit">
            <AgentEditor
              agent={draft}
              otherNames={others}
              onChange={setDraft}
              undecided={agent.observation?.undecided ?? []}
              options={{ value: opts, onChange: setOpts }}
            />
            {agent.live.length > 0 && <p className="thread-record-note">{t("agents.edit_live_note")}</p>}
            {problem?.kind === "worktrees" && (
              <Confirm
                text={t("settings_project.worktrees_notice")}
                confirmLabel={t("settings_project.worktrees_confirm")}
                onConfirm={() => void save(true)}
                onCancel={clearProblem}
              />
            )}
            <div className="action-buttons">
              <button type="button" className="button button-primary" disabled={busy || !agentOk(draft, others)} onClick={() => void save()}>
                {t("organise.save")}
              </button>
              <button type="button" className="button" onClick={() => setMode(null)}>
                {t("action.cancel")}
              </button>
            </div>
          </div>
        )}
        {mode === "relocate" && (
          <div className="agent-edit">
            <p>{t("agents.relocate_note")}</p>
            <ScanFolderPicker
              chooseLabel={t("agents.relocate_here")}
              onPick={(path) =>
                void run((confirmed) => api.relocateAgent(project, agent.id, view.revision, path, confirmed)).then((ok) => ok && setMode(null))
              }
              onCancel={() => setMode(null)}
            />
          </div>
        )}
        {mode === "archive" && (
          <Confirm
            text={t("agents.confirm_archive", { name: agent.name })}
            confirmLabel={t("agents.archive")}
            onConfirm={() => void run(() => api.agentAction(project, agent.id, "archive", view.revision)).then((ok) => ok && setMode(null))}
            onCancel={() => setMode(null)}
          />
        )}
        {mode === "remove" && (
          <RemoveConfirm
            name={agent.name}
            clear={clear}
            setClear={setClear}
            onConfirm={() => void run(() => api.removeAgent(project, agent.id, view.revision, clear)).then((ok) => ok && setMode(null))}
            onCancel={() => setMode(null)}
          />
        )}
        <ProblemView
          problem={problem}
          busy={busy}
          onKeep={(items) => {
            if (problem?.kind === "overlap") void run(problem.retry, items).then((ok) => ok && setMode(null));
          }}
          onPickAnother={() => open("relocate")}
          onStopped={ctx.onDone}
        />
      </section>
    </li>
  );
}

/** Remove (FR-024): out of Rubban's configuration; its records kept (readable, the name held) or
 *  deleted, as the owner chooses. Nothing in its folder is touched. */
function RemoveConfirm({
  name,
  clear,
  setClear,
  onConfirm,
  onCancel,
}: {
  name: string;
  clear: boolean;
  setClear: (v: boolean) => void;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const { t } = useTranslation();
  const id = useId();
  return (
    <Confirm text={t("agents.confirm_remove", { name })} confirmLabel={t("agents.remove")} onConfirm={onConfirm} onCancel={onCancel}>
      <fieldset className="wizard-roots">
        <legend>{t("agents.records")}</legend>
        <label className="wizard-root" htmlFor={`${id}-keep`}>
          <input id={`${id}-keep`} type="radio" name={`${id}-rec`} checked={!clear} onChange={() => setClear(false)} />
          <span>{t("agents.records_keep")}</span>
        </label>
        <label className="wizard-root" htmlFor={`${id}-clear`}>
          <input id={`${id}-clear`} type="radio" name={`${id}-rec`} checked={clear} onChange={() => setClear(true)} />
          <span>{t("agents.records_clear")}</span>
        </label>
      </fieldset>
      <p className="thread-record-note">{t("agents.remove_note")}</p>
    </Confirm>
  );
}

function ArchivedCard({ ctx, agent }: { ctx: Ctx; agent: AgentSettings }) {
  const { t } = useTranslation();
  const id = useId();
  const { project, owner, view } = ctx;
  const [removing, setRemoving] = useState(false);
  const [clear, setClear] = useState(false);
  const { busy, problem, run } = useAction(ctx.onStale, ctx.onDone);
  return (
    <li className="agent-card" data-archived="true">
      <section aria-labelledby={`${id}-h`}>
        <h3 id={`${id}-h`} className="agent-card-name">
          <Ltr value={agent.name} />
        </h3>
        <code className="path">
          <Ltr value={agent.path} />
        </code>
        <p className="thread-record-note">{t("agents.archived_note")}</p>
        {owner && !removing && (
          <div className="action-buttons">
            <button type="button" className="button button-primary" disabled={busy} onClick={() => void run((c) => api.agentAction(project, agent.id, "restore", view.revision, c))}>
              {t("agents.restore")}
            </button>
            <button type="button" className="button button-danger" onClick={() => setRemoving(true)}>
              {t("agents.remove")}
            </button>
          </div>
        )}
        {removing && (
          <RemoveConfirm
            name={agent.name}
            clear={clear}
            setClear={setClear}
            onConfirm={() => void run(() => api.removeAgent(project, agent.id, view.revision, clear)).then((ok) => ok && setRemoving(false))}
            onCancel={() => setRemoving(false)}
          />
        )}
        <ProblemView
          problem={problem}
          busy={busy}
          onKeep={(items) => {
            if (problem?.kind === "overlap") void run(problem.retry, items);
          }}
          onPickAnother={() => undefined}
          onStopped={ctx.onDone}
        />
      </section>
    </li>
  );
}

// --- add an agent (US3; SC-002: no path typed) ---------------------------------------------------

function AddAgent({ ctx }: { ctx: Ctx }) {
  const { t } = useTranslation();
  const { project, view } = ctx;
  const [step, setStep] = useState<"idle" | "pick" | "edit">("idle");
  const [draft, setDraft] = useState<AgentDraft | null>(null);
  const { busy, problem, run, clear } = useAction(ctx.onStale, ctx.onDone);
  const names = view.agents.map((a) => a.name);
  const picked = (path: string) => {
    clear();
    setDraft({
      path,
      name: uniqueName(slugify(baseName(path)), names),
      role: "",
      model: "",
      start_commands: [],
      inherit: [],
      detected: [],
      seen_before: null,
    });
    setStep("edit");
  };
  const add = async () => {
    if (!draft) return;
    const body = {
      name: draft.name,
      path: draft.path,
      role: draft.role,
      model: draft.model.trim() === "" ? null : draft.model.trim(),
      start_commands: draft.start_commands,
      inherit: draft.inherit,
      detected: draft.detected,
    };
    const ok = await run((confirmed) => api.addAgent(project, view.revision, body, confirmed));
    if (ok) {
      setStep("idle");
      setDraft(null);
    }
  };
  return (
    <div className="agent-add">
      {step === "idle" && (
        <div className="action-buttons">
          <button type="button" className="button button-primary" onClick={() => setStep("pick")}>
            {t("agents.add")}
          </button>
        </div>
      )}
      {step === "pick" && <ScanFolderPicker chooseLabel={t("agents.add_here")} onPick={picked} onCancel={() => setStep("idle")} />}
      {step === "edit" && draft && (
        <>
          <AgentEditor agent={draft} otherNames={names} onChange={setDraft} />
          <div className="action-buttons">
            <button type="button" className="button button-primary" disabled={busy || !agentOk(draft, names)} onClick={() => void add()}>
              {t("agents.add")}
            </button>
            <button type="button" className="button" onClick={() => setStep("idle")}>
              {t("action.cancel")}
            </button>
          </div>
        </>
      )}
      <ProblemView
        problem={problem}
        busy={busy}
        onKeep={(items) => {
          if (problem?.kind === "overlap") void run(problem.retry, items).then((ok) => ok && setStep("idle"));
        }}
        onPickAnother={() => setStep("pick")}
        onStopped={ctx.onDone}
      />
    </div>
  );
}

// --- the lead (US7, FR-019, FR-035 to FR-039) ----------------------------------------------------

function LeadSection({ ctx, lead }: { ctx: Ctx; lead: LeadSettings }) {
  const { t } = useTranslation();
  const id = useId();
  const { project, owner, view } = ctx;
  const [picking, setPicking] = useState(false);
  const [wanted, setWanted] = useState<string | null>(null); // the folder asked for, while an overlap is answered
  const [model, setModel] = useState(lead.model ?? "");
  const { busy, problem, run, clear } = useAction(ctx.onStale, ctx.onDone);
  const set = (changes: Parameters<typeof api.setLead>[2]) => run((confirmed) => api.setLead(project, view.revision, { ...changes, ...(confirmed.length ? { overlap_confirmed: confirmed } : {}) }));
  const chosen = lead.folder_kind === "chosen" && lead.folder !== null;
  // "Drop the agent" for an agent of this project: archived (kept, restorable), never removed;
  // then the folder is asked for again, against the revision the archive left.
  const drop = (name: string) => {
    const a = view.agents.find((x) => x.name === name);
    if (!a || wanted === null) return;
    void run(async () => {
      const r = await api.agentAction(project, a.id, "archive", view.revision);
      await api.setLead(project, r.revision ?? view.revision, { folder: wanted });
    });
  };
  return (
    <section className="panel panel-wide settings-section" aria-labelledby={`${id}-h`}>
      <h2 id={`${id}-h`} className="sheet-title">
        {t("room.lead")}
      </h2>
      <dl className="wizard-summary">
        <Fact label={t("agents.lead_state")}>{t(lead.enabled ? "presets.on" : "presets.off")}</Fact>
        <Fact label={t("wizard.lead.folder")}>
          {chosen ? (
            <code className="path">
              <Ltr value={lead.folder ?? ""} />
            </code>
          ) : (
            t("wizard.lead.where_rubban")
          )}
        </Fact>
        <Fact label={t("presets.model")}>{lead.model ? <Ltr value={lead.model} /> : t("presets.model_default")}</Fact>
      </dl>
      {chosen && <ObservationLine o={lead.observation} />}
      {chosen && <p className="thread-record-note">{t("agents.lead_plans_not_shown")}</p>}
      <RunningLine live={lead.live ?? []} edited={false} name={t("room.lead")} />
      {owner && (
        <>
          <label className="filter-toggle" htmlFor={`${id}-on`}>
            <input id={`${id}-on`} type="checkbox" checked={lead.enabled} disabled={busy} onChange={(e) => void set({ enabled: e.target.checked })} />
            <span>{t("wizard.lead.enabled")}</span>
          </label>
          <form
            className="field"
            onSubmit={(e) => {
              e.preventDefault();
              void set({ model: model.trim() === "" ? null : model.trim() });
            }}
          >
            <label htmlFor={`${id}-model`}>{t("presets.model")}</label>
            <input id={`${id}-model`} dir="ltr" autoCapitalize="none" spellCheck={false} value={model} placeholder={t("presets.model_default")} onChange={(e) => setModel(e.target.value)} />
            <div className="action-buttons">
              <button type="submit" className="button" disabled={busy || model.trim() === (lead.model ?? "")}>
                {t("organise.save")}
              </button>
            </div>
          </form>
          {!picking && (
            <div className="action-buttons">
              <button
                type="button"
                className="button"
                onClick={() => {
                  clear();
                  setPicking(true);
                }}
              >
                {t("agents.lead_choose_folder")}
              </button>
              {chosen && (
                <button type="button" className="button" disabled={busy} onClick={() => void set({ folder: null })}>
                  {t("agents.lead_use_rubban")}
                </button>
              )}
            </div>
          )}
          {picking && (
            <ScanFolderPicker
              chooseLabel={t("wizard.lead.use_folder")}
              onPick={(path) => {
                setPicking(false);
                setWanted(path);
                void run((confirmed) => api.setLead(project, view.revision, { folder: path, ...(confirmed.length ? { overlap_confirmed: confirmed } : {}) }));
              }}
              onCancel={() => setPicking(false)}
            />
          )}
          {chosen && lead.folder && (
            <InheritedFiles folder={lead.folder} kept={lead.inherit} undecided={lead.observation?.undecided ?? []} onKeep={(inherit) => void set({ inherit })} />
          )}
        </>
      )}
      <ProblemView
        problem={problem}
        busy={busy}
        onKeep={(items) => {
          if (problem?.kind === "overlap") void run(problem.retry, items);
        }}
        onPickAnother={() => {
          clear();
          setPicking(true);
        }}
        onDrop={drop}
        onStopped={ctx.onDone}
      />
    </section>
  );
}
