import { useCallback, useEffect, useId, useMemo, useRef, useState, type ReactNode, type RefObject } from "react";
import { useTranslation } from "react-i18next";

import { api, ApiError, type Candidate, type OverlapItem, type Readiness, type ReadinessCheck, type ScanFolder, type ScanResult } from "../api";
import { Ltr } from "../components/Ltr";
import { countOptions, formatCount } from "../components/numbers";
import { relativeAge } from "../components/time";
import { AgentEditor, InheritedFiles } from "./AgentEditor";
import { OverlapNote } from "./OverlapNote";
import { Confirm } from "./ConversationActions";
import { AddScanFolder, FolderPicker, Signals } from "./FolderPicker";
import { notStarted, outcomeText, type Missed } from "./Home";
import { useLive } from "./live";
import { homeHref, openProjectHref } from "./router";
import { setupErrorText } from "./setupErrors";
import {
  clearDraft,
  dropFolder,
  emptyDraft,
  FOLDER_LIMIT,
  hasSomeone,
  loadDraft,
  mergeFound,
  onlyInside,
  projectProblems,
  requestBody,
  rootChoices,
  routeRefusal,
  saveDraft,
  stepOk,
  STEPS,
  suggestRoot,
  agentHere,
  isLeadFolder,
  leadHere,
  untick,
  withSuggestions,
  derivePrefix,
  agentsOk,
  dropForLead,
  keepBoth,
  keptAtLeadStep,
  unresolvedLeadOverlaps,
  withLeadFolder,
  type ProjectField,
  type Route,
  type Step,
  type WizardDraft,
} from "./wizardRules";

// The setup wizard (012 US2, FR-004 to FR-012, research R12): the owner's way to a new project,
// on the first start (after the setup link's account) and from Home's Add project. Steps:
// readiness, scan folders, agents ticked, each agent reviewed, the lead (Rubban's own folder for
// now; a chosen folder is Phase 5), the project (name, root, prefix and the settings of FR-010a),
// and Create. Every step can be revisited before Create; the draft stays in this browser only
// (wizardRules.ts, FR-008) and nothing about the project is written before Create (FR-009). Typing a
// path is needed only to add a scan folder; everything else is picked from what the board found.

type T = (key: string, options?: Record<string, unknown>) => string;
type FieldErrors = Partial<Record<ProjectField, string>>;
type SetDraft = (change: (d: WizardDraft) => WizardDraft) => void;
/** Where the focus goes after Create sent the owner back: the refused project field, or the
 *  refused agent (its field when the service named one). Otherwise the step's heading. */
type Focus = { field: ProjectField } | { agent: string; field: string };

export function Wizard({ user }: { user: string }) {
  const { t, i18n } = useTranslation();
  const { projects } = useLive();
  // The draft, and how many agents the last look at the scan folders unticked (their folder is
  // no longer one Rubban may look inside), said until the owner moves on.
  const [state, setState] = useState<{ draft: WizardDraft; dropped: number }>(() => ({ draft: loadDraft(user) ?? emptyDraft(), dropped: 0 }));
  const draft = state.draft;
  const [created, setCreated] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<FieldErrors>({});
  const [notice, setNotice] = useState<string[] | null>(null); // why Create sent the owner back here
  const [focus, setFocus] = useState<Focus | null>(null);
  const [scanFolders, setScanFolders] = useState<ScanFolder[] | null>(null);
  const [foldersFailed, setFoldersFailed] = useState<string | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const moved = useRef(false);
  // The projects the board sees: a name one of them has is refused at the field (the service
  // still decides at Create, knowing the archived and removed ones too).
  const taken = useMemo(() => (projects ?? []).map((p) => p.project), [projects]);

  const setDraft: SetDraft = useCallback((change) => setState((s) => ({ ...s, draft: change(s.draft) })), []);
  // FR-008: every change is kept on this device until Create; nothing is sent before it.
  useEffect(() => {
    if (created === null) saveDraft(user, draft);
  }, [user, draft, created]);

  // Review E2: only what lies inside the scan folders stays in the draft, after a removal and
  // after a reload whose draft still holds a folder that is no longer one of them.
  const prune = useCallback(
    (folders: readonly string[]) =>
      setState((s) => {
        const r = onlyInside(s.draft, folders);
        return r.draft === s.draft ? s : { draft: r.draft, dropped: s.dropped + r.dropped.length };
      }),
    [],
  );
  const loadFolders = useCallback(() => {
    api.scanFolders().then(
      (f) => {
        setScanFolders(f);
        setFoldersFailed(null);
        prune(f.map((x) => x.path));
      },
      (err: unknown) => setFoldersFailed(setupErrorText(t, err)),
    );
  }, [t, prune]);
  useEffect(loadFolders, [loadFolders]);
  const removed = (folder: string) => {
    prune((scanFolders ?? []).map((f) => f.path).filter((f) => f !== folder));
    loadFolders();
  };

  const index = STEPS.indexOf(draft.step);
  const go = (step: Step) => {
    moved.current = true;
    setNotice(null);
    setFocus(null);
    setState((s) => ({ draft: withSuggestions({ ...s.draft, step }), dropped: 0 }));
  };
  // A new step takes the focus to its heading, so a screen reader and the keyboard start there;
  // after a refusal, the field or agent it names takes it instead (that step's own effect).
  useEffect(() => {
    if (moved.current && focus === null) heading.current?.focus();
    moved.current = false;
  }, [draft.step, created, focus]);

  const onCreated = (name: string) => {
    clearDraft(user);
    moved.current = true;
    setCreated(name);
  };
  // Create was refused for something another step fixes: there, said, with the focus on it.
  const refused = (route: Exclude<Route, { to: "here" }>, text: string) => {
    setFieldErrors(route.to === "project" ? { [route.field]: text } : {});
    go(route.to);
    if (route.to === "project") setFocus({ field: route.field });
    else if (route.to === "review") {
      setNotice(route.agent ? [t("wizard.review.refused", { agent: route.agent.name }), text] : [text]);
      if (route.agent) setFocus({ agent: route.agent.path, field: route.field ?? "" });
    } else if (route.why === "outside") {
      setNotice([t("wizard.create.outside_scan_folders")]);
      loadFolders(); // the folders as they are now: what is outside them leaves the draft
    } else {
      const { agent, path } = route;
      setDraft((d) => dropFolder(d, agent.path));
      setNotice([t("wizard.create.path_changed_agent", { agent: agent.name, path })]);
    }
  };

  return (
    <section className="thread wizard" aria-labelledby="wizard-title">
      <header className="thread-head">
        <div className="thread-title-block">
          <h1 id="wizard-title" className="thread-title">
            {t("home.add_project")}
          </h1>
        </div>
      </header>
      <div className="history-body wizard-body">
        {created !== null ? (
          <Done name={created} heading={heading} />
        ) : (
          <>
            <Progress current={draft.step} onGo={go} />
            <h2 ref={heading} tabIndex={-1} className="wizard-step-title">
              {t("wizard.progress", {
                n: formatCount(index + 1, i18n.language),
                count: formatCount(STEPS.length, i18n.language),
                step: t(`wizard.step.${draft.step}`),
              })}
            </h2>
            {notice && (
              <div className="thread-result wizard-notice" role="alert">
                {notice.map((line, i) => (
                  <p key={i}>{line}</p>
                ))}
              </div>
            )}
            {state.dropped > 0 && (
              <p className="thread-notice notice-block" role="status">
                {t("wizard.agents.dropped", countOptions(state.dropped, i18n.language))}
              </p>
            )}
            {foldersFailed && (
              <p className="thread-result" role="alert">
                {foldersFailed}
              </p>
            )}
            {draft.step === "readiness" && <StepReadiness />}
            {draft.step === "folders" && (
              <StepFolders draft={draft} setDraft={setDraft} folders={scanFolders} reload={loadFolders} onRemoved={removed} />
            )}
            {draft.step === "agents" && <StepAgents draft={draft} setDraft={setDraft} onFolders={() => go("folders")} />}
            {draft.step === "review" && <StepReview draft={draft} setDraft={setDraft} focus={focus && "agent" in focus ? focus : null} />}
            {draft.step === "lead" && <StepLead draft={draft} setDraft={setDraft} folders={scanFolders ?? []} />}
            {draft.step === "project" && (
              <StepProject
                draft={draft}
                setDraft={setDraft}
                folders={scanFolders ?? []}
                taken={taken}
                errors={fieldErrors}
                focus={focus && "field" in focus && !("agent" in focus) ? focus.field : null}
                clearError={(f) => setFieldErrors((e) => ({ ...e, [f]: undefined }))}
              />
            )}
            {draft.step === "create" && <StepCreate draft={draft} taken={taken} onCreated={onCreated} onRefused={refused} />}
            <StepNav draft={draft} taken={taken} onGo={go} />
          </>
        )}
      </div>
    </section>
  );
}

/** Where the owner is among the steps; the ones already passed can be opened again (FR-008).
 *  The current one says so in words (aria-current and its marker), never by colour alone. */
function Progress({ current, onGo }: { current: Step; onGo: (s: Step) => void }) {
  const { t } = useTranslation();
  const at = STEPS.indexOf(current);
  return (
    <nav className="wizard-progress" aria-label={t("wizard.steps")}>
      <ol>
        {STEPS.map((s, i) => (
          <li key={s} className="wizard-progress-item" data-state={i < at ? "done" : i === at ? "current" : "ahead"}>
            {i < at ? (
              <button type="button" className="button button-quiet" onClick={() => onGo(s)}>
                {t(`wizard.step.${s}`)}
              </button>
            ) : (
              <span aria-current={i === at ? "step" : undefined}>{t(`wizard.step.${s}`)}</span>
            )}
          </li>
        ))}
      </ol>
    </nav>
  );
}

/** Back and Next; Next says why it cannot go on yet. Create is the last step's own button. */
function StepNav({ draft, taken, onGo }: { draft: WizardDraft; taken: readonly string[]; onGo: (s: Step) => void }) {
  const { t } = useTranslation();
  const i = STEPS.indexOf(draft.step);
  const prev = STEPS[i - 1];
  const next = STEPS[i + 1];
  const ok = stepOk(draft, draft.step, taken);
  const why = !hasSomeone(draft) ? "wizard.need_someone" : !agentsOk(draft.agents) ? "wizard.fix_agents" : "wizard.fix_fields";
  return (
    <div className="wizard-nav">
      {!ok && next && (
        <p id="wizard-blocked" className="thread-notice notice-block" role="status">
          {t(why)}
        </p>
      )}
      <div className="action-buttons">
        {prev && (
          <button type="button" className="button" onClick={() => onGo(prev)}>
            {t("wizard.back")}
          </button>
        )}
        {next && (
          <button
            type="button"
            className="button button-primary"
            disabled={!ok}
            aria-describedby={!ok ? "wizard-blocked" : undefined}
            onClick={() => onGo(next)}
          >
            {t("wizard.next")}
          </button>
        )}
      </div>
    </div>
  );
}

// --- readiness (US2 step 2, research R8) --------------------------------------------------------

export const RESULT_MARK: Record<string, string> = { found: "✓", too_old: "!", missing: "✕", unknown: "?" };

function StepReadiness() {
  const { t, i18n } = useTranslation();
  const { serviceNow } = useLive();
  const [asked, setAsked] = useState(0);
  // Each check's own answer: "Check again" shows the new one, never the last one as if new (V).
  const [got, setGot] = useState<{ asked: number; report: Readiness | null; failed: string | null } | null>(null);
  useEffect(() => {
    let live = true;
    api.readiness().then(
      (report) => live && setGot({ asked, report, failed: null }),
      (err: unknown) => live && setGot({ asked, report: null, failed: setupErrorText(t, err) }),
    );
    return () => {
      live = false;
    };
  }, [asked, t]);
  const report = got?.asked === asked ? got.report : null;
  const failed = got?.asked === asked ? got.failed : null;
  const age = (iso: string | undefined) => {
    const at = iso ? Date.parse(iso) : NaN;
    return Number.isNaN(at) ? null : relativeAge(Math.max(0, (serviceNow().getTime() - at) / 1000), i18n.language);
  };
  return (
    <div className="wizard-step">
      <p>{t("wizard.readiness.note")}</p>
      {failed && (
        <p className="thread-result" role="alert">
          {failed}
        </p>
      )}
      {report === null && !failed && (
        <p className="thread-record-note" role="status">
          {t("wizard.readiness.checking")}
        </p>
      )}
      {report?.groups.map((g) => (
        <section key={g.group} className="readiness-group" aria-labelledby={`readiness-${g.group}`}>
          <h3 id={`readiness-${g.group}`} className="wizard-subtitle">
            {t(`wizard.readiness.group.${g.group}`, { defaultValue: g.group })}
          </h3>
          <ul className="readiness-list">
            {g.checks.map((c) => (
              <ReadinessLine key={c.id} check={c} age={age(c.checked_at ?? report.checked_at)} />
            ))}
          </ul>
        </section>
      ))}
      <div className="action-buttons">
        <button type="button" className="button" disabled={report === null && !failed} onClick={() => setAsked((n) => n + 1)}>
          {t("wizard.readiness.again")}
        </button>
      </div>
    </div>
  );
}

export function ReadinessLine({ check, age }: { check: ReadinessCheck; age: string | null }) {
  const { t } = useTranslation();
  const isBoard = check.id === "listen";
  const result = isBoard
    ? t(`wizard.readiness.mode.${check.mode ?? "unknown"}`, { defaultValue: t("wizard.readiness.result.unknown") })
    : t(`wizard.readiness.result.${check.result}`, { found: check.found ?? "", needed: check.needed ?? "" });
  const source = isBoard
    ? t(`wizard.readiness.from.${check.source}`, { defaultValue: t("display.unknown") })
    : t("wizard.readiness.from_command", { command: check.source });
  return (
    <li className="readiness-line" data-result={check.result}>
      <span className="readiness-mark" aria-hidden="true">
        {RESULT_MARK[check.result] ?? "?"}
      </span>
      <span className="readiness-what">
        <strong>{isBoard ? t("wizard.readiness.check.listen") : <Ltr value={check.id} />}</strong>
        <span>{result}</span>
        {isBoard && check.address && (
          <code className="path">
            <Ltr value={check.address} />
          </code>
        )}
        <span className="thread-record-note">{age ? t("wizard.readiness.seen", { source, age }) : source}</span>
      </span>
    </li>
  );
}

// --- scan folders (US2 step 3, FR-004 to FR-006) ------------------------------------------------

function StepFolders({
  draft,
  setDraft,
  folders,
  reload,
  onRemoved,
}: {
  draft: WizardDraft;
  setDraft: SetDraft;
  folders: ScanFolder[] | null;
  reload: () => void;
  /** A scan folder is gone: what lies only inside it leaves the draft (review E2). */
  onRemoved: (folder: string) => void;
}) {
  const { t, i18n } = useTranslation();
  const id = useId();
  const [scans, setScans] = useState<Record<string, ScanResult>>({});
  const [scanning, setScanning] = useState<string | null>(null);
  const [scanFailed, setScanFailed] = useState<Record<string, string>>({});
  const [browsing, setBrowsing] = useState<string | null>(null);
  const [removing, setRemoving] = useState<string | null>(null);
  const [folded, setFolded] = useState(false);

  const scan = async (holder: string, folder: string) => {
    setBrowsing(null);
    setScanning(holder);
    setScanFailed((s) => ({ ...s, [holder]: "" }));
    try {
      const r = await api.scan(folder, folded);
      setScans((s) => ({ ...s, [holder]: r }));
      setDraft((d) => ({ ...d, found: mergeFound(d.found, r.candidates) }));
    } catch (err) {
      setScanFailed((s) => ({ ...s, [holder]: setupErrorText(t, err) }));
    } finally {
      setScanning(null);
    }
  };
  const remove = async (folder: string) => {
    setRemoving(null);
    try {
      await api.removeScanFolder(folder);
      setScans((s) => Object.fromEntries(Object.entries(s).filter(([k]) => k !== folder)));
      onRemoved(folder);
    } catch (err) {
      setScanFailed((s) => ({ ...s, [folder]: setupErrorText(t, err) }));
    }
  };

  return (
    <div className="wizard-step">
      <p>{t("wizard.folders.note")}</p>
      <AddScanFolder onAdded={reload} />
      <label className="filter-toggle" htmlFor={`${id}-folded`}>
        <input id={`${id}-folded`} type="checkbox" checked={folded} aria-describedby={`${id}-folded-note`} onChange={(e) => setFolded(e.target.checked)} />
        <span>{t("wizard.folders.show_folded")}</span>
      </label>
      <p id={`${id}-folded-note`} className="thread-record-note">
        {t("wizard.folders.show_folded_note")}
      </p>
      {folders === null ? (
        <p className="thread-record-note" role="status">
          {t("board.loading")}
        </p>
      ) : folders.length === 0 ? (
        <p className="thread-record-note">{t("wizard.folders.none")}</p>
      ) : (
        <ul className="scan-folders" aria-label={t("wizard.folders.list")}>
          {folders.map((f) => {
            const result = scans[f.path];
            const failed = scanFailed[f.path];
            return (
              <li key={f.path} className="scan-folder">
                <code className="path">
                  <Ltr value={f.path} />
                </code>
                {removing === f.path ? (
                  <Confirm
                    text={t("wizard.folders.confirm_remove", { path: f.path })}
                    confirmLabel={t("wizard.folders.remove")}
                    onConfirm={() => void remove(f.path)}
                    onCancel={() => setRemoving(null)}
                  />
                ) : (
                  <div className="action-buttons">
                    <button type="button" className="button button-primary" disabled={scanning !== null} onClick={() => void scan(f.path, f.path)}>
                      {t(scanning === f.path ? "wizard.folders.scanning" : "wizard.folders.scan")}
                    </button>
                    <button type="button" className="button" onClick={() => setBrowsing(browsing === f.path ? null : f.path)} aria-expanded={browsing === f.path}>
                      {t("wizard.folders.browse")}
                    </button>
                    <button type="button" className="button button-quiet" onClick={() => setRemoving(f.path)}>
                      {t("wizard.folders.remove")}
                    </button>
                  </div>
                )}
                {browsing === f.path && (
                  <FolderPicker
                    root={f.path}
                    chooseLabel={t("wizard.folders.scan_here")}
                    onPick={(p) => void scan(f.path, p)}
                    onCancel={() => setBrowsing(null)}
                  />
                )}
                {scanning === f.path && (
                  <p className="thread-record-note" role="status">
                    {t("wizard.folders.scanning")}
                  </p>
                )}
                {failed && (
                  <p className="thread-result" role="alert">
                    {failed}
                  </p>
                )}
                {result && <ScanSummary result={result} />}
              </li>
            );
          })}
        </ul>
      )}
      {draft.found.length > 0 && (
        <p className="thread-record-note" role="status">
          {t("wizard.folders.found_total", countOptions(draft.found.length, i18n.language))}
        </p>
      )}
    </div>
  );
}

/** Folders a scan could not read, listed at once up to this many; more are counted, with a
 *  toggle that lists them all (a large folder can have hundreds). */
export const ENTRIES_SHOWN = 3;

/** What one scan saw: how many folders, whether it stopped early and at which bound (FR-006),
 *  and every folder it could not read, as such (FR-004). */
export function ScanSummary({ result }: { result: ScanResult }) {
  const { t, i18n } = useTranslation();
  const id = useId();
  const [open, setOpen] = useState(false);
  const many = result.entries.length > ENTRIES_SHOWN;
  return (
    <div className="scan-summary">
      <p role="status">{t("wizard.scan.found", countOptions(result.candidates.length, i18n.language, { folder: result.folder }))}</p>
      {result.status === "stopped_early" && (
        <p className="thread-notice notice-block">{t(`wizard.scan.stopped.${result.bound ?? "time"}`)}</p>
      )}
      {many && (
        <p className="scan-entries-count">
          <span>{t("wizard.scan.entries_count", countOptions(result.entries.length, i18n.language))}</span>{" "}
          <button
            type="button"
            className="button button-quiet"
            aria-expanded={open}
            aria-controls={open ? `${id}-entries` : undefined}
            onClick={() => setOpen((o) => !o)}
          >
            {t(open ? "wizard.scan.hide_entries" : "wizard.scan.show_entries")}
          </button>
        </p>
      )}
      {result.entries.length > 0 && (!many || open) && (
        <ul id={`${id}-entries`} className="scan-entries">
          {result.entries.map((e) => (
            <li key={e.path}>{t(`wizard.scan.entry.${e.state}`, { path: e.path })}</li>
          ))}
        </ul>
      )}
    </div>
  );
}

// --- agents ticked (US2 step 4) -----------------------------------------------------------------

function StepAgents({ draft, setDraft, onFolders }: { draft: WizardDraft; setDraft: SetDraft; onFolders: () => void }) {
  const { t, i18n } = useTranslation();
  const id = useId();
  const chosen = new Set(draft.agents.map((a) => a.path));
  const found = [...draft.found].sort((a, b) => (a.path < b.path ? -1 : a.path > b.path ? 1 : 0));
  // Ticking the lead's folder makes it an agent instead (a folder is one or the other here).
  const toggle = (c: Candidate, on: boolean) => setDraft((d) => (on ? agentHere(d, c) : dropForLead(d, c.path)));
  return (
    <div className="wizard-step">
      <p>{t("wizard.agents.note")}</p>
      {found.length > 0 && <p className="thread-record-note">{t("wizard.agents.lead_note")}</p>}
      {found.length === 0 ? (
        <div className="thread-notice notice-block">
          <p>{t("wizard.agents.none")}</p>
          <button type="button" className="button" onClick={onFolders}>
            {t("wizard.step.folders")}
          </button>
        </div>
      ) : (
        <>
          <p className="thread-record-note" role="status">
            {t("wizard.agents.chosen", countOptions(draft.agents.length, i18n.language))}
          </p>
          <ul className="candidate-list" aria-label={t("wizard.agents.list")}>
            {found.map((c, i) => {
              const lead = isLeadFolder(draft, c.path);
              return (
              <li key={c.path} className="candidate" data-inside={c.inside ? "true" : undefined} data-lead={lead ? "true" : undefined}>
                <div className="candidate-head">
                  <label className="candidate-pick" htmlFor={`${id}-${i}`}>
                    <input
                      id={`${id}-${i}`}
                      type="checkbox"
                      checked={chosen.has(c.path)}
                      aria-describedby={`${id}-${i}-what`}
                      onChange={(e) => toggle(c, e.target.checked)}
                    />
                    <span id={`${id}-${i}-name`} className="candidate-name">
                      <Ltr value={c.name} />
                    </span>
                  </label>
                  {lead ? (
                    <button type="button" className="button button-quiet" aria-describedby={`${id}-${i}-name`} onClick={() => setDraft((d) => agentHere(d, c))}>
                      {t("wizard.agents.use_as_agent")}
                    </button>
                  ) : (
                    <button type="button" className="button" aria-describedby={`${id}-${i}-name`} onClick={() => setDraft((d) => leadHere(d, c.path))}>
                      {t("wizard.agents.use_as_lead")}
                    </button>
                  )}
                </div>
                {lead && (
                  <p className="candidate-lead-mark">
                    {t("wizard.agents.lead_mark")}
                  </p>
                )}
                <div id={`${id}-${i}-what`} className="candidate-what">
                  <code className="path">
                    <Ltr value={c.path} />
                  </code>
                  {c.signals.length > 0 && <Signals signals={c.signals} />}
                  {c.inside && <span className="thread-record-note">{t("wizard.agents.inside", { path: c.inside })}</span>}
                  {(c.already_in ?? []).map((a) => (
                    <span key={`${a.project}/${a.agent}`} className="thread-record-note">
                      {t("wizard.agents.already_in", { project: a.project, agent: a.agent })}
                    </span>
                  ))}
                  {!c.seen_before && <span className="thread-record-note">{t("wizard.agents.never_opened")}</span>}
                </div>
              </li>
              );
            })}
          </ul>
        </>
      )}
    </div>
  );
}

// --- each agent reviewed (US2 step 4, FR-011 to FR-013) ------------------------------------------

function StepReview({ draft, setDraft, focus }: { draft: WizardDraft; setDraft: SetDraft; focus: { agent: string; field: string } | null }) {
  const { t } = useTranslation();
  if (draft.agents.length === 0) return <p className="wizard-step">{t("wizard.review.none")}</p>;
  return (
    <div className="wizard-step">
      <p>{t("wizard.review.note")}</p>
      {draft.agents.map((a, i) => (
        <AgentEditor
          key={a.path}
          agent={a}
          otherNames={draft.agents.filter((_, j) => j !== i).map((o) => o.name)}
          onChange={(next) => setDraft((d) => ({ ...d, agents: d.agents.map((o) => (o.path === a.path ? next : o)) }))}
          onRemove={() => setDraft((d) => untick(d, a.path))}
          focus={focus?.agent === a.path ? focus.field : null}
        />
      ))}
    </div>
  );
}

// --- the lead (US2 step 5, US7: FR-035 to FR-038) ---------------------------------------------

function StepLead({ draft, setDraft, folders }: { draft: WizardDraft; setDraft: SetDraft; folders: ScanFolder[] }) {
  const { t } = useTranslation();
  const id = useId();
  const on = draft.project.lead_enabled;
  const chosen = draft.project.lead_folder;
  // "A folder I choose" before one is chosen: the picker is open, nothing is in the draft yet.
  const [choosing, setChoosing] = useState(false);
  const [browsing, setBrowsing] = useState<string | null>(null);
  const mode = chosen !== null || choosing ? "chosen" : "rubban";
  const open = mode === "chosen" && (chosen === null || choosing);
  const pick = (path: string) => {
    setDraft((d) => withLeadFolder(d, path));
    setChoosing(false);
    setBrowsing(null);
  };
  const overlaps = unresolvedLeadOverlaps(draft);
  return (
    <div className="wizard-step">
      <label className="filter-toggle" htmlFor={`${id}-lead`}>
        <input
          id={`${id}-lead`}
          type="checkbox"
          checked={on}
          aria-describedby={`${id}-lead-note`}
          onChange={(e) => setDraft((d) => ({ ...d, project: { ...d.project, lead_enabled: e.target.checked } }))}
        />
        <span>{t("wizard.lead.enabled")}</span>
      </label>
      <p id={`${id}-lead-note`} className="thread-record-note">
        {t("wizard.lead.note")}
      </p>
      {on && (
        <fieldset className="wizard-roots lead-where">
          <legend>{t("wizard.lead.folder")}</legend>
          <label className="wizard-root" htmlFor={`${id}-rubban`}>
            <input
              id={`${id}-rubban`}
              type="radio"
              name={`${id}-where`}
              checked={mode === "rubban"}
              aria-describedby={`${id}-rubban-note`}
              onChange={() => {
                setChoosing(false);
                setDraft((d) => withLeadFolder(d, null));
              }}
            />
            <span>{t("wizard.lead.where_rubban")}</span>
          </label>
          <p id={`${id}-rubban-note`} className="thread-record-note">
            {t("wizard.lead.folder_rubban")}
          </p>
          <label className="wizard-root" htmlFor={`${id}-chosen`}>
            <input
              id={`${id}-chosen`}
              type="radio"
              name={`${id}-where`}
              checked={mode === "chosen"}
              aria-describedby={`${id}-chosen-note`}
              onChange={() => setChoosing(true)}
            />
            <span>{t("wizard.lead.where_chosen")}</span>
          </label>
          <p id={`${id}-chosen-note`} className="thread-record-note">
            {t("wizard.lead.chosen_note")}
          </p>
        </fieldset>
      )}
      {on && mode === "chosen" && chosen !== null && !open && (
        <section className="wizard-fact" aria-labelledby={`${id}-at`}>
          <h3 id={`${id}-at`} className="wizard-subtitle">
            {t("wizard.lead.chosen_at")}
          </h3>
          <code className="path">
            <Ltr value={chosen} />
          </code>
          <div className="action-buttons">
            <button type="button" className="button" onClick={() => setChoosing(true)}>
              {t("overlap.pick_another")}
            </button>
          </div>
        </section>
      )}
      {on && open && (
        <section className="wizard-fact" aria-labelledby={`${id}-pick`}>
          <h3 id={`${id}-pick`} className="wizard-subtitle">
            {t("wizard.lead.pick_title")}
          </h3>
          {folders.length === 0 ? (
            <p className="thread-record-note">{t("wizard.folders.none")}</p>
          ) : (
            <ul className="scan-folders" aria-label={t("wizard.folders.list")}>
              {folders.map((f) => (
                <li key={f.path} className="scan-folder">
                  <code className="path">
                    <Ltr value={f.path} />
                  </code>
                  {browsing === f.path ? (
                    <FolderPicker root={f.path} chooseLabel={t("wizard.lead.use_folder")} onPick={pick} onCancel={() => setBrowsing(null)} />
                  ) : (
                    <div className="action-buttons">
                      <button type="button" className="button" onClick={() => setBrowsing(f.path)}>
                        {t("wizard.folders.browse")}
                      </button>
                    </div>
                  )}
                </li>
              ))}
            </ul>
          )}
          {chosen !== null && (
            <div className="action-buttons">
              <button type="button" className="button button-quiet" onClick={() => setChoosing(false)}>
                {t("action.cancel")}
              </button>
            </div>
          )}
        </section>
      )}
      {on && chosen !== null && !open && (
        <>
          <OverlapNote
            items={overlaps.map((o) => ({ key: o.agent.path, agent: o.agent.name, project: null, path: o.agent.path, kind: o.kind }))}
            onKeep={() => setDraft((d) => unresolvedLeadOverlaps(d).reduce((acc, o) => keepBoth(acc, o.agent.path), d))}
            onDrop={(o) => setDraft((d) => dropForLead(d, o.path))}
            onPickAnother={() => setChoosing(true)}
          />
          <InheritedFiles
            folder={chosen}
            kept={draft.project.lead_inherit}
            onKeep={(lead_inherit) => setDraft((d) => ({ ...d, project: { ...d.project, lead_inherit } }))}
          />
        </>
      )}
    </div>
  );
}

// --- the project (US2 step 6, FR-010a) -----------------------------------------------------------

function StepProject({
  draft,
  setDraft,
  folders,
  taken,
  errors,
  focus,
  clearError,
}: {
  draft: WizardDraft;
  setDraft: SetDraft;
  folders: ScanFolder[];
  taken: readonly string[];
  errors: FieldErrors;
  /** The field Create's refusal named: it takes the focus (review). */
  focus: ProjectField | null;
  clearError: (f: keyof FieldErrors) => void;
}) {
  const { t, i18n } = useTranslation();
  const id = useId();
  const p = draft.project;
  const local = projectProblems(p, taken);
  const nameBox = useRef<HTMLInputElement>(null);
  const prefixBox = useRef<HTMLInputElement>(null);
  const roots = useRef<HTMLFieldSetElement>(null);
  useEffect(() => {
    if (focus === "name") nameBox.current?.focus();
    else if (focus === "prefix") prefixBox.current?.focus();
    else if (focus === "root") (roots.current?.querySelector<HTMLInputElement>("input:checked") ?? roots.current?.querySelector<HTMLInputElement>("input"))?.focus();
  }, [focus]);
  const setProject = (change: Partial<WizardDraft["project"]>) => setDraft((d) => withSuggestions({ ...d, project: { ...d.project, ...change } }));
  const suggested = suggestRoot(draft.agents.map((a) => a.path));
  const choices = suggested !== null ? rootChoices(suggested, folders.map((f) => f.path)) : folders.map((f) => f.path);
  const rootList = p.root && !choices.includes(p.root) ? [p.root, ...choices] : choices;
  const nameError =
    errors.name ??
    (local.name === "name_taken"
      ? t("errors.name_taken", { name: p.name })
      : local.name
        ? t(local.name === "project_name_reserved" ? "errors.project_name_reserved" : "wizard.project.name_invalid")
        : null);
  const prefixError = errors.prefix ?? (local.prefix ? t("errors.ticket_prefix_invalid") : null);
  const rootError = errors.root ?? (local.root ? t("wizard.project.root_needed") : null);
  const describe = (base: string, error: string | null) => `${base}${error ? ` ${base}-error` : ""}`;

  return (
    <div className="wizard-step">
      <div className="field">
        <label htmlFor={`${id}-name`}>{t("wizard.project.name")}</label>
        <input
          id={`${id}-name`}
          ref={nameBox}
          dir="ltr"
          autoCapitalize="none"
          spellCheck={false}
          value={p.name}
          aria-invalid={nameError !== null}
          aria-describedby={describe(`${id}-name-hint`, nameError)}
          onChange={(e) => {
            clearError("name");
            setProject({ name: e.target.value, name_set: true });
          }}
        />
        <span id={`${id}-name-hint`} className="field-hint">
          {t("wizard.project.name_hint")}
        </span>
        {nameError && (
          <span id={`${id}-name-hint-error`} className="field-error">
            {nameError}
          </span>
        )}
      </div>
      {/* Each folder whole, as a choice of its own: a long path is never cut where the folders
          differ (they share their start and differ at the end). */}
      <fieldset ref={roots} className="wizard-roots" aria-describedby={describe(`${id}-root-hint`, rootError)}>
        <legend>{t("wizard.project.root")}</legend>
        {rootList.map((r, i) => (
          <label key={r} className="wizard-root" htmlFor={`${id}-root-${i}`}>
            <input
              id={`${id}-root-${i}`}
              type="radio"
              name={`${id}-root`}
              value={r}
              checked={p.root === r}
              aria-invalid={rootError !== null}
              onChange={() => {
                clearError("root");
                setProject({ root: r, root_set: true });
              }}
            />
            <code className="path">
              <Ltr value={r} />
            </code>
          </label>
        ))}
        <span id={`${id}-root-hint`} className="field-hint">
          {t("wizard.project.root_hint")}
        </span>
        {rootError && (
          <span id={`${id}-root-hint-error`} className="field-error">
            {rootError}
          </span>
        )}
      </fieldset>
      <div className="field">
        <label htmlFor={`${id}-prefix`}>{t("wizard.project.prefix")}</label>
        <input
          id={`${id}-prefix`}
          ref={prefixBox}
          dir="ltr"
          autoCapitalize="characters"
          spellCheck={false}
          maxLength={6}
          value={p.prefix}
          aria-invalid={prefixError !== null}
          aria-describedby={describe(`${id}-prefix-hint`, prefixError)}
          onChange={(e) => {
            clearError("prefix");
            const prefix = e.target.value.toUpperCase();
            setProject({ prefix, prefix_set: prefix !== "" && prefix !== derivePrefix(p.name) });
          }}
        />
        <span id={`${id}-prefix-hint`} className="field-hint">
          {t("wizard.project.prefix_hint", { example: `${p.prefix || derivePrefix(p.name || "t")}-1` })}
        </span>
        {prefixError && (
          <span id={`${id}-prefix-hint-error`} className="field-error">
            {prefixError}
          </span>
        )}
      </div>
      <fieldset className="agent-editor-group">
        <legend>{t("wizard.project.settings")}</legend>
        <p className="thread-record-note">{t("wizard.project.settings_note")}</p>
        <div className="field">
          <label htmlFor={`${id}-limit`}>{t("settings_project.folder_limit")}</label>
          <input
            id={`${id}-limit`}
            type="number"
            inputMode="numeric"
            min={FOLDER_LIMIT.min}
            max={FOLDER_LIMIT.max}
            value={Number.isFinite(p.folder_limit) ? String(p.folder_limit) : ""}
            aria-invalid={local.folder_limit !== null}
            aria-describedby={`${id}-limit-note`}
            onChange={(e) => setProject({ folder_limit: e.target.value === "" ? NaN : Number(e.target.value) })}
          />
          <span id={`${id}-limit-note`} className="field-hint">
            {t("settings_project.folder_limit_note")}
          </span>
          {local.folder_limit && <span className="field-error">{t("errors.out_of_range")}</span>}
        </div>
        <label className="filter-toggle" htmlFor={`${id}-lead-add`}>
          <input
            id={`${id}-lead-add`}
            type="checkbox"
            checked={p.lead_may_add_agents}
            disabled={!p.lead_enabled}
            aria-describedby={`${id}-lead-add-note`}
            onChange={(e) => setProject({ lead_may_add_agents: e.target.checked })}
          />
          <span>{t("settings_project.lead_may_add")}</span>
        </label>
        <p id={`${id}-lead-add-note`} className="thread-record-note">
          {t("settings_project.lead_may_add_note")}
        </p>
        <label className="filter-toggle" htmlFor={`${id}-rc`}>
          <input
            id={`${id}-rc`}
            type="checkbox"
            checked={p.remote_control}
            aria-describedby={`${id}-rc-note`}
            onChange={(e) => setProject({ remote_control: e.target.checked })}
          />
          <span>{t("settings_project.remote_control_label")}</span>
        </label>
        <p id={`${id}-rc-note`} className="thread-record-note">
          {t("settings_project.remote_control_note")}
        </p>
      </fieldset>
      <p className="thread-record-note">
        {t("wizard.project.agents_count", countOptions(draft.agents.length, i18n.language))}
      </p>
    </div>
  );
}

// --- create (US2 step 7, FR-009, FR-012, FR-037/038) ---------------------------------------------

function StepCreate({
  draft,
  taken,
  onCreated,
  onRefused,
}: {
  draft: WizardDraft;
  taken: readonly string[];
  onCreated: (name: string) => void;
  onRefused: (route: Exclude<Route, { to: "here" }>, text: string) => void;
}) {
  const { t, i18n } = useTranslation();
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  const [overlaps, setOverlaps] = useState<OverlapItem[] | null>(null);
  const p = draft.project;
  const ready = stepOk(draft, "create", taken);

  const create = async (confirmed: OverlapItem[] = []) => {
    setBusy(true);
    setFailed(null);
    try {
      const r = await api.createProject(requestBody(draft, confirmed));
      onCreated(r.project);
    } catch (err) {
      if (err instanceof ApiError && err.code === "overlap_unconfirmed" && Array.isArray(err.params.overlaps)) {
        const items = err.params.overlaps as OverlapItem[];
        // Already answered "keep both" at the lead step (FR-037): confirmed, not asked twice.
        if (confirmed.length === 0 && keptAtLeadStep(items, draft)) return void (await create(items));
        setOverlaps(items);
        return;
      }
      setOverlaps(null);
      const text = setupErrorText(t, err);
      const route: Route = err instanceof ApiError ? routeRefusal(err.code, err.params, draft) : { to: "here" };
      if (route.to === "here") setFailed(text);
      else onRefused(route, text);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="wizard-step">
      <p>{t("wizard.create.note")}</p>
      <dl className="wizard-summary">
        <Fact label={t("wizard.project.name")}>
          <Ltr value={p.name} />
        </Fact>
        <Fact label={t("wizard.project.root")}>
          <code className="path">
            <Ltr value={p.root} />
          </code>
        </Fact>
        <Fact label={t("wizard.project.prefix")}>
          <Ltr value={p.prefix || derivePrefix(p.name)} />
        </Fact>
        <Fact label={t("room.lead")}>{t(p.lead_enabled ? "wizard.create.lead_on" : "wizard.create.lead_off")}</Fact>
        {p.lead_enabled && (
          <Fact label={t("wizard.lead.folder")}>
            {p.lead_folder === null ? (
              t("wizard.lead.where_rubban")
            ) : (
              <code className="path">
                <Ltr value={p.lead_folder} />
              </code>
            )}
          </Fact>
        )}
        <Fact label={t("settings_project.folder_limit")}>{formatCount(p.folder_limit, i18n.language)}</Fact>
        <Fact label={t("settings_project.lead_may_add")}>{t(p.lead_may_add_agents ? "presets.on" : "presets.off")}</Fact>
        <Fact label={t("settings_project.remote_control")}>{t(p.remote_control ? "presets.on" : "presets.off")}</Fact>
      </dl>
      <h3 className="wizard-subtitle">{t("wizard.create.agents")}</h3>
      {draft.agents.length === 0 ? (
        <p className="thread-record-note">{t("wizard.review.none")}</p>
      ) : (
        <ul className="wizard-agent-summary">
          {draft.agents.map((a) => (
            <li key={a.path}>
              <strong>
                <Ltr value={a.name} />
              </strong>
              <code className="path">
                <Ltr value={a.path} />
              </code>
              <span>{a.role.trim() ? a.role : t("wizard.create.no_role")}</span>
              <span className="thread-record-note">
                {t("wizard.create.agent_facts", {
                  model: a.model.trim() || t("presets.model_default"),
                  windows: formatCount(a.start_commands.length, i18n.language),
                  kept: formatCount(a.inherit.length, i18n.language),
                })}
              </span>
            </li>
          ))}
        </ul>
      )}
      {overlaps && (
        <div className="thread-notice notice-block" role="alert">
          <p>{t("errors.overlap_unconfirmed")}</p>
          <ul className="overlap-list">
            {overlaps.map((o, i) => (
              <li key={i}>
                {t("wizard.create.overlap", {
                  subject: o.subject === "lead" ? t("room.lead") : o.subject,
                  subject_path: o.subject_path,
                  agent: o.agent === "lead" ? t("room.lead") : o.agent,
                  project: o.project,
                  path: o.path,
                })}
              </li>
            ))}
          </ul>
          <div className="action-buttons">
            <button type="button" className="button button-primary" disabled={busy} onClick={() => void create(overlaps)}>
              {t("wizard.create.confirm_overlaps")}
            </button>
            <button type="button" className="button" onClick={() => setOverlaps(null)}>
              {t("action.cancel")}
            </button>
          </div>
        </div>
      )}
      {failed && (
        <p className="thread-result" role="alert">
          {failed}
        </p>
      )}
      {!overlaps && (
        <div className="action-buttons">
          <button type="button" className="button button-primary" disabled={busy || !ready} onClick={() => void create()}>
            {t(busy ? "wizard.create.creating" : "wizard.create.go")}
          </button>
        </div>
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

// --- done: start now or later --------------------------------------------------------------------

function Done({ name, heading }: { name: string; heading: RefObject<HTMLHeadingElement | null> }) {
  const { t } = useTranslation();
  const [busy, setBusy] = useState(false);
  const [started, setStarted] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  const [missed, setMissed] = useState<Missed[]>([]);
  const start = async () => {
    setBusy(true);
    setFailed(null);
    setMissed([]);
    try {
      const r = await api.projectAction(name, "start");
      setMissed(notStarted(r));
      setStarted(true);
    } catch (err) {
      setFailed(setupErrorText(t, err));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="wizard-step wizard-done">
      <h2 ref={heading} tabIndex={-1} className="wizard-step-title">
        {t("wizard.done.title", { name })}
      </h2>
      <p>{t("wizard.done.body")}</p>
      <div className="action-buttons">
        {!started && (
          <button type="button" className="button button-primary" disabled={busy} onClick={() => void start()}>
            {t("wizard.done.start")}
          </button>
        )}
        <a className="button" href={openProjectHref(name)}>
          {t("wizard.done.open")}
        </a>
        <a className="button button-quiet" href={homeHref}>
          {t("sidebar.overview")}
        </a>
      </div>
      {busy && (
        <p className="thread-record-note" role="status">
          {t("conversation.busy")}
        </p>
      )}
      {started && missed.length === 0 && (
        <p className="thread-record-note" role="status">
          {t("wizard.done.started")}
        </p>
      )}
      {failed && (
        <p className="thread-result" role="alert">
          {failed}
        </p>
      )}
      {missed.length > 0 && (
        <div className="action-card action-failed" role="alert">
          <p className="action-title">{t("home.not_started")}</p>
          <ul className="not-started">
            {missed.map((m) => (
              <li key={m.lead ? "\u0000lead" : m.name}>
                <strong>{m.lead ? t("room.lead") : <Ltr value={m.name} />}</strong>
                <span className="action-body">{outcomeText(t as T, m.code)}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
