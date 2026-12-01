import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { api, type ConversationItem, type PlanDocument, type PlanReview, type RoomMessage } from "../api";
import { BackLink } from "../components/BackLink";
import { ConversationState, CopyIsYours, CopyTag, shownState, stateObserved } from "../components/ConversationState";
import { BriefNotice } from "./BriefEditor";
import { ConversationActions, followWhenRunning } from "./ConversationActions";
import { errorText, NotRefreshed, threadOf, With } from "./ConversationList";
import { fullTime } from "./DateGroups";
import { useLive } from "./live";
import { Messages } from "./Messages";
import { ConversationMenu } from "./Organise";
import { ModeBadge, PlanPanel, usePlanReplyMark } from "./PlanPanel";
import { useLiveRefresh } from "./refresh";
import { Timeline } from "./Timeline";
import { ticketOfConversation } from "./ticketRoute";
import { go, historyHref, recordHref, threadHref } from "./router";

// One conversation's record (002 US1, FR-003, FR-006; Constitution VI): the user's messages and
// the session's final replies, labelled as a record of replies. A running conversation's live
// thread is one action away; a stopped one says so plainly. Older messages page in on request.
/** A refreshed newest page merged into what is shown: earlier pages the user opened stay when the
 * new page still overlaps them; otherwise (a gap, a clear, or retention removing messages) the
 * view starts again from the newest page, so nothing gone is shown as if still kept. */
export function mergeNewest(
  shown: { messages: RoomMessage[]; before: string | null },
  page: { messages: RoomMessage[]; before: string | null },
  restart: boolean,
): { messages: RoomMessage[]; before: string | null } {
  const first = page.messages[0];
  if (restart || !first) return page;
  const at = shown.messages.findIndex((m) => m.id === first.id);
  if (at === -1) return page;
  return { messages: [...shown.messages.slice(0, at), ...page.messages], before: shown.before };
}

/** Whether retention removed rows since the last load, so earlier pages shown may hold rows that
 * are gone: on the first pruning, and on every later sweep (pruned_at moves each time). */
export function prunedSince(
  last: { pruned: boolean; pruned_at: string | null } | null,
  now: Pick<ConversationItem, "pruned" | "pruned_at">,
): boolean {
  if (last === null) return false; // the first load shows only the newest page
  if (!last.pruned && now.pruned) return true;
  return now.pruned_at !== undefined && (now.pruned_at ?? null) !== last.pruned_at;
}

export function Conversation({ id }: { id: string }) {
  const { t, i18n } = useTranslation();
  const { online, serviceNow, view, changed } = useLive();
  const [conversation, setConversation] = useState<ConversationItem | null>(null);
  const [record, setRecord] = useState<{ messages: RoomMessage[]; before: string | null }>({ messages: [], before: null });
  const [plan, setPlan] = useState<{ plan: PlanDocument | null; reviews: PlanReview[] }>({ plan: null, reviews: [] });
  const [failed, setFailed] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [loadedAt, setLoadedAt] = useState<Date | null>(null);
  const [refreshFailed, setRefreshFailed] = useState(false);
  const request = useRef(0);
  const lastPruned = useRef<{ pruned: boolean; pruned_at: string | null } | null>(null); // as of the last load
  const messages = record.messages;
  const before = record.before;

  const load = useCallback(async () => {
    const mine = ++request.current;
    try {
      const r = await api.conversation(id);
      if (mine !== request.current) return;
      // Retention cut this record since: drop earlier pages rather than keep removed messages.
      const restart = prunedSince(lastPruned.current, r.conversation);
      lastPruned.current = { pruned: r.conversation.pruned, pruned_at: r.conversation.pruned_at ?? null };
      setRecord((shown) => mergeNewest(shown, r.record, restart));
      setConversation(r.conversation);
      setPlan({ plan: r.plan ?? null, reviews: r.reviews ?? [] });
      setLoadedAt(serviceNow());
      setRefreshFailed(false);
      setFailed(null);
    } catch (err) {
      if (mine !== request.current) return;
      setRefreshFailed(true);
      setFailed((old) => old ?? errorText(t, err));
    }
  }, [id, serviceNow, t]);

  useEffect(() => {
    void load();
  }, [load]);
  // Renamed, archived, pinned or cleared, here or on another board: shown at once, and the
  // record read again (a clear empties it).
  useEffect(() => {
    if (changed?.conversation.id === id) {
      setConversation(changed.conversation);
      void load();
    }
  }, [changed, id, load]);
  const annotate = usePlanReplyMark(conversation, messages, plan.reviews, () => void load());
  const organised = (c: ConversationItem) => {
    setConversation(c);
    void load();
  };

  // Started or resumed from this board, it opens here while its session starts (a failure is
  // said here). Once the session is seen running, the user is taken on to its live thread, where
  // they can write to it. Opened any other way, it stays here. The intent belongs to this view
  // alone: taken from the shared set as soon as this view opens (or, for a resume from here, as
  // soon as the answer arrives), it goes with the view on Back, and is dropped once the session
  // is seen neither starting nor running (the start failed), so a later visit never bounces.
  const follow = useRef<string | null>(null);
  useEffect(() => {
    if (followWhenRunning.delete(id)) follow.current = id;
    else if (follow.current !== id) follow.current = null;
  }, [id]);
  useEffect(() => {
    if (!conversation || conversation.id !== id) return;
    if (followWhenRunning.delete(id)) follow.current = id; // resumed from this record
    if (follow.current !== id) return;
    if (conversation.running) {
      follow.current = null;
      // 011: into its conversation (ticket), on its agent's row; where none is found, its live
      // thread as before.
      const c = conversation;
      void ticketOfConversation(c).then((at) =>
        go(
          at
            ? { name: "ticket", project: c.project, ref: at.ref, thread: at.thread }
            : { name: "thread", project: c.project, thread: threadOf(c), terminal: false },
          true,
        ),
      );
    } else if (!conversation.starting) follow.current = null;
  }, [conversation, id]);

  // The list beside it, and its live thread, are of the conversation's own project.
  const project = conversation?.project ?? null;
  useEffect(() => {
    if (project) view(project);
  }, [project, view]);
  // A record that can still change is read again with the live feed; a stopped one only every
  // 30 s (a resume elsewhere, retention). Reading the whole record every 2 s whatever changed on
  // the board made a long one stutter.
  const live = follow.current === id || !!conversation?.running || !!conversation?.starting;
  useLiveRefresh(() => void load(), live ? 2000 : 30_000);

  const earlier = async () => {
    if (!before) return;
    setBusy(true);
    try {
      const r = await api.conversation(id, before);
      setRecord((shown) => ({
        messages: [...r.record.messages.filter((m) => !shown.messages.some((o) => o.id === m.id)), ...shown.messages],
        before: r.record.before,
      }));
      setConversation(r.conversation);
      setFailed(null);
    } catch (err) {
      setFailed(errorText(t, err));
    } finally {
      setBusy(false);
    }
  };

  if (!conversation) {
    return (
      <section className="thread thread-empty">
        {failed ? (
          <>
            <p role="alert">{failed}</p>
            <BackLink />
          </>
        ) : (
          <p>{t("board.loading")}</p>
        )}
      </section>
    );
  }

  const thread = threadOf(conversation);
  const state = shownState(conversation);
  const history = historyHref(conversation.project, thread);

  return (
    <section className="thread conversation" aria-labelledby="conversation-title">
      <header className="thread-head">
        <BackLink href={history}>{t("history.open")}</BackLink>
        <div className="thread-title-block">
          <h1 id="conversation-title" className="thread-title" dir="auto">
            {conversation.title || t("history.untitled")}
          </h1>
          <p className="thread-sub conversation-sub">
            <ConversationState conversation={conversation} />
            <span className="thread-age conversation-observed">
              {stateObserved(t, conversation, i18n.language, serviceNow())}
            </span>
            <ModeBadge conversation={conversation} />
            <CopyTag worktree={conversation.worktree} />
            <span className="thread-age">
              <With member={conversation.member} />
            </span>
            <time className="thread-age" dateTime={conversation.last_activity_at}>
              {t("conversation.last_activity", { time: fullTime(conversation.last_activity_at, i18n.language) })}
            </time>
          </p>
        </div>
        <div className="thread-actions">
          <ConversationMenu conversation={conversation} onChanged={organised} />
          {state === "running" && (
            <a className="button button-primary" href={threadHref(conversation.project, thread)}>
              {t("conversation.go_live")}
            </a>
          )}
        </div>
      </header>
      {state !== "running" && <p className="thread-record-note conversation-state-note">{t(`conversation.state_note.${state}`)}</p>}
      <ConversationActions conversation={conversation} onChanged={setConversation} />
      {conversation.origin === "plan_member" && conversation.origin_id && (
        <p className="thread-record-note">
          <a href={recordHref(conversation.origin_id)}>{t("plan.member_of_lead")}</a>
        </p>
      )}
      {state !== "running" && state !== "starting" && <CopyIsYours conversation={conversation} />}
      <BriefNotice conversation={conversation} />
      {conversation.former_member && conversation.member !== null && (
        <p className="thread-notice">{t("history.former_note", { name: conversation.member })}</p>
      )}
      {conversation.pruned && <p className="thread-notice">{t("conversation.pruned")}</p>}
      {(refreshFailed || !online) && <NotRefreshed since={loadedAt} />}
      {failed && !refreshFailed && (
        <p className="thread-result" role="alert">
          {failed}
        </p>
      )}
      <PlanPanel
        conversation={conversation}
        plan={plan.plan}
        reviews={plan.reviews}
        messages={messages}
        onReviewed={() => void load()}
      />
      <Timeline id={conversation.id} />
      <p className="thread-record-note">{t("conversation.record")}</p>
      {before && (
        <p className="conversation-earlier">
          <button type="button" className="button" disabled={busy} onClick={() => void earlier()}>
            {busy ? t("board.loading") : t("conversation.show_earlier")}
          </button>
        </p>
      )}
      {messages.length === 0 ? (
        <p className="thread-empty-note">{t("conversation.empty")}</p>
      ) : (
        <Messages thread={thread} messages={messages} annotate={annotate} conversation={id} />
      )}
    </section>
  );
}
