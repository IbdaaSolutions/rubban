import { useEffect, useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { api, type ProjectSummary } from "../api";
import { Icon } from "../components/Icon";
import { Ltr } from "../components/Ltr";
import { countOptions } from "../components/numbers";
import { relativeAge } from "../components/time";
import { Confirm, refusalText } from "./ConversationActions";
import { ROOM, useLive } from "./live";
import { useLayout } from "./layout";
import { entryId, Queue, queueOf, type QueueEntry } from "./Queue";
import { QueueDetail } from "./QueueDetail";
import { href, newProjectHref, openProjectHref, recordHref, threadHref } from "./router";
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

export interface Missed {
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

/** Where a needs-you item opens: its thread in its own project. */
export function itemHref(project: string, item: ProjectSummary["needs_you_items"][number]): string {
  // 011: a lead's request is decided in its queue item; it names its conversation there.
  if (item.kind === "agent_request") return href({ name: "queue", project, card: item.request });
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
            <a className="touch-link" href={openProjectHref(name)}>
              <Ltr value={name} />
            </a>
          </h3>
        ) : (
          <h2 id={heading} className="project-name">
            <a className="touch-link" href={openProjectHref(name)}>
              <Ltr value={name} />
            </a>
          </h2>
        )}
        <p className="project-line">
          <ProjectState state={summary.state} />
          <span className="project-meta">
            {t("home.sessions", countOptions(summary.expected_sessions, i18n.language, { running: summary.running_sessions }))}
          </span>
        </p>
        <p className="project-line project-meta">
          {!online ? null : summary.needs_you > 0 ? (
            <span className="pill pill-attention">{t("header.needs_you", countOptions(summary.needs_you, i18n.language))}</span>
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
                    <a className="button" href={recordHref(m.holder)}>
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

/** 012 US1 (FR-002): the service has no project yet. Says what Rubban is waiting for; the owner
 * gets the way to add one (the setup wizard), anyone else is told who adds projects. Offline, it
 * says only that Rubban can't be reached and what it last said. */
export function FirstStart({ owner, online = true }: { owner: boolean; online?: boolean }) {
  const { t } = useTranslation();
  // Offline, "Rubban is running" would be a claim nothing observed (Principle V): say it can't be
  // reached, and that "no project" is what it last said.
  const body = !online ? t("home.first_body_offline") : owner ? t("home.first_body_owner") : t("home.first_body");
  return (
    <section className="first-start" aria-labelledby="first-start-title">
      <span className="first-start-icon" aria-hidden="true">
        <Icon name="projects" size={32} />
      </span>
      <h2 id="first-start-title" className="first-start-title">
        {t("home.first_title")}
      </h2>
      <p className="first-start-body" role={online ? undefined : "status"}>
        {body}
      </p>
      {owner && (
        <a className="button button-primary" href={newProjectHref}>
          <Icon name="new" size={18} />
          {t("home.add_project")}
        </a>
      )}
    </section>
  );
}

export function Home({ owner = false, open = null }: { owner?: boolean; open?: { project: string; card: string } | null }) {
  const { t, i18n } = useTranslation();
  const { projects, online } = useLive();
  const layout = useLayout();
  const spaces = useSpaces();
  const [chosen, choose] = useSpaceFilter();
  const filter = shownFilter(chosen, spaces);
  const filterId = useId();
  const shown = (projects ?? []).filter((p) => inFilter(p, filter, spaces));
  const groups = groupBySpace(shown, spaces);
  // With no spaces at all there is nothing to group by: the projects are listed as before.
  const grouped = groups.some((g) => g.name !== null);
  // The queue (005 US1) leads; the projects follow (beside it on wider screens).
  const entries = queueOf(shown);
  const found = open ? entries.findIndex((e) => e.project === open.project && entryId(e) === open.card) : -1;
  const selected = open ? `${open.project}\u0000${open.card}` : null;
  // A reply being read stays open after reading it marks it seen (it then leaves the queue), until
  // you move on. Nothing else is held: a permission that is no longer pending goes at once (VI).
  const [held, setHeld] = useState<QueueEntry | null>(null);
  // A link to an item of a project outside the chosen space still opens it, unnumbered.
  const current =
    found >= 0
      ? (entries[found] ?? null)
      : open
        ? (queueOf(projects ?? []).find((e) => e.project === open.project && entryId(e) === open.card) ?? null)
        : null;
  const idOf = (e: QueueEntry | null) => (e ? `${e.project}\u0000${entryId(e)}\u0000${e.kind}` : null);
  if (current !== null && idOf(current) !== idOf(held)) setHeld(current);
  if (open === null && held !== null) setHeld(null);
  const keep =
    current === null && held !== null && held.kind === "reply" && open !== null &&
    held.project === open.project && entryId(held) === open.card;
  const shownEntry = current ?? (keep ? held : null);
  const at = found;
  if (open)
    return (
      <div className="home-queue" data-open="true">
        {layout !== "phone" && (
          <nav className="queue-pane" aria-label={t("queue.label")}>
            <Queue entries={entries} shown={shown} selected={selected} />
          </nav>
        )}
        <QueueDetail
          entry={shownEntry}
          index={at >= 0 ? at : null}
          total={entries.length}
          previous={entries[at - 1] ?? null}
          next={at >= 0 ? (entries[at + 1] ?? null) : null}
          layout={layout}
        />
      </div>
    );
  // 012: no project at all. Nothing can need you and there is nothing to filter: the first start.
  if (projects !== null && projects.length === 0)
    return (
      <div className="home-queue" data-first="true">
        <section className="thread home" aria-labelledby="home-title">
          <header className="thread-head">
            <div className="thread-title-block">
              <h1 id="home-title" className="thread-title">
                {t("home.title")}
              </h1>
            </div>
          </header>
          <div className="history-body home-body">
            <FirstStart owner={owner} online={online} />
            {owner && <ArchivedProjects />}
          </div>
        </section>
      </div>
    );
  return (
    <div className="home-queue">
      <nav className="queue-pane" aria-label={t("queue.label")}>
        <Queue entries={entries} shown={shown} selected={null} />
      </nav>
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
                <a className="button button-quiet" href="/-/spaces">
                  {t("spaces.manage")}
                </a>
              )}
              {owner && (
                <a className="button" href={newProjectHref}>
                  <Icon name="new" size={18} />
                  {t("home.add_project")}
                </a>
              )}
            </div>
            <h2 className="visually-hidden">{t("home.title")}</h2>
            {shown.length === 0 ? (
              <p className="empty">{t("spaces.filter_empty")}</p>
            ) : grouped ? (
              groups.map((g) => {
                const needs = g.projects.reduce((n, p) => n + p.needs_you, 0);
                const key = g.name ?? ":none"; // ":" is never in a space name
                return (
                  <section key={key} className="space-group" aria-labelledby={`space-${key}`}>
                    <h2 className="threads-heading space-heading" id={`space-${key}`}>
                      <SpaceName name={g.name} spaces={spaces} />
                      {online && needs > 0 && <span className="pill pill-attention">{t("header.needs_you", countOptions(needs, i18n.language))}</span>}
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
            {owner && <ArchivedProjects />}
          </>
        )}
      </div>
    </section>
    </div>
  );
}

/** 012 US4 (FR-021): the owner's archived projects, folded until asked for, each restorable.
 *  Read when opened and after each restore: never a list from before shown as current. */
function ArchivedProjects() {
  const { t } = useTranslation();
  const id = useId();
  const [open, setOpen] = useState(false);
  const [asked, setAsked] = useState(0);
  const [got, setGot] = useState<{ asked: number; names: string[] | null; failed: string | null } | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  useEffect(() => {
    if (!open) return;
    let live = true;
    api.archivedProjects().then(
      (r) => live && setGot({ asked, names: (r.projects ?? []).map((p) => p.project), failed: null }),
      (err: unknown) => live && setGot({ asked, names: null, failed: refusalText(t, err) }),
    );
    return () => {
      live = false;
    };
  }, [open, asked, t]);
  const names = got?.asked === asked ? got.names : null;
  const restore = async (name: string) => {
    setBusy(name);
    setFailed(null);
    try {
      await api.restoreProject(name);
      setAsked((n) => n + 1);
    } catch (err) {
      setFailed(refusalText(t, err));
    } finally {
      setBusy(null);
    }
  };
  return (
    <section className="archived-projects" aria-labelledby={`${id}-h`}>
      <h2 id={`${id}-h`} className="threads-heading">
        <button type="button" className="button button-quiet" aria-expanded={open} aria-controls={`${id}-list`} onClick={() => setOpen((o) => !o)}>
          {t("home.archived")}
        </button>
      </h2>
      {open && (
        <div id={`${id}-list`}>
          {got?.asked === asked && got.failed && (
            <p className="thread-result" role="alert">
              {got.failed}
            </p>
          )}
          {names === null && !(got?.asked === asked && got.failed) && <p className="empty">{t("board.loading")}</p>}
          {names !== null && names.length === 0 && <p className="empty">{t("home.archived_none")}</p>}
          {names !== null && names.length > 0 && (
            <ul className="project-cards">
              {names.map((n) => (
                <li key={n} className="project-card" data-archived="true">
                  <p className="project-name">
                    <Ltr value={n} />
                  </p>
                  <p className="thread-record-note">{t("home.archived_note")}</p>
                  <div className="action-buttons">
                    <button type="button" className="button button-primary" disabled={busy !== null} onClick={() => void restore(n)} aria-label={t("home.restore_named", { name: n })}>
                      {t("home.restore")}
                    </button>
                  </div>
                </li>
              ))}
            </ul>
          )}
          {failed && (
            <p className="thread-result" role="alert">
              {failed}
            </p>
          )}
        </div>
      )}
    </section>
  );
}
