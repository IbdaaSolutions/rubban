import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { api, ApiError, OUTCOME_VALUES, type ConversationItem, type TicketOutcomeValue } from "../api";
import { BackLink } from "../components/BackLink";
import { ConversationState, CopyTag, shownState, stateObserved, stateWord } from "../components/ConversationState";
import { Ltr } from "../components/Ltr";
import { useTicker } from "../components/ticker";
import { relativeAge } from "../components/time";
import { activityTime, DateGroups, fullTime } from "./DateGroups";
import { ROOM, useLive } from "./live";
import { NewConversation } from "./NewConversation";
import { ConversationMenu } from "./Organise";
import { useLiveRefresh } from "./refresh";
import { projectHref, recordHref, threadHref } from "./router";
import { outcomeKey } from "./tickets";

// History (002 US1, FR-004, FR-005): the conversations of one member, of the lead ("room"), or
// of the whole project, grouped by date with running and pinned ones first. A removed member's
// conversations stay listed: under "Former members" in the project view, with a note on its own.
// The live thread stays the place to talk to a running session; a row opens a conversation's
// record.

/** Who a conversation is with, as the board names it: the lead, or a member name (LTR island). */
export function With({ member }: { member: string | null }) {
  const { t } = useTranslation();
  return member === null ? <>{t("room.lead")}</> : <Ltr value={member} />;
}

/** Where a conversation's live thread is: the lead's room, or its member's thread. */
export const threadOf = (c: Pick<ConversationItem, "member">): string => c.member ?? ROOM;

/** A refusal as catalogue text: the first of ``<prefix>.<code>`` the catalogue has, trying
 * ``prefixes`` in order, else the generic error. */
export function errorText(
  t: (key: string, options?: Record<string, unknown>) => string,
  err: unknown,
  prefixes: readonly string[] = ["errors"],
  params: Record<string, unknown> = {},
): string {
  const code = err instanceof ApiError ? err.code : "unknown_error";
  return prefixes.reduceRight(
    (fallback, prefix) => t(`${prefix}.${code}`, { ...params, defaultValue: fallback }),
    t("errors.unknown_error"),
  );
}

/** Said whenever what is shown may be out of date: the last refresh failed, or the live feed is
 * down (Constitution V). The age is on the service clock. */
export function NotRefreshed({ since }: { since: Date | null }) {
  const { t, i18n } = useTranslation();
  const { serviceNow } = useLive();
  // The shared clock: while the feed is down nothing else re-renders, but the age still grows.
  useTicker(15_000);
  const now = serviceNow();
  if (!since) return null;
  const age = relativeAge(Math.max(0, (now.getTime() - since.getTime()) / 1000), i18n.language);
  return (
    <p className="thread-notice" role="status">
      {t("history.not_refreshed", { age })}
    </p>
  );
}

/** A row of the project's list: an agent's thread sits under its conversation, in that conversation's
 *  place, so one line of work reads as one block. What it shows is still its own. */
type Together = ConversationItem & { own?: Pick<ConversationItem, "last_activity_at" | "running" | "pinned"> };

/** "TA-12-app" is an agent's thread of TA-12; "TA-12" is the conversation's own. */
const isAgentThread = (c: ConversationItem) => !!c.ticket && !!c.ref && !/^[^-]+-\d+$/.test(c.ref);
const ownRunning = (c: Together) => (c.own ?? c).running;
/** Listed under its conversation in the project's list. Elsewhere an agent's thread stands alone. */
const isNested = (c: Together) => isAgentThread(c) && c.own !== undefined;
/** What tells an agent's thread apart under its conversation: "TA-12-app-2" reads "app-2". */
const threadName = (c: ConversationItem) => (c.ref ?? "").replace(/^[^-]+-\d+-/, "");

function together(items: readonly ConversationItem[]): Together[] {
  // Only a conversation that is itself on the list can hold its threads; an agent's thread whose
  // conversation is not loaded (paging, a filter, just archived) stands alone, title and all.
  const parents = new Set(items.filter((c) => c.ticket && !isAgentThread(c)).map((c) => c.ticket));
  const latest = new Map<string, { at: string; running: boolean; pinned: boolean }>();
  for (const c of items) {
    if (!c.ticket || !parents.has(c.ticket)) continue;
    const held = latest.get(c.ticket);
    latest.set(c.ticket, {
      at: !held || c.last_activity_at > held.at ? c.last_activity_at : held.at,
      running: (held?.running ?? false) || c.running,
      pinned: (held?.pinned ?? false) || c.pinned,
    });
  }
  // One conversation's rows side by side, its own first: the date groups keep this order among
  // equal times, and every row of a conversation has the same time.
  const block = (c: ConversationItem) => c.ticket ?? c.id;
  return [...items]
    .sort((a, b) => block(a).localeCompare(block(b)) || Number(isAgentThread(a)) - Number(isAgentThread(b)))
    .map((c) => {
      const held = c.ticket ? latest.get(c.ticket) : undefined;
      return held
        ? { ...c, last_activity_at: held.at, running: held.running, pinned: held.pinned, own: { last_activity_at: c.last_activity_at, running: c.running, pinned: c.pinned } }
        : c;
    });
}

export function ConversationList({ thread }: { thread: string | null }) {
  const { t, i18n } = useTranslation();
  const { workspace, online, serviceNow, changed } = useLive();
  const here = workspace?.workspace ?? null;
  const project = workspace?.workspace ?? null;
  const [items, setItems] = useState<ConversationItem[] | null>(null);
  const [cursor, setCursor] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  // One clock per render pass (the service's), so every row and group agrees on "today".
  const [now, setNow] = useState(() => serviceNow());
  const [loadedAt, setLoadedAt] = useState<Date | null>(null);
  const [refreshFailed, setRefreshFailed] = useState(false);
  const shown = useRef(0); // how many rows are loaded: a refresh reloads at least as many
  const request = useRef(0); // only the newest load may land

  const [archived, setArchived] = useState(false); // the Archived filter (FR-033)
  // 013 FR-031: how its conversation ended ("" any); the service includes archived ones then.
  const [outcome, setOutcome] = useState<TicketOutcomeValue | "">("");
  const query = useMemo(
    () => ({
      ...(thread === null ? {} : thread === ROOM ? { lead: true } : { member: thread }),
      archived,
      ...(outcome ? { outcome } : {}),
    }),
    [thread, archived, outcome],
  );

  // One conversation changed (here, or on another board): that row changes in place. An
  // archived one leaves the list unless the Archived filter is on; under an outcome filter, one
  // whose outcome no longer matches leaves it.
  const replace = useCallback(
    (c: ConversationItem) =>
      setItems((old) =>
        old === null
          ? old
          : old.flatMap((o) =>
              o.id !== c.id ? [o] : (c.state === "archived" && !archived && !outcome) || (outcome && c.ticket_outcome !== outcome) ? [] : [c],
            ),
      ),
    [archived, outcome],
  );
  useEffect(() => {
    if (changed) replace(changed.conversation);
  }, [changed, replace]);

  // Load the first page, then further pages until as many rows as were shown are back, so a
  // refresh keeps the user's place in a long list.
  const load = useCallback(async () => {
    if (!project) return;
    const mine = ++request.current;
    try {
      const all: ConversationItem[] = [];
      let next: string | null = null;
      do {
        const page = await api.conversations(project, { ...query, cursor: next });
        for (const item of page.items) if (!all.some((o) => o.id === item.id)) all.push(item);
        next = page.next_cursor;
      } while (next && all.length < shown.current);
      if (mine !== request.current) return;
      shown.current = all.length;
      setItems(all);
      setCursor(next);
      setNow(serviceNow());
      setLoadedAt(serviceNow());
      setRefreshFailed(false);
      setFailed(null);
    } catch (err) {
      if (mine !== request.current) return;
      // Keep what is shown, and say it is no longer current; with nothing shown, say why.
      setRefreshFailed(true);
      setNow(serviceNow());
      setFailed((old) => old ?? errorText(t, err));
    }
  }, [project, query, serviceNow, t]);

  useEffect(() => {
    void load();
  }, [load]);
  useLiveRefresh(() => void load());

  const older = async () => {
    if (!project || !cursor) return;
    setBusy(true);
    try {
      const page = await api.conversations(project, { ...query, cursor });
      setItems((old) => {
        const merged = [...(old ?? []), ...page.items.filter((i) => !old?.some((o) => o.id === i.id))];
        shown.current = merged.length;
        return merged;
      });
      setCursor(page.next_cursor);
      setFailed(null);
    } catch (err) {
      setFailed(errorText(t, err));
    } finally {
      setBusy(false);
    }
  };

  const members = (workspace?.members ?? []).map((m) => m.name);
  const former = thread !== null && thread !== ROOM && !members.includes(thread);
  const title =
    thread === null
      ? t("history.title_all")
      : thread === ROOM
        ? t("history.title_room")
        : t("history.title_agent", { name: thread });

  const age = (c: Together) => (
    <time className="thread-row-age" dateTime={(c.own ?? c).last_activity_at} title={fullTime((c.own ?? c).last_activity_at, i18n.language)}>
      {activityTime((c.own ?? c).last_activity_at, i18n.language, now)}
    </time>
  );

  const row = (c: Together) => {
    const nested = isNested(c);
    return (
      <li key={c.id} className="conv-item" data-running={ownRunning(c) || undefined} data-sub={nested || undefined}>
        <a className="thread-row conv-row" href={recordHref(c.id)}>
          <span className="conv-row-icon" aria-hidden="true">
            <ConversationState conversation={c} compact />
          </span>
          <span className="thread-row-main">
            {nested ? (
              // Its conversation is the row above: the agent's name stands for the title and the
              // reference, which a screen reader still hears.
              <span className="thread-row-top">
                <strong className="thread-row-name conv-row-agent">
                  <Ltr value={threadName(c)} />
                </strong>
                <span className="visually-hidden" dir="auto">
                  {c.title || t("history.untitled")}
                </span>
                <span className="thread-row-activity conv-row-meta">
                  <span className="thread-row-state">{stateWord(t, shownState(c))}</span>
                  <span className="conv-row-observed">{stateObserved(t, c, i18n.language, now)}</span>
                  <CopyTag worktree={c.worktree} />
                </span>
                {age(c)}
              </span>
            ) : (
              <>
                <span className="thread-row-top">
                  {/* 011 T031: its thread's reference in its conversation, when it has one. */}
                  {c.ref && (
                    <span className="conv-row-ref">
                      <Ltr value={c.ref} />
                    </span>
                  )}
                  <strong className="thread-row-name conv-row-title" dir="auto">
                    {c.title || t("history.untitled")}
                  </strong>
                  {age(c)}
                </span>
                <span className="thread-row-activity conv-row-meta">
                  <span className="thread-row-state">{stateWord(t, shownState(c))}</span>
                  <span className="conv-row-observed">{stateObserved(t, c, i18n.language, now)}</span>
                  {thread === null && (
                    <span className="conv-row-with">
                      <With member={c.member} />
                    </span>
                  )}
                  <CopyTag worktree={c.worktree} />
                  {c.former_member && <span className="conv-tag">{t("history.former_member")}</span>}
                  {/* 013 FR-030: how its conversation ended, while closed or archived. */}
                  {c.ticket_outcome && <span className="conv-tag conv-outcome">{t(...outcomeKey({ value: c.ticket_outcome, days: c.ticket_outcome_days ?? null }))}</span>}
                </span>
              </>
            )}
          </span>
        </a>
        <ConversationMenu conversation={c.own ? { ...c, ...c.own } : c} onChanged={replace} quiet />
      </li>
    );
  };

  // In the project view a removed member's conversations are listed apart, never dropped.
  const current = thread === null ? (items ?? []).filter((c) => !c.former_member) : (items ?? []);
  const removed = thread === null ? (items ?? []).filter((c) => c.former_member) : [];

  return (
    <section className="thread history" aria-labelledby="history-title">
      <header className="thread-head">
        {thread === null ? (
          <BackLink className="thread-back" href={projectHref(here)} />
        ) : (
          <BackLink href={threadHref(here, thread)}>
            {thread === ROOM ? t("room.lead") : <Ltr value={thread} />}
          </BackLink>
        )}
        <div className="thread-title-block">
          <h1 id="history-title" className="thread-title">
            {title}
          </h1>
        </div>
        <div className="thread-actions">
          {thread === null && (
            <label className="field outcome-filter">
              <span>{t("outcome.filter_label")}</span>
              <select
                className="select select-small select-touch"
                value={outcome}
                onChange={(e) => {
                  const v = e.target.value;
                  setOutcome((OUTCOME_VALUES as readonly string[]).includes(v) ? (v as TicketOutcomeValue) : "");
                }}
              >
                <option value="">{t("outcome.filter.any")}</option>
                {OUTCOME_VALUES.map((v) => (
                  <option key={v} value={v}>
                    {t(`outcome.filter.${v}`)}
                  </option>
                ))}
              </select>
            </label>
          )}
          <label className="filter-toggle">
            <input type="checkbox" checked={archived} onChange={(e) => setArchived(e.target.checked)} />
            <span>{t("organise.show_archived")}</span>
          </label>
          {thread !== null && !former && <NewConversation thread={thread} className="button" />}
        </div>
      </header>
      <div className="history-body">
        {former && <p className="thread-notice history-note">{t("history.former_note", { name: thread })}</p>}
        {items !== null && (refreshFailed || !online) && <NotRefreshed since={loadedAt} />}
        {failed && (items === null || !refreshFailed) && (
          <p className="thread-result" role="alert">
            {failed}
          </p>
        )}
        {items === null ? (
          !failed && <p className="empty">{t("board.loading")}</p>
        ) : items.length === 0 ? (
          <p className="empty">{t("history.empty")}</p>
        ) : (
          <>
            <DateGroups items={thread === null ? together(current) : current} now={now} idPrefix="history" renderItem={row} />
            {removed.length > 0 && (
              <section className="date-group" aria-labelledby="history-former">
                <h2 className="threads-heading date-group-heading" id="history-former">
                  {t("history.former_members")}
                </h2>
                <ul className="thread-rows">{removed.map(row)}</ul>
              </section>
            )}
          </>
        )}
        {cursor && (
          <p className="history-more">
            <button type="button" className="button" disabled={busy} onClick={() => void older()}>
              {busy ? t("board.loading") : t("history.show_older")}
            </button>
          </p>
        )}
      </div>
    </section>
  );
}
