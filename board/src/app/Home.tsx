import { useCallback, useEffect, useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { api, type LatestReply, type ProjectSummary } from "../api";
import { displayState } from "../components/displayState";
import { Icon } from "../components/Icon";
import { Menu } from "../components/Menu";
import { Ltr } from "../components/Ltr";
import { countOptions, formatCount } from "../components/numbers";
import { useTicker } from "../components/ticker";
import { relativeAge } from "../components/time";
import { percentText, resetText, type PlanWindowView } from "../components/usage";
import { AgentRow } from "./AgentRow";
import { usePlanNow } from "./BoardFacts";
import { With } from "./ConversationList";
import { Confirm, refusalText } from "./ConversationActions";
import { useOpenTickets } from "./LeftPane";
import { ROOM, useLive } from "./live";
import { useLiveRefresh } from "./refresh";
import { useLayout } from "./layout";
import { entryId, Queue, queueOf, type QueueEntry } from "./Queue";
import { QueueDetail } from "./QueueDetail";
import { rosterHref, rosterShown } from "./Roster";
import { historyHref, href, newProjectHref, openProjectHref, recordHref, threadHref, ticketHref } from "./router";
import { groupBySpace, inFilter, shownFilter, useSpaceFilter, useSpaces } from "./spaceList";
import { SpaceFilter, SpaceName } from "./Spaces";
import { agentStateKey, rosterOrder, threadOf } from "./tickets";

// Home (002 US3, FR-020 to FR-024): every project with its observed state, what needs you across
// all of them, and starting or stopping a project after a confirmation. Everything here comes
// from the service's summaries (live, at least every 10 s); nothing is assumed. Projects are grouped
// by space (US7), projects in no space last, and a space filter narrows both the projects and what
// "Needs you" counts (FR-061).

const SHOWN_PER_PROJECT = 3;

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
      {/* Marks, not controls: no ring to read as a radio button, no box to read as a tick box. */}
      <svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true" focusable="false">
        {state === "stopped" ? (
          <path d="M8 12 H16" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
        ) : (
          // running: a full light; partly: half of one
          <path d={state === "running" ? "M12 7 A5 5 0 1 1 12 17 A5 5 0 1 1 12 7 Z" : "M12 7 A5 5 0 0 1 12 17 Z"} fill="currentColor" stroke="currentColor" strokeWidth={state === "running" ? 0 : 1} />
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

/** A project's open conversations, newest first, each with its agents' real states: what a calm
 *  day's Overview is for. A state comes from the session running for it, else Rubban's record (V). */
function ProjectConversations({ summary }: { summary: ProjectSummary }) {
  const { t } = useTranslation();
  // Loaded once the card comes into view: 20 projects are not 20 requests on every refresh.
  const place = useRef<HTMLDivElement>(null);
  const [near, setNear] = useState(typeof IntersectionObserver === "undefined");
  useEffect(() => {
    const el = place.current;
    if (near || !el) return;
    const watch = new IntersectionObserver((seen) => {
      if (seen.some((s) => s.isIntersecting)) setNear(true);
    }, { rootMargin: "100%" });
    watch.observe(el);
    return () => watch.disconnect();
  }, [near]);
  const { items, failed } = useOpenTickets(near ? summary.project : null);
  if (!near) return <div ref={place} className="project-none" />;
  if (failed && items === null) return <p className="empty">{t("pane.not_loaded")}</p>;
  if (items === null) return null;
  if (items.length === 0) return <p className="project-none">{t("pane.none_open")}</p>;
  const cards = (summary.sessions ?? []).filter((row) => row.card !== null && row.lane !== null);
  return (
    <>
      <ul className="side-rows project-conversations">
        {items.slice(0, SHOWN_PER_PROJECT).map((c) => (
          <li key={c.id} className="side-conversation-group">
            <div className="side-row side-conversation">
              <a className="side-link touch-target" href={ticketHref(c.project, c.ref, null, null)} title={c.title || t("history.untitled")}>
                <span className="ticket-ref">
                  <Ltr value={c.ref} />
                </span>
                <span className="side-conversation-title" dir="auto">
                  {c.title || t("history.untitled")}
                </span>
              </a>
            </div>
            <ul className="side-rows" aria-label={t("roster.heading")}>
              {rosterOrder(c).map((a) => {
                const name = a.agent === "" ? t("room.lead") : a.agent;
                const row = cards.find((r) => r.card === a.card);
                return (
                  <AgentRow
                    key={threadOf(a.agent)}
                    name={a.agent === "" ? name : <Ltr value={name} />}
                    fullName={name}
                    href={rosterHref(c, threadOf(a.agent))}
                    shown={
                      row?.lane
                        ? // Aged from when it was observed: the summary's own age would count from another clock.
                          { ...displayState({ ...row, lane: row.lane, error: row.error ?? false }, row.stopped), ageSeconds: null, at: row.stopped?.at ?? row.observed_at ?? null }
                        : rosterShown(a, null)
                    }
                    word={row ? undefined : t(agentStateKey(a))}
                    sub
                  />
                );
              })}
            </ul>
          </li>
        ))}
      </ul>
      {items.length > SHOWN_PER_PROJECT && (
        <a className="project-more touch-link" href={historyHref(summary.project, null)}>
          {t("history.title_all")}
        </a>
      )}
    </>
  );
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
  // Stop's menu and Start stay mounted behind the question, so answering it can hand focus back.
  const actions = useRef<HTMLDivElement>(null);
  const asked = useRef(false);
  useEffect(() => {
    if (asked.current && !confirm) {
      // Start is disabled while a start or stop runs: then the project's own link takes it.
      const next = actions.current?.querySelector<HTMLElement>("button:not(:disabled)") ?? actions.current?.closest("section")?.querySelector("a");
      next?.focus();
    }
    asked.current = confirm !== null;
  }, [confirm]);
  const heading = `project-${name}`;
  return (
    <li className="project-card">
      <section aria-labelledby={heading}>
        <div className="project-head">
          <div className="project-head-main">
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
            <p className="project-line project-meta">
              <ProjectState state={summary.state} />
              <span>{t("home.sessions", countOptions(summary.expected_sessions, i18n.language, { running: summary.running_sessions }))}</span>
              {online && summary.needs_you > 0 && <span className="pill pill-attention">{t("header.needs_you", countOptions(summary.needs_you, i18n.language))}</span>}
              <span>{age ? t("conversation.last_activity", { time: age }) : t("home.no_activity")}</span>
            </p>
          </div>
          {summary.configured && (
            <div className="action-buttons project-actions" ref={actions} hidden={confirm !== null}>
              {summary.state !== "running" && (
                <button type="button" className="button" disabled={busy} onClick={() => setConfirm("start")}>
                  {t("home.start")}
                </button>
              )}
              {summary.state !== "stopped" && (
                <Menu label={t("thread.more")} button={<Icon name="more" />}>
                  {(close) => (
                    <button
                      type="button"
                      className="menu-item"
                      disabled={busy}
                      onClick={() => {
                        close();
                        setConfirm("stop");
                      }}
                    >
                      {t("home.stop")}
                    </button>
                  )}
                </Menu>
              )}
            </div>
          )}
        </div>
        {!summary.configured && <p className="thread-notice">{t("home.not_configured")}</p>}
        {confirm && (
          <Confirm
            text={t(confirm === "start" ? "home.confirm_start" : "home.confirm_stop", { name })}
            confirmLabel={t(confirm === "start" ? "home.start" : "home.stop")}
            onConfirm={() => void act(confirm)}
            onCancel={() => setConfirm(null)}
          />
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
        <ProjectConversations summary={summary} />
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

/** One fact at a glance: a label, its value, and a line that says more. */
function Tile({ label, value, sub, source, attention, meter }: { label: string; value: string; sub?: string | null; source?: string; attention?: boolean; meter?: number }) {
  return (
    <div className="home-tile" data-attention={attention || undefined}>
      <span className="home-tile-label">{label}</span>
      <span className="home-tile-value">{value}</span>
      {meter !== undefined && (
        <span className="ctx-meter" role="meter" aria-label={label} aria-valuemin={0} aria-valuemax={100} aria-valuenow={meter} aria-valuetext={value}>
          <span className="ctx-fill" style={{ inlineSize: `${Math.max(0, Math.min(100, meter))}%` }} />
        </span>
      )}
      {sub && <span className="home-tile-sub">{sub}</span>}
      {source && <span className="home-tile-sub">{source}</span>}
    </div>
  );
}

/** What Overview is opened to learn, first: whether anything needs you, what runs, and how much of
 *  the plan is left. Offline nothing is counted (V); a plan window nobody reported says so. */
function Tiles({ shown }: { shown: ProjectSummary[] }) {
  const { t, i18n } = useTranslation();
  const { online, summaryAge } = useLive();
  useTicker(15_000); // the counts' age moves on with no new summary
  const plan = usePlanNow();
  const locale = i18n.language;
  const needs = shown.reduce((n, p) => n + p.needs_you, 0);
  const expected = shown.reduce((n, p) => n + p.expected_sessions, 0);
  const running = shown.reduce((n, p) => n + p.running_sessions, 0);
  const source = plan ? t("usage.plan.source", { age: relativeAge(plan.age, locale) }) : undefined;
  // Where the counts come from and how old they are (V, FR-023). Offline nothing is counted.
  const counted = online ? t("card.observed", { source: t("source.rubban"), age: relativeAge(summaryAge(), locale) }) : undefined;
  const planTile = (label: string, w: PlanWindowView) => {
    if (w === null || w === "past") {
      // No reading within six hours is not the same as a fresh reading that left this window out.
      const why = t(plan === null ? "usage.plan.no_recent" : w === "past" ? "usage.plan.reset_passed" : "usage.missing.field");
      return <Tile label={label} value={t("context.unknown")} sub={why} source={source} />;
    }
    const resets = resetText(w.resetsAt, locale, new Date(plan?.service ?? 0));
    return <Tile label={label} value={percentText(w.pct, locale)} meter={w.pct} sub={resets ? t("usage.resets", { time: resets }) : null} source={source} />;
  };
  return (
    <div className="home-tiles">
      <Tile
        label={t("nav.needs_you")}
        value={!online ? t("header.reconnecting") : needs > 0 ? formatCount(needs, locale) : t("header.all_clear")}
        attention={online && needs > 0}
        source={counted}
      />
      <Tile label={t("queue.running")} value={online ? formatCount(running, locale) : t("context.unknown")} sub={online ? t("home.sessions", countOptions(expected, locale, { running })) : null} source={counted} />
      {planTile(t("usage.plan.five"), plan?.view.five ?? null)}
      {planTile(t("usage.plan.week"), plan?.view.week ?? null)}
    </div>
  );
}

/** What was said while you were away: the newest replies across the projects shown, one line each,
 *  each opening its conversation. Offline it is hidden: what was last read is not current (V). */
function LatestReplies({ shown }: { shown: ProjectSummary[] }) {
  const { t, i18n } = useTranslation();
  const { online, serviceNow } = useLive();
  const key = shown.map((p) => p.project).join("\u0000");
  const [loaded, setLoaded] = useState<{ key: string; items: LatestReply[] }>({ key: "", items: [] });
  const items = loaded.key === key ? loaded.items : []; // never another set of projects' replies
  const request = useRef(0); // only the newest load may land
  useTicker(30_000); // ages move on with no new event
  const load = useCallback(() => {
    const mine = ++request.current;
    const names = key ? key.split("\u0000") : [];
    if (names.length === 0) return;
    void api.replies(names).then(
      (page) => {
        if (mine === request.current) setLoaded({ key, items: page.items });
      },
      () => undefined, // the next refresh tries again; another set of projects shows nothing until then
    );
  }, [key]);
  useEffect(load, [load]);
  useLiveRefresh(load);
  if (!online || key === "" || items.length === 0) return null;
  const now = serviceNow().getTime();
  return (
    <section className="home-replies" aria-labelledby="home-replies">
      <div className="home-section-head">
        <h2 className="threads-heading" id="home-replies">
          {t("home.latest_replies")}
        </h2>
      </div>
      <ul className="home-reply-list">
        {items.map((c) => (
          <li key={c.id}>
            <a className="home-reply" href={recordHref(c.id)}>
              <span className="home-reply-top">
                <strong className="home-reply-who">
                  <With member={c.member} />
                </strong>
                <time className="home-reply-age" dateTime={c.reply.at}>
                  {relativeAge(Number.isNaN(Date.parse(c.reply.at)) ? null : Math.max(0, (now - Date.parse(c.reply.at)) / 1000), i18n.language)}
                </time>
              </span>
              <span className="home-reply-text" dir="auto">
                {c.reply.text}
              </span>
              <span className="home-reply-go" aria-hidden="true">
                <Icon name="forward" size={16} />
              </span>
            </a>
          </li>
        ))}
      </ul>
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
  // The tiles lead; the queue (005 US1) follows, then the projects beside the latest replies.
  const entries = queueOf(shown);
  const found = open ? entries.findIndex((e) => e.project === open.project && entryId(e) === open.card) : -1;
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
                {t("sidebar.overview")}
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
    <section className="thread home" aria-labelledby="home-title">
      <header className="thread-head">
        <div className="thread-title-block">
          <h1 id="home-title" className="thread-title">
            {t("sidebar.overview")}
          </h1>
        </div>
        <div className="thread-actions home-head-tools">
          <SpaceFilter id={filterId} value={filter} onChange={choose} spaces={spaces} />
          {owner && (
            <a className="button button-quiet" href="/-/spaces">
              {t("spaces.manage")}
            </a>
          )}
        </div>
      </header>
      <div className="history-body home-body">
        {projects === null ? (
          <p className="empty">{t("board.loading")}</p>
        ) : (
          <>
            <Tiles shown={shown} />
            <Queue entries={entries} shown={shown} />
            <div className="home-columns">
              <section className="home-projects" aria-labelledby="home-projects">
                <div className="home-section-head">
                  <h2 className="threads-heading" id="home-projects">
                    {t("home.title")}
                  </h2>
                  {owner && (
                    <div className="home-tools">
                      <a className="button" href={newProjectHref}>
                        <Icon name="new" size={18} />
                        {t("home.add_project")}
                      </a>
                    </div>
                  )}
                </div>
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
              </section>
              <LatestReplies shown={shown} />
            </div>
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
