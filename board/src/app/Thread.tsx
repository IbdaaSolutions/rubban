import { Fragment, type ReactNode, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { api, type ConversationItem, type TicketDetail } from "../api";
import type { Shown } from "../components/displayState";
import { Ltr } from "../components/Ltr";
import { Icon } from "../components/Icon";
import { PermissionCard } from "../components/PermissionCard";
import { ProgressLine } from "../components/ProgressLine";
import { StatePress } from "../components/StatePress";
import { Composer } from "./Composer";
import { ConversationActions } from "./ConversationActions";
import { shownState } from "../components/ConversationState";
import { errorText } from "./ConversationList";
import { cardFor, ROOM, shownFor, useLive } from "./live";
import { Messages } from "./Messages";
import { keyboardOpen } from "./keyboard";
import { useLayout } from "./layout";
import { closeTerminal, currentRoute, openTerminal, openTicketTerminal, closeTicketTerminal, projectHref } from "./router";
import { rosterShown } from "./Roster";
import { SessionHead } from "./SessionHead";
import { removeSplitPane, useSplitPanes } from "./splitPanes";
import { OutcomeNote, SuggestionBar, TicketDialog } from "./TicketActions";
import { terminalNotice } from "./TerminalHost";
import { TerminalKeys } from "./TerminalControls";
import { closeTerminal as dropTerminal, focusTerminal, useTerminal } from "./terminal/terminalStore";
import { cardTerminal } from "./terminal/terminalRoutes";
import { TerminalSurface } from "./terminal/TerminalSurface";
import { useTerminalPlace } from "./terminalPlace";
import { rosterAgent, ticketCard } from "./tickets";

// One session (FR-088 to FR-092, FR-100, FR-103; 016 FR-027): the lead's room or one agent, its
// conversation or its terminal in the main area, one switch apart, both kept mounted so a switch
// never reconnects or loses a draft (FR-008). The head says what the session is doing; an action card
// over either view says what it needs from you and lets you act (Principle IV). 011: inside a
// conversation (ticket) the thread is that agent's thread in it: its session is the one running for
// this conversation only, never the same member's session in another (FR-016).
export function Thread({
  thread,
  variant = "full",
  owner = false,
  ticket,
  terminal = false,
  terminalCard = null,
}: {
  thread: string;
  variant?: "full" | "room-column";
  owner?: boolean;
  ticket?: TicketDetail;
  /** The address asks for this session's terminal. */
  terminal?: boolean;
  /** A launch the address names: that exact one, never the first by name (005 research R2). */
  terminalCard?: string | null;
}) {
  const { t } = useTranslation();
  const { cards, workspace, threads, threadMeta, project, online } = useLive();
  // The result of an action outlives its card: the card goes away once the session moves on.
  const [notice, setNotice] = useState<string | null>(null);
  // A failed clear is shown whatever else the thread shows (akhiq T090 cycle 5).
  const [clearFailed, setClearFailed] = useState(false);
  const agent = ticket ? rosterAgent(ticket, thread) : null;
  const card = ticket ? ticketCard(cards, agent) : cardFor(cards, thread);
  const shown = ticket ? rosterShown(agent, card) : shownFor(cards, workspace, thread);
  const messages = threads[thread] ?? [];
  const [seenAt, setSeenAt] = useState(messages.length);
  const layout = useLayout();
  const place = useTerminalPlace();
  const splitPanes = useSplitPanes(project);
  const say = (text: string | null) => {
    setNotice(text);
    setSeenAt(messages.length);
  };
  if (notice && messages.length !== seenAt) {
    setNotice(null); // a newer message says more than the notice did
    setSeenAt(messages.length);
  } else if (!notice && messages.length !== seenAt) setSeenAt(messages.length);
  const members = (workspace?.members ?? []).map((m) => m.name);
  const known = ticket ? agent !== null : thread === ROOM || members.includes(thread);
  const name = thread === ROOM ? t("room.lead") : thread; // as shown
  // A card about to take the notice's place (waiting on you, or failed) clears it, so a result
  // from before cannot come back later as if new. A result given while the card shows (its own
  // answer) is kept for when it goes.
  const covered = card !== null && (card.lane === "waiting_on_me" || card.error);
  const [wasCovered, setWasCovered] = useState(covered);
  if (covered !== wasCovered) {
    setWasCovered(covered);
    if (covered) setNotice(null);
  }

  // Looking at a finished turn is reviewing it: Ready to review becomes Idle for you (FR-042).
  useEffect(() => {
    if (card?.lane === "ready_to_review")
      api.opened(card.id).catch(() => undefined);
  }, [card?.id, card?.lane]);

  // 016 FR-013: Docked is this main area (a phone's only place); Overlay and Floating float over the
  // conversation (TerminalHost). The terminal attaches only once asked for (each attach is a viewer
  // of the real session, research R7), then stays until closed or its page is left.
  const inMain = terminal && variant === "full" && (layout === "phone" || place === "docked");
  const [opened, setOpened] = useState(inMain);
  const [closing, setClosing] = useState(false); // closed from the menu: the address follows a moment later
  if (inMain && !opened && !closing) setOpened(true);
  if (!inMain && closing) setClosing(false);
  const named = terminalCard ? (cards?.find((c) => c.id === terminalCard) ?? null) : null;
  const sessionCard = terminalCard ? named : card;
  const termNotice = terminalNotice(t, cards, sessionCard);
  const live = sessionCard ? cardTerminal(sessionCard.id) : null;

  // Switched away from it (the switch, Back): focus is not left on what just hid (XII).
  const wasInMain = useRef(inMain);
  useEffect(() => {
    if (wasInMain.current && !inMain) document.getElementById("open-terminal")?.focus();
    wasInMain.current = inMain;
  }, [inMain]);

  const showTerminal = () => {
    const here = currentRoute();
    if (here.name === "ticket") openTicketTerminal(here);
    else openTerminal(project, thread, sessionCard?.id ?? null);
  };
  const showConversation = () => {
    const here = currentRoute();
    if (here.name === "ticket") closeTicketTerminal(here);
    else closeTerminal(project, thread);
  };
  const closeIt = () => {
    if (live) dropTerminal(live.key);
    setOpened(false);
    setClosing(true);
    showConversation();
  };

  if (!known) {
    return (
      <section className="thread thread-empty">
        <p>{t("thread.unknown")}</p>
        <a className="button" href={projectHref(project)}>
          {t("thread.back")}
        </a>
      </section>
    );
  }

  const waiting = card?.lane === "waiting_on_me";
  // 013: a stopped thread of a stored conversation is continued here (Resume, Branch or a related
  // one), unless its conversation is closed (then Reopen). "rub up" only for a session no
  // conversation launched.
  const stored = threadMeta[thread]?.conversation ?? null;
  const activity =
    card === null
      ? stored
        ? null
        : t("thread.not_running", { name })
      : card.lane === "working"
        ? card.turn_from
          ? t(`thread.working_from.${card.turn_from.kind}`, { name, sender: card.turn_from.name ?? "" })
          : t("thread.working", { name })
        : null;

  // 016: other agents' terminals beside this one, where there is room (never on a phone).
  const panes = layout === "phone" ? [] : splitPanes.filter((other) => other !== thread);

  return (
    <section className={`thread thread-${variant}`} data-view={inMain ? "terminal" : "conversation"} aria-labelledby="thread-title">
      <SessionHead
        thread={thread}
        name={name}
        variant={variant}
        owner={owner}
        card={card}
        shown={shown}
        ticket={ticket}
        agent={agent}
        terminalOn={terminal}
        terminalInMain={inMain}
        onShowTerminal={showTerminal}
        onShowConversation={showConversation}
        onCloseTerminal={opened ? closeIt : null}
        onNotice={say}
        onClearFailed={setClearFailed}
      />
      {/* 013: the Lead's suggestion to close, or how a closed conversation ended (source, age, note). */}
      {ticket && variant === "full" && <SuggestionBarHost ticket={ticket} />}
      {ticket && variant === "full" && <OutcomeNote ticket={ticket} />}
      {/* Retention shortened this conversation's record (FR-006): said here as in its record. */}
      {threadMeta[thread]?.pruned && (
        <p className="thread-notice">{t("conversation.pruned")}</p>
      )}
      {/* Over the session, whichever view it is in: its exact command and the answers (Principle IV). */}
      {card && (waiting || card.error) && (
        <PermissionCard
          project={project}
          thread={thread}
          name={name}
          card={card}
          messages={messages}
          onDone={setNotice}
          onTerminal={showTerminal}
        />
      )}
      {clearFailed && (
        <p className="thread-result" role="alert">
          {t("thread.clear_failed")}
        </p>
      )}
      {notice && !(card && (waiting || card.error)) && (
        <p className="thread-result" role="status">
          {notice}
        </p>
      )}
      {/* 012 FR-036: the roster Rubban gives a lead now is not the one this session started with;
          its next conversation gets the new one. Said only when the service observed it. */}
      {card?.kind === "lead_session" && card.roster_changed === true && (
        <p className="thread-notice notice-block" role="note">
          {t("thread.roster_changed")}
        </p>
      )}
      <div className="thread-conversation" hidden={inMain}>
        {messages.length === 0 ? (
          // Never a blank pane: empty is said, with the way to start that is open now. Only an
          // invitation the box below will take; a box that waits on you or is off says why itself.
          <div className="thread-empty-note">
            <p className="thread-empty-title">{t("thread.empty_title")}</p>
            {card?.lane === "working" ? (
              // Busy on a request that did not come from this thread (from the lead, or typed in
              // the session): its reply lands here; who asked is in the activity line below.
              <p>{t(card.remote_control ? "thread.empty_working" : "thread.empty_working_no_app")}</p>
            ) : card?.composer_block_reason === "composer_disabled" ? (
              <p>{t("thread.empty_off")}</p>
            ) : (
              card !== null &&
              (card.composer_available ||
                card.composer_block_reason === "working") && (
                <p>{t("thread.empty_write")}</p>
              )
            )}
          </div>
        ) : (
          <Messages thread={thread} messages={messages} conversation={threadMeta[thread]?.conversation ?? null} />
        )}
        {card === null && stored && (!ticket || ticket.state === "open") && <StoppedThread key={stored} id={stored} />}
        <p className="thread-activity" role="status">
          {activity}
          {/* 004 US3: what the open turn did last, here where the eye already is. */}
          {card?.progress && card.lane !== "waiting_on_me" && !card.error && shown.state !== "stale" && (
            <span className="thread-progress">
              <ProgressLine progress={card.progress} shown={shown} />
            </span>
          )}
        </p>
        {/* Keyed by the conversation shown: a Restart, Clear or Resume into another one starts the
            box and its dialogs afresh, so no result of the last one stays. The draft itself is the
            thread's (FR-091) and stays. */}
        <Fragment key={threadMeta[thread]?.conversation ?? ""}>
          <Composer thread={thread} card={card} members={members} />
        </Fragment>
      </div>
      {/* Floating, the window holds it: one surface at a time. */}
      {opened && variant === "full" && (layout === "phone" || place === "docked") && (
        <div className="thread-terminal" hidden={!inMain} data-panes={panes.length + 1}>
          <div className="terminal-pane-cell">
            {panes.length > 0 && <PaneHead thread={thread} name={name} shown={shown} />}
            {termNotice !== null || live === null ? (
              <div className="terminal-unavailable">
                <p role="status">{termNotice}</p>
              </div>
            ) : (
              <MainTerminal
                termKey={live.key}
                path={live.path}
                title={t("terminal.frame_title", { name })}
                shown={inMain}
                notice={online ? null : t("terminal.feed_lost")}
              />
            )}
          </div>
          {panes.map((other, index) => (
            <SplitPane key={other} thread={other} index={index} notice={online ? null : t("terminal.feed_lost")} />
          ))}
        </div>
      )}
    </section>
  );
}

/** Where Ctrl+] goes from a terminal in the main area: the next pane's head, from which Tab enters
 *  that pane; after the last, the session head's switch (FR-015). A terminal keeps Tab for itself,
 *  so this is how a keyboard goes round the panes. */
const nextPaneStop = (index: number) =>
  document.querySelectorAll<HTMLElement>(".thread-terminal:not([hidden]) .terminal-pane-close")[index] ?? document.getElementById("open-terminal");

/** The thin line over a pane when several share the main area: which agent, in what state. */
function PaneHead({ thread, name, shown, children }: { thread: string; name: string; shown: Shown; children?: ReactNode }) {
  return (
    <div className="terminal-pane-head">
      <strong>{thread === ROOM ? name : <Ltr value={name} />}</strong>
      <StatePress shown={shown} />
      {children}
    </div>
  );
}

/** Another agent's terminal beside the open one: its own session, its own viewer. Closing the pane
 *  closes only this view; the session runs on (VI). */
function SplitPane({ thread, index, notice }: { thread: string; index: number; notice: string | null }) {
  const { t } = useTranslation();
  const { cards, workspace, project } = useLive();
  const card = cardFor(cards, thread);
  const name = thread === ROOM ? t("room.lead") : thread;
  const why = terminalNotice(t, cards, card);
  const live = card ? cardTerminal(card.id) : null;
  return (
    <div className="terminal-pane-cell">
      <PaneHead thread={thread} name={name} shown={shownFor(cards, workspace, thread)}>
        <button
          type="button"
          className="button button-quiet icon-button terminal-pane-close touch-target"
          aria-label={t("terminal.split_close", { name })}
          title={t("terminal.split_close", { name })}
          onClick={() => project && removeSplitPane(project, thread)}
        >
          <Icon name="close" size={14} />
        </button>
      </PaneHead>
      {why !== null || live === null ? (
        <div className="terminal-unavailable">
          <p role="status">{why}</p>
        </div>
      ) : (
        <TerminalSurface
          termKey={live.key}
          path={live.path}
          title={t("terminal.frame_title", { name })}
          notice={notice}
          leaveTo={() => nextPaneStop(index + 1)}
        />
      )}
    </div>
  );
}

/** A session's terminal in the main area. It stays connected while hidden, and goes with the page; it
 *  takes focus when it is switched to, unless that would bring up a phone's keyboard. */
function MainTerminal({ termKey, path, title, shown, notice }: { termKey: string; path: string; title: string; shown: boolean; notice: string | null }) {
  const state = useTerminal(termKey);
  const touch = typeof window !== "undefined" && window.matchMedia?.("(pointer: coarse)").matches;
  const canFocus = shown && state.ready && !touch;
  useEffect(() => {
    if (canFocus) focusTerminal(termKey);
  }, [canFocus, termKey]);
  // On a phone the board fits what is visible above the on-screen keyboard, so the key bar sits right
  // above it (010 FR-012); the same state the message box uses (keyboard.ts, phone.css).
  useEffect(() => {
    const vv = window.visualViewport;
    if (!shown || !vv) return;
    const root = document.documentElement;
    const fit = () => {
      if (keyboardOpen(vv.height, window.innerHeight)) {
        root.dataset.keyboard = "open";
        root.style.setProperty("--vv-h", `${Math.round(vv.height)}px`);
        // Safari scrolls the page to bring the focused field above the keyboard, though the board now
        // fits above it: that leaves the head off screen and a blank band under the key bar.
        if (window.scrollY !== 0) window.scrollTo(0, 0);
      } else {
        delete root.dataset.keyboard;
        root.style.removeProperty("--vv-h");
      }
    };
    fit();
    vv.addEventListener("resize", fit);
    window.addEventListener("scroll", fit, { passive: true }); // Safari's scroll can come after the resize
    return () => {
      vv.removeEventListener("resize", fit);
      window.removeEventListener("scroll", fit);
      delete root.dataset.keyboard;
      root.style.removeProperty("--vv-h");
    };
  }, [shown]);
  return (
    <>
      <TerminalSurface termKey={termKey} path={path} title={title} notice={notice} leaveTo={() => nextPaneStop(0)} />
      <TerminalKeys termKey={termKey} />
    </>
  );
}

/** The Lead's suggestion to close, whose dialog is the conversation's own. */
function SuggestionBarHost({ ticket }: { ticket: TicketDetail }) {
  const [closing, setClosing] = useState(false);
  return (
    <>
      <SuggestionBar ticket={ticket} onClose={() => setClosing(true)} />
      {closing && <TicketDialog kind="close_suggested" ticket={ticket} onClose={() => setClosing(false)} />}
    </>
  );
}

/** A stopped thread's conversation, read as its record view reads it: its own actions (resume,
 * branch, related) by its observed state, never offered while its ticket is closed. */
function StoppedThread({ id }: { id: string }) {
  const { t } = useTranslation();
  const [conversation, setConversation] = useState<ConversationItem | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    api.conversation(id).then(
      (r) => live && setConversation(r.conversation),
      (err: unknown) => live && setFailed(errorText(t, err)),
    );
    return () => {
      live = false;
    };
  }, [id, t]);
  if (failed)
    return (
      <p className="thread-notice" role="alert">
        {failed}
      </p>
    );
  if (!conversation || conversation.ticket_outcome) return null;
  const state = shownState(conversation);
  if (state === "running" || state === "starting") return null; // its card is on its way
  return (
    <div className="thread-stopped">
      <p className="thread-record-note">{t("thread.stopped_continue")}</p>
      <ConversationActions conversation={conversation} onChanged={setConversation} />
    </div>
  );
}
