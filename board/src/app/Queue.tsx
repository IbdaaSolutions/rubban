import { useRef, type KeyboardEvent } from "react";
import { useTranslation } from "react-i18next";

import type { AgentRequestItem, CardData, NeedsYouItem, ProjectSummary, SessionLock, SessionRow } from "../api";
import { displayState, stateClass, type DisplayState } from "../components/displayState";
import { typing } from "../components/keys";
import { LockMark } from "../components/LockMark";
import { PermissionModeBadge } from "../components/PermissionModeBadge";
import { Ltr } from "../components/Ltr";
import { RetryButton } from "../components/RetryButton";
import { StateIcon } from "../components/LaneIcon";
import { SessionControl, type SessionTarget } from "../components/SessionControl";
import { StateBadge } from "../components/StateBadge";
import { useStateText } from "../components/stateText";
import { formatCount } from "../components/numbers";
import { relativeAge } from "../components/time";
import { useLayout } from "./layout";
import { ROOM, useLive } from "./live";
import { href, openTerminal, threadHref } from "./router";

// Home's queue across projects (005 FR-006, US1): what needs you first, then what is running,
// then what is quiet. Needs you is exactly the service's needs-you rule (the header's count), so
// the two never disagree: permission questions oldest first, then everything else that needs
// you, oldest first. J and K move, Enter opens, T opens that item's own terminal. No key answers
// anything (FR-023): answers are buttons in the item, pressed on purpose.

// 011: "agent_request" is the Lead asking to bring an agent in (FR-014), not a session's card.
type CardKind = "permission" | "reply" | "failed" | "rate_limited" | "stale" | "unknown";
type QueueKind = CardKind | "agent_request";

// The word for each kind: a state the board names elsewhere keeps that one word (XI-b).
const KIND_KEY: Record<QueueKind, string> = {
  permission: "queue.kind.permission",
  reply: "queue.kind.reply",
  failed: "queue.kind.failed",
  rate_limited: "display.rate_limited",
  stale: "display.stale",
  unknown: "queue.kind.unknown",
  agent_request: "queue.kind.agent_request",
};

/** The catalogue key of a queue item's kind. */
export function kindKey(kind: QueueKind): string {
  return KIND_KEY[kind];
}

export type QueueEntry =
  | { project: string; item: NeedsYouItem; kind: CardKind; state: DisplayState }
  | { project: string; item: AgentRequestItem; kind: "agent_request"; state: DisplayState };

/** A needs-you item that is a session's card (not a lead's request). */
export const isCardItem = (item: NeedsYouItem | AgentRequestItem): item is NeedsYouItem => item.kind !== "agent_request";

/** What names a queue entry in its address: its card, or its request. */
export const entryId = (e: QueueEntry): string => (e.kind === "agent_request" ? e.item.request : e.item.card);

function kindOf(item: Pick<NeedsYouItem, "lane" | "reason" | "error">): CardKind {
  const s = displayState({ lane: item.lane, reason: item.reason, error: item.error ?? false }, null).state;
  if (s === "waiting_on_me") return "permission";
  if (s === "rate_limited" || s === "failed" || s === "stale" || s === "unknown") return s;
  return "reply";
}

const at = (iso: string | null | undefined) => (iso ? Date.parse(iso) : NaN);

/** Every project's needs-you items as one queue: permissions first, then the rest, each oldest
 *  first; an item with no observation time goes last in its group. */
export function queueOf(projects: ProjectSummary[]): QueueEntry[] {
  const all = projects.flatMap((p) =>
    p.needs_you_items.map((item): QueueEntry => {
      if (!isCardItem(item)) return { project: p.project, item, kind: "agent_request", state: "waiting_on_me" };
      const shown = displayState({ lane: item.lane, reason: item.reason, error: item.error ?? false }, null);
      return { project: p.project, item, kind: kindOf(item), state: shown.state };
    }),
  );
  const when = (e: QueueEntry) => (e.kind === "agent_request" ? e.item.requested_at : e.item.observed_at);
  const oldest = (a: QueueEntry, b: QueueEntry) => {
    const x = at(when(a));
    const y = at(when(b));
    if (Number.isNaN(x)) return Number.isNaN(y) ? 0 : 1;
    if (Number.isNaN(y)) return -1;
    return x - y;
  };
  // A question to answer first: permissions, then the Lead's requests, then the rest.
  return [
    ...all.filter((e) => e.kind === "permission").sort(oldest),
    ...all.filter((e) => e.kind === "agent_request").sort(oldest),
    ...all.filter((e) => e.kind !== "permission" && e.kind !== "agent_request").sort(oldest),
  ];
}

/** Sessions that run and need nothing (Running now), and the rest (Quiet). */
function restOf(projects: ProjectSummary[]): { running: { project: string; row: SessionRow }[]; quiet: { project: string; row: SessionRow }[] } {
  const needs = new Set(projects.flatMap((p) => p.needs_you_items.filter(isCardItem).map((i) => `${p.project}\u0000${i.card}`)));
  const rows = projects.flatMap((p) => (p.sessions ?? []).map((row) => ({ project: p.project, row })));
  const free = rows.filter(({ project, row }) => row.card === null || !needs.has(`${project}\u0000${row.card}`));
  return {
    running: free.filter(({ row }) => row.lane === "working"),
    quiet: free.filter(({ row }) => row.lane !== "working"),
  };
}

/** A row's lock and Retry state (006): the summary's own, or the live card's for the project shown. */
function actionFacts(
  row: NeedsYouItem | SessionRow,
  live: CardData | undefined,
): { lock: SessionLock | null; retryBlock: string | null | undefined } {
  return {
    lock: row.session_lock !== undefined ? row.session_lock : (live?.session_lock ?? null),
    retryBlock: row.retry_block_reason !== undefined ? row.retry_block_reason : live?.retry_block_reason,
  };
}

export function queueHref(e: QueueEntry): string {
  return href({ name: "queue", project: e.project, card: entryId(e) });
}

const threadOf = (row: { kind: NeedsYouItem["kind"]; name: string }) => (row.kind === "lead_session" ? ROOM : row.name);

export function targetOf(project: string, row: NeedsYouItem | SessionRow, name: string): SessionTarget {
  return {
    project,
    thread: threadOf(row),
    name,
    card: row.card,
    terminal_state: row.terminal_state ?? null,
    remote_control_url: row.remote_control_url ?? null,
  };
}

export function Queue({
  entries,
  shown,
  selected,
}: {
  entries: QueueEntry[];
  /** The projects in the space filter: Running now and Quiet narrow with it, as Needs you does. */
  shown: ProjectSummary[];
  selected: string | null;
}) {
  const { t, i18n } = useTranslation();
  const { projects, serviceNow, online, cards, project: viewed } = useLive();
  const liveCard = (project: string, card: string | null) =>
    project === viewed && card !== null ? (cards?.find((c) => c.id === card) ?? undefined) : undefined;
  const layout = useLayout();
  const list = useRef<HTMLDivElement>(null);
  const text = useStateText();
  const many = (projects?.length ?? 0) > 1; // one project: no project labels (spec edge case)
  const rest = restOf(shown);
  const ageOf = (iso: string | null | undefined) => {
    const ms = at(iso);
    return Number.isNaN(ms) ? null : relativeAge(Math.max(0, (serviceNow().getTime() - ms) / 1000), i18n.language);
  };
  const nameOf = (row: { kind: NeedsYouItem["kind"]; name: string }) => (row.kind === "lead_session" ? t("room.lead") : row.name);

  // J/K move focus between the queue's own links; T opens the focused item's terminal. Matched
  // by the physical key, so any keyboard layout has them. Never while typing, never with a
  // modifier, and never an answer (FR-023). Focus on a row's session control counts as that row.
  const onKey = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.altKey || e.ctrlKey || e.metaKey || e.nativeEvent.isComposing || typing(e.target)) return;
    const links = Array.from(list.current?.querySelectorAll<HTMLAnchorElement>("a.queue-link") ?? []);
    const here = document.activeElement?.closest("li.queue-item") ?? null;
    const i = links.findIndex((a) => a === document.activeElement || (here !== null && here.contains(a)));
    if (e.code === "KeyJ" || e.code === "KeyK") {
      e.preventDefault();
      const next = e.code === "KeyJ" ? Math.min(links.length - 1, i + 1) : Math.max(0, i - 1);
      links[i < 0 ? 0 : next]?.focus();
    } else if (e.code === "KeyT" && i >= 0) {
      const { project, thread, card } = links[i]?.dataset ?? {};
      if (project && thread && card) {
        e.preventDefault();
        openTerminal(project, thread, card);
      }
    }
  };

  // 011: the Lead asks to bring an agent into a conversation; deciding is in the opened item.
  const requestRow = (e: Extract<QueueEntry, { kind: "agent_request" }>) => {
    const key = `${e.project}\u0000${e.item.request}`;
    const isSelected = selected === key;
    return (
      <li key={key} className={`queue-item is-attention${isSelected ? " is-selected" : ""}`}>
        <a className="queue-link" href={queueHref(e)} aria-current={isSelected ? "true" : undefined} data-project={e.project}>
          <span className={`queue-glyph state ${stateClass(e.state)}`} aria-hidden="true">
            <StateIcon state={e.state} />
          </span>
          <span className="queue-main">
            <span className="queue-top">
              <span className={`queue-kind ${stateClass(e.state)}`}>{t(kindKey(e.kind))}</span>
              <span className="queue-ref">
                <Ltr value={e.item.ref} />
              </span>
              <span className="queue-age">{ageOf(e.item.requested_at)}</span>
            </span>
            <span className="queue-title">{t("queue.title.agent_request", { agent: e.item.agent })}</span>
            {many && (
              <span className="queue-project">
                <Ltr value={e.project} />
              </span>
            )}
          </span>
        </a>
      </li>
    );
  };

  const entryRow = (e: QueueEntry) => {
    if (e.kind === "agent_request") return requestRow(e);
    const name = nameOf(e.item);
    const kindText = t(kindKey(e.kind)); // the tool is in the title, the detail says both
    const title =
      e.kind === "permission"
        ? e.item.tool
          ? t("action_card.wants", { name, tool: e.item.tool })
          : t("queue.title.permission_any", { name })
        : t(`queue.title.${e.kind}`, { name });
    const key = `${e.project}\u0000${e.item.card}`;
    const isSelected = selected === key;
    // Where the state came from and how old it is (Constitution V).
    const cardNow = liveCard(e.project, e.item.card);
    const shown = displayState(
      {
        lane: e.item.lane,
        reason: e.item.reason,
        error: e.item.error ?? false,
        source: e.item.source ?? null,
        age_seconds: e.item.age_seconds ?? null,
        rate_limit_resets_at: e.item.rate_limit_resets_at ?? cardNow?.rate_limit_resets_at ?? null,
      },
      null,
    );
    const seen = text.observed({ ...shown, ageSeconds: null, at: e.item.observed_at ?? null });
    const resets = text.resets(shown); // 008: Rate-limited says when its window resets, when known
    const facts = actionFacts(e.item, cardNow);
    // Retry only where the card says it may be pressed now; never guessed when it is not said.
    const retry = e.kind === "rate_limited" && facts.retryBlock === null;
    return (
      <li key={key} className={`queue-item${isSelected ? " is-selected" : ""}${e.kind === "permission" ? " is-attention" : ""}${retry ? " has-retry" : ""}`}>
        <a
          className="queue-link"
          href={queueHref(e)}
          aria-current={isSelected ? "true" : undefined}
          data-project={e.project}
          data-thread={threadOf(e.item)}
          data-card={e.item.card}
        >
          <span className={`queue-glyph state ${stateClass(e.state)}`} aria-hidden="true">
            <StateIcon state={e.state} />
          </span>
          <span className="queue-main">
            <span className="queue-top">
              <span className={`queue-kind ${stateClass(e.state)}`}>{kindText}</span>
              {resets && <span className="queue-resets">{resets}</span>}
              <LockMark lock={facts.lock} />
              {/* 011 FR-018: which conversation's thread it is, when it is in one. */}
              {e.item.ref && (
                <span className="queue-ref">
                  <Ltr value={e.item.ref} />
                </span>
              )}
              <span className="queue-age">{ageOf(e.item.observed_at)}</span>
            </span>
            <span className="queue-title">{title}</span>
            {/* FR-023: word, source and age together, on screen, never hidden text. */}
            {seen && <span className="queue-src">{seen}</span>}
            {/* 010 FR-021: a mode beyond default or plan, from the live card or the summary. */}
            <PermissionModeBadge mode={cardNow?.permission_mode ?? e.item.permission_mode} />
            {many && (
              <span className="queue-project">
                <Ltr value={e.project} />
              </span>
            )}
          </span>
        </a>
        {retry && <RetryButton card={e.item.card} name={name} compact />}
        {/* 010 FR-013: a phone row is text only; Terminal and the Claude app are in the opened item. */}
        {layout !== "phone" && <SessionControl target={targetOf(e.project, e.item, name)} variant="icon" />}
      </li>
    );
  };

  const sessionRow = ({ project, row }: { project: string; row: SessionRow }) => {
    const shown = displayState(row.lane === null ? null : { ...row, error: row.error ?? false }, row.stopped);
    const name = nameOf(row);
    const line = row.lane === "working" && row.turn_from ? t(`nav.turn.${row.turn_from.kind}`, { name: row.turn_from.name ?? "" }) : null;
    // Where the state came from and how old it is (Constitution V).
    const seen = text.observed({ ...shown, ageSeconds: null, at: row.stopped?.at ?? row.observed_at ?? null });
    const lock = row.card === null ? null : actionFacts(row, liveCard(project, row.card)).lock;
    return (
      <li key={`${project}\u0000${row.kind}\u0000${row.name}`} className="queue-item">
        <a
          className="queue-link"
          href={threadHref(project, threadOf(row))}
          data-project={project}
          data-thread={threadOf(row)}
          data-card={row.card ?? undefined}
        >
          <span className={`queue-glyph state ${stateClass(shown.state)}`} aria-hidden="true">
            <StateIcon state={shown.state} />
          </span>
          <span className="queue-main">
            <span className="queue-top">
              <strong className="queue-name">{row.kind === "lead_session" ? name : <Ltr value={name} />}</strong>
              <LockMark lock={lock} />
              <span className="queue-age">{ageOf(row.stopped?.at ?? row.observed_at)}</span>
            </span>
            <span className="queue-line">
              <StateBadge shown={shown} />
              {line && <span className="queue-snippet">{line}</span>}
              {seen && <span className="queue-src">{seen}</span>}
            </span>
            <PermissionModeBadge mode={(row.card === null ? undefined : liveCard(project, row.card)?.permission_mode) ?? row.permission_mode} />
            {many && (
              <span className="queue-project">
                <Ltr value={project} />
              </span>
            )}
          </span>
        </a>
        {layout !== "phone" && <SessionControl target={targetOf(project, row, name)} variant="icon" />}
      </li>
    );
  };

  return (
    <div className="queue" ref={list} onKeyDown={onKey}>
      <section aria-labelledby="queue-needs">
        <h2 className="threads-heading queue-heading" id="queue-needs">
          <span>{t("nav.needs_you")}</span>
          {online && entries.length > 0 && (
            <span className="count count-attention">{formatCount(entries.length, i18n.language)}</span>
          )}
        </h2>
        {!online ? (
          <p className="empty">{t("header.reconnecting")}</p>
        ) : entries.length === 0 ? (
          <p className="empty">{t("queue.empty_needs")}</p>
        ) : (
          <ol className="queue-list">{entries.map(entryRow)}</ol>
        )}
      </section>
      {online && (
        <>
          <section aria-labelledby="queue-running">
            <h2 className="threads-heading" id="queue-running">
              {t("queue.running")}
            </h2>
            {rest.running.length === 0 ? (
              <p className="empty">{t("queue.empty_running")}</p>
            ) : (
              <ul className="queue-list">{rest.running.map(sessionRow)}</ul>
            )}
          </section>
          <section aria-labelledby="queue-quiet">
            <h2 className="threads-heading" id="queue-quiet">
              {t("queue.quiet")}
            </h2>
            {rest.quiet.length === 0 ? (
              <p className="empty">{t("queue.empty_quiet")}</p>
            ) : (
              <ul className="queue-list">{rest.quiet.map(sessionRow)}</ul>
            )}
          </section>
        </>
      )}
      {/* No keyboard on a phone: only that no key answers is said there. */}
      <p className="queue-keys">
        {layout !== "phone" && (
          <>
            {t("queue.keys")}
            <br />
          </>
        )}
        {t("queue.no_key")}
      </p>
    </div>
  );
}
