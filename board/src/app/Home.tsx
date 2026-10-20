import { useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { api, type ProjectSummary } from "../api";
import { Ltr } from "../components/Ltr";
import { relativeAge } from "../components/time";
import { Confirm, refusalText } from "./ConversationActions";
import { ROOM, useLive } from "./live";
import { projectHref, threadHref } from "./router";
import { groupBySpace, inFilter, shownFilter, useSpaceFilter, useSpaces } from "./spaceList";
import { SpaceFilter, SpaceName } from "./Spaces";

// Home (002 US3, FR-020 to FR-024): every project with its observed state, what needs you across
// all of them, and starting or stopping a project after a confirmation. Everything here comes
// from the service's summaries (live, at least every 10 s); nothing is assumed. Projects are grouped
// by space (US7), projects in no space last, and a space filter narrows both the projects and what
// "Needs you" counts (FR-061).

const CLASS: Record<ProjectSummary["state"], string> = {
  running: "status-working",
  partly: "status-waiting_on_me",
  stopped: "status-offline",
};

/** A project's state as shape + word (never colour alone). */
export function ProjectState({ state, compact = false }: { state: ProjectSummary["state"]; compact?: boolean }) {
  const { t } = useTranslation();
  return (
    <span className={`status status-still ${CLASS[state]}`}>
      <svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true" focusable="false">
        {state === "stopped" ? (
          <rect x="6" y="6" width="12" height="12" rx="1.5" fill="none" stroke="currentColor" strokeWidth="2" />
        ) : (
          <>
            <circle cx="12" cy="12" r="9" fill="none" stroke="currentColor" strokeWidth="2" />
            {/* running: a full light; partly: half of one */}
            <path d={state === "running" ? "M12 7.5 A4.5 4.5 0 1 1 12 16.5 A4.5 4.5 0 1 1 12 7.5 Z" : "M12 7.5 A4.5 4.5 0 0 1 12 16.5 Z"} fill="currentColor" />
          </>
        )}
      </svg>
      <span className={compact ? "visually-hidden" : undefined}>{t(`home.state.${state}`)}</span>
    </span>
  );
}

// What a project start reports per session (rub up's outcome keys). These started or were kept;
// anything else did not start, and is said with its reason.
const STARTED = new Set(["started", "running", "resumed", "started_new"]);
const OUTCOME_KEY: Record<string, string> = {
  clash: "errors.name_clash",
  missing_path: "errors.missing_path",
  folder_held: "errors.folder_held",
  tmux_failed: "errors.tmux_failed",
  failed: "errors.start_failed",
  "failed:unsupported": "errors.unsupported_any", // no capability is named here
};

interface Missed {
  name: string;
  lead: boolean;
  code: string;
  holder?: string;
}

export function notStarted(r: {
  members?: Record<string, string>;
  lead?: string | null;
  detail?: Record<string, { conversation?: string }>;
}): Missed[] {
  const out: Missed[] = Object.entries(r.members ?? {})
    .filter(([, code]) => !STARTED.has(code))
    .map(([name, code]) => ({ name, lead: false, code, holder: r.detail?.[name]?.conversation }));
  if (r.lead && !STARTED.has(r.lead)) out.push({ name: "", lead: true, code: r.lead, holder: r.detail?.lead?.conversation });
  return out;
}

/** What a session's start outcome says: a known outcome key, or `failed:<code>` with the launch
 * refusal's own code (the same words as anywhere else that refusal is shown). */
export function outcomeText(t: (key: string, options?: Record<string, unknown>) => string, code: string): string {
  const key = OUTCOME_KEY[code] ?? (code.startsWith("failed:") ? `errors.${code.slice(7)}` : `errors.${code}`);
  return t(key, { defaultValue: t("errors.unknown_error") });
}

/** What a needs-you item is about: a failed turn says so (as on its card), else its reason. */
function itemReason(t: (key: string, options?: Record<string, unknown>) => string, item: ProjectSummary["needs_you_items"][number]): string {
  if (!item.reason) return "";
  return t(`turn_errors.${item.reason}`, { defaultValue: t(`reasons.${item.reason}`, { defaultValue: "" }) });
}

/** Where a needs-you item opens: its thread in its own project. */
export function itemHref(project: string, item: ProjectSummary["needs_you_items"][number]): string {
  return threadHref(project, item.kind === "lead_session" ? ROOM : item.name);
}

function ProjectCard({ summary, grouped }: { summary: ProjectSummary; grouped: boolean }) {
  const { t, i18n } = useTranslation();
  const { serviceNow, online } = useLive();
  const [confirm, setConfirm] = useState<"start" | "stop" | null>(null);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  const [missed, setMissed] = useState<Missed[]>([]);
  const [copies, setCopies] = useState<NonNullable<Awaited<ReturnType<typeof api.projectAction>>["copies"]>>([]);
  const name = summary.project;
  const at = summary.last_activity_at ? Date.parse(summary.last_activity_at) : NaN;
  const age = Number.isNaN(at) ? null : relativeAge(Math.max(0, (serviceNow().getTime() - at) / 1000), i18n.language);
  const act = async (action: "start" | "stop") => {
    setConfirm(null);
    setBusy(true);
    setFailed(null);
    setMissed([]);
    setCopies([]);
    try {
      // The live summary says what runs; what did not start, and why, is only in this answer, and
      // so are the copies a stop left in place.
      const r = await api.projectAction(name, action);
      setMissed(notStarted(r));
      setCopies(r.copies ?? []);
    } catch (err) {
      setFailed(refusalText(t, err));
    } finally {
      setBusy(false);
    }
  };
  const heading = `project-${name}`;
  return (
    <li className="project-card">
      <section aria-labelledby={heading}>
        {grouped ? (
          <h3 id={heading} className="project-name">
            <a href={projectHref(name)}>
              <Ltr value={name} />
            </a>
          </h3>
        ) : (
          <h2 id={heading} className="project-name">
            <a href={projectHref(name)}>
              <Ltr value={name} />
            </a>
          </h2>
        )}
        <p className="project-line">
          <ProjectState state={summary.state} />
          <span className="project-meta">
            {t("home.sessions", { running: summary.running_sessions, count: summary.expected_sessions })}
          </span>
        </p>
        <p className="project-line project-meta">
          {!online ? null : summary.needs_you > 0 ? (
            <span className="pill pill-attention">{t("header.needs_you", { count: summary.needs_you })}</span>
          ) : (
            <span className="pill">{t("header.all_clear")}</span>
          )}
          <span>{age ? t("conversation.last_activity", { time: age }) : t("home.no_activity")}</span>
        </p>
        {!summary.configured && <p className="thread-notice">{t("home.not_configured")}</p>}
        {confirm ? (
          <Confirm
            text={t(confirm === "start" ? "home.confirm_start" : "home.confirm_stop", { name })}
            confirmLabel={t(confirm === "start" ? "home.start" : "home.stop")}
            onConfirm={() => void act(confirm)}
            onCancel={() => setConfirm(null)}
          />
        ) : (
          summary.configured && (
            <div className="action-buttons">
              {summary.state !== "running" && (
                <button type="button" className="button" disabled={busy} onClick={() => setConfirm("start")}>
                  {t("home.start")}
                </button>
              )}
              {summary.state !== "stopped" && (
                <button type="button" className="button button-danger" disabled={busy} onClick={() => setConfirm("stop")}>
                  {t("home.stop")}
                </button>
              )}
            </div>
          )
        )}
        {busy && (
          <p className="thread-record-note" role="status">
            {t("conversation.busy")}
          </p>
        )}
        {failed && (
          <p className="thread-result" role="alert">
            {failed}
          </p>
        )}
        {copies.length > 0 && (
          <div className="thread-notice copy-yours" role="status">
            <p>{t("copy.stopped_yours")}</p>
            <ul className="not-started">
              {copies.map((c) => (
                <li key={c.conversation}>
                  <strong>
                    <Ltr value={c.member} />
                  </strong>
                  <span className="conv-tag copy-tag">{t("copy.tag", { slug: c.worktree })}</span>
                  <code className="copy-path">
                    <Ltr value={c.copy_path} />
                  </code>
                </li>
              ))}
            </ul>
          </div>
        )}
        {missed.length > 0 && (
          <div className="action-card action-failed" role="alert">
            <p className="action-title">{t("home.not_started")}</p>
            <ul className="not-started">
              {missed.map((m) => (
                <li key={m.lead ? "\u0000lead" : m.name}>
                  <strong>{m.lead ? t("room.lead") : <Ltr value={m.name} />}</strong>
                  <span className="action-body">{outcomeText(t, m.code)}</span>
                  {m.holder && (
                    <a className="button" href={`#/c/${encodeURIComponent(m.holder)}`}>
                      {t("conversation.open_holder")}
                    </a>
                  )}
                </li>
              ))}
            </ul>
          </div>
        )}
      </section>
    </li>
  );
}

export function Home({ owner = false }: { owner?: boolean }) {
  const { t } = useTranslation();
  const { projects, online } = useLive();
  const spaces = useSpaces();
  const [chosen, choose] = useSpaceFilter();
  const filter = shownFilter(chosen, spaces);
  const filterId = useId();
  const shown = (projects ?? []).filter((p) => inFilter(p, filter, spaces));
  const groups = groupBySpace(shown, spaces);
  // With no spaces at all there is nothing to group by: the projects are listed as before.
  const grouped = groups.some((g) => g.name !== null);
  const items = shown.flatMap((p) => p.needs_you_items.map((item) => ({ project: p.project, item })));
  return (
    <section className="thread home" aria-labelledby="home-title">
      <header className="thread-head">
        <div className="thread-title-block">
          <h1 id="home-title" className="thread-title">
            {t("home.title")}
          </h1>
        </div>
      </header>
      <div className="history-body home-body">
        {projects === null ? (
          <p className="empty">{t("board.loading")}</p>
        ) : (
          <>
            <div className="home-tools">
              <SpaceFilter id={filterId} value={filter} onChange={choose} spaces={spaces} />
              {owner && (
                <a className="button button-quiet" href="#/spaces">
                  {t("spaces.manage")}
                </a>
              )}
            </div>
            {/* Offline, counts are last known, not current: none is shown as if it were. */}
            <section className="home-needs" aria-labelledby="home-needs">
              <h2 className="threads-heading" id="home-needs">
                {t("nav.needs_you")}
              </h2>
              {!online ? (
                <p className="empty">{t("header.reconnecting")}</p>
              ) : items.length === 0 ? (
                <p className="empty">{t("header.all_clear")}</p>
              ) : (
                <ul className="thread-rows">
                  {items.map(({ project, item }) => (
                    <li key={`${project}-${item.card}`}>
                      <a className="thread-row is-attention" href={itemHref(project, item)}>
                        <span className="thread-row-main">
                          <span className="thread-row-top">
                            <strong className="thread-row-name">
                              {item.kind === "lead_session" ? t("room.lead") : <Ltr value={item.name} />}
                            </strong>
                            <span className="thread-row-age">
                              <Ltr value={project} />
                            </span>
                          </span>
                          <span className="thread-row-activity">
                            <span className={`thread-row-state status-${item.error ? "failed" : item.lane}`}>
                              {item.error ? t("status.failed") : t(`lanes.${item.lane}`)}
                            </span>
                            <span className="thread-row-snippet">{itemReason(t, item)}</span>
                          </span>
                        </span>
                      </a>
                    </li>
                  ))}
                </ul>
              )}
            </section>
            <h2 className="visually-hidden">{t("home.title")}</h2>
            {projects.length === 0 ? (
              <p className="empty">{t("board.no_workspace_title")}</p>
            ) : shown.length === 0 ? (
              <p className="empty">{t("spaces.filter_empty")}</p>
            ) : grouped ? (
              groups.map((g) => {
                const needs = g.projects.reduce((n, p) => n + p.needs_you, 0);
                const key = g.name ?? ":none"; // ":" is never in a space name
                return (
                  <section key={key} className="space-group" aria-labelledby={`space-${key}`}>
                    <h2 className="threads-heading space-heading" id={`space-${key}`}>
                      <SpaceName name={g.name} spaces={spaces} />
                      {online && needs > 0 && <span className="pill pill-attention">{t("header.needs_you", { count: needs })}</span>}
                    </h2>
                    <ul className="project-cards">
                      {g.projects.map((p) => (
                        <ProjectCard key={p.project} summary={p} grouped />
                      ))}
                    </ul>
                  </section>
                );
              })
            ) : (
              <ul className="project-cards">
                {shown.map((p) => (
                  <ProjectCard key={p.project} summary={p} grouped={false} />
                ))}
              </ul>
            )}
          </>
        )}
      </div>
    </section>
  );
}
