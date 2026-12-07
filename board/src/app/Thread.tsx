import { Fragment, useCallback, useEffect, useRef, useState, type CSSProperties } from "react";
import { useTranslation } from "react-i18next";

import { api, type ConversationItem, type TicketDetail } from "../api";
import { Divider } from "../components/Divider";
import { PermissionCard } from "../components/PermissionCard";
import { ProgressLine } from "../components/ProgressLine";
import { Composer } from "./Composer";
import { ConversationActions } from "./ConversationActions";
import { shownState } from "../components/ConversationState";
import { errorText } from "./ConversationList";
import { cardFor, ROOM, shownFor, useLive } from "./live";
import { Messages } from "./Messages";
import { keyboardOpen } from "./keyboard";
import { BOTH_MIN, BOTH_SIDE_COLUMN, BOTH_SIDE_ROW, bothSplit, clampBoth, useWindowRem, type BothSplit } from "./deviceLook";
import { useFoldedHead, useLayout } from "./layout";
import { closeTerminal, currentRoute, openTerminal, openTicketTerminal, closeTicketTerminal, projectHref } from "./router";
import { rosterShown } from "./Roster";
import { SessionHead } from "./SessionHead";
import { OutcomeNote, SuggestionBar, TicketDialog } from "./TicketActions";
import { terminalNotice } from "./TerminalHost";
import { TerminalKeys } from "./TerminalControls";
import { closeTerminal as dropTerminal, focusTerminal, useTerminal } from "./terminal/terminalStore";
import { cardTerminal } from "./terminal/terminalRoutes";
import { TerminalSurface } from "./terminal/TerminalSurface";
import { paneStop, TerminalPanes } from "./TerminalPanes";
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
  user = "",
  variant = "full",
  owner = false,
  ticket,
  terminal = false,
  terminalCard = null,
}: {
  thread: string;
  /** The signed-in user (Me.id, else the username): whose terminal panes these are on this device. */
  user?: string;
  variant?: "full" | "room-column";
  owner?: boolean;
  ticket?: TicketDetail;
  /** The address asks for this session's terminal. */
  terminal?: boolean;
  /** A launch the address names: that exact one, never the first by name (005 research R2). */
  terminalCard?: string | null;
}) {
  const { t, i18n } = useTranslation();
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
  // 019 US4: Both, the conversation beside (or above) the terminal area, one divider between. Only
  // with the terminal Docked, never where the sidebar is a drawer (a phone, a short window), and only
  // while this session's own area holds both sides' minimums (research R8); otherwise the switch's
  // one-at-a-time places stand and the split is kept for later (FR-012, FR-013).
  const windowRem = useWindowRem(); // re-measured on resize and on a new text size
  const drawer = useFoldedHead();
  const bothStore = bothSplit(user, project ?? "");
  const split = bothStore.use();
  const [liveRatio, setLiveRatio] = useState<number | null>(null);
  const bodyRef = useRef<HTMLDivElement | null>(null);
  const [bodyEl, setBodyEl] = useState<HTMLDivElement | null>(null);
  const holdBody = useCallback((el: HTMLDivElement | null) => {
    bodyRef.current = el;
    setBodyEl(el);
  }, []);
  const [area, setArea] = useState<HTMLElement | null>(null);
  const size = useBoxSize(area);
  const remPx = window.innerWidth / windowRem || 16; // the root font size, in pixels
  const headPx = HEAD_REM() * remPx; // the session head over the body
  const sideMin = (dir: BothSplit["dir"]) => (dir === "row" ? BOTH_SIDE_ROW : BOTH_SIDE_COLUMN) * remPx;
  // Each side's least share of a span: 1 (does not fit) when the span is unknown or too small.
  const lowOf = (dir: BothSplit["dir"], span: number) => (span > 0 ? Math.max(BOTH_MIN, sideMin(dir) / span) : 1);
  const fits = (dir: BothSplit["dir"]) => lowOf(dir, dir === "row" ? size.w : size.h - headPx) < 0.5;
  // The remembered direction, or the other one while only that one fits (the remembered one waits).
  const other = split.dir === "row" ? "column" : "row";
  const dir = fits(split.dir) || !fits(other) ? split.dir : other;
  const canBoth = variant === "full" && !drawer && place === "docked" && !!project && fits(dir);
  const showBoth = canBoth && inMain && split.on;
  // Shown, its limits come from the body itself (what sits over it, a card or a notice, is not
  // counted twice), never tighter than an even split, so it does not flip off and on.
  const body = useBoxSize(showBoth ? bodyEl : null);
  const lowNeeded = lowOf(dir, dir === "row" ? body.w || size.w : body.h || size.h - headPx);
  const low = Math.min(0.5, lowNeeded);
  const locked = lowNeeded >= 0.5; // no room to move it: nothing a key or a press does is stored
  const shownRatio = Math.min(1 - low, Math.max(low, liveRatio ?? split.ratio)); // clamped, never stored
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

  // The switch's other places turn Both off only where Both could be chosen: in a fallback (too
  // narrow) it is kept for when there is room again (US4 scenario 4).
  const showTerminal = () => {
    if (split.on && canBoth) bothStore.set({ ...split, on: false });
    if (terminal) return; // already the terminal's address (leaving Both): no second history entry
    const here = currentRoute();
    if (here.name === "ticket") openTicketTerminal(here);
    else openTerminal(project, thread, sessionCard?.id ?? null);
  };
  const showConversation = () => {
    if (split.on && canBoth) bothStore.set({ ...split, on: false });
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

  const selfTerminal =
    termNotice !== null || live === null ? (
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
    );

  return (
    <section ref={setArea} className={`thread thread-${variant}`} data-view={showBoth ? "both" : inMain ? "terminal" : "conversation"} aria-labelledby="thread-title">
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
        both={
          canBoth
            ? {
                on: split.on,
                dir,
                onBoth: () => {
                  bothStore.set({ ...split, on: true });
                  if (!inMain) {
                    const here = currentRoute();
                    if (here.name === "ticket") openTicketTerminal(here);
                    else openTerminal(project, thread, sessionCard?.id ?? null);
                  }
                },
                onDir: fits(dir === "row" ? "column" : "row") ? (next) => bothStore.set({ ...split, dir: next }) : null,
              }
            : null
        }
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
          onTerminal={() => (terminal && live ? focusTerminal(live.key) : showTerminal())} /* in Both: already on screen, so focus it */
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
      {/* Always this one box, so switching to Both never remounts the conversation or the terminal. */}
      <div
        ref={holdBody}
        className="thread-body"
        data-both={showBoth ? dir : undefined}
        style={showBoth ? ({ "--both": String(shownRatio) } as CSSProperties) : undefined}
      >
      <div className="thread-conversation" hidden={inMain && !showBoth}>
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
      {showBoth && (
        <Divider
          className="both-divider"
          axis={dir === "row" ? "inline" : "block"}
          value={shownRatio}
          min={low}
          max={1 - low}
          step={0.05}
          bigStep={0.15}
          reset={0.5}
          label={t("session.both_divider")}
          valueText={(v) => t("session.both_value", { share: new Intl.NumberFormat(i18n.language, { style: "percent" }).format(v) })}
          fromPointer={(e, rtl) => {
            const r = bodyRef.current?.getBoundingClientRect();
            if (!r) return split.ratio;
            if (dir === "column") return (e.clientY - r.top) / r.height;
            return (rtl ? r.right - e.clientX : e.clientX - r.left) / r.width;
          }}
          onLive={setLiveRatio}
          onChange={(v) => !locked && bothStore.set({ ...split, ratio: clampBoth(v) })}
        />
      )}
      {/* Floating, the window holds it: one surface at a time. */}
      {opened && variant === "full" && (layout === "phone" || place === "docked") && (
        <div className="thread-terminal" hidden={!inMain}>
          {layout === "phone" || !project ? (
            selfTerminal
          ) : (
            // 016: other sessions' terminals beside this one, in panes (never on a phone).
            <TerminalPanes
              user={user}
              project={project}
              owner={owner}
              hidden={!inMain}
              notice={online ? null : t("terminal.feed_lost")}
              self={{ thread, name, shown, ticket: ticket ? { id: ticket.id, ref: ticket.ref } : null, card: sessionCard?.id ?? null }}
            >
              {selfTerminal}
            </TerminalPanes>
          )}
        </div>
      )}
      </div>
    </section>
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
      <TerminalSurface termKey={termKey} path={path} title={title} notice={notice} leaveTo={() => paneStop(1)} />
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

/** An element's border-box size in pixels, kept current by a ResizeObserver; 0 × 0 without the element
 *  (or an observer), so a size measured before never outlives what it measured. */
function useBoxSize(el: HTMLElement | null): { w: number; h: number } {
  const [seen, setSeen] = useState<{ of: HTMLElement | null; w: number; h: number }>({ of: null, w: 0, h: 0 });
  useEffect(() => {
    if (!el || typeof ResizeObserver === "undefined") return;
    const watch = new ResizeObserver(([entry]) => {
      const box = entry?.borderBoxSize[0];
      const w = box ? box.inlineSize : (entry?.contentRect.width ?? 0);
      const h = box ? box.blockSize : (entry?.contentRect.height ?? 0);
      setSeen((was) => (was.of === el && Math.abs(was.w - w) < 1 && Math.abs(was.h - h) < 1 ? was : { of: el, w, h }));
    });
    watch.observe(el);
    return () => {
      watch.disconnect();
      setSeen({ of: null, w: 0, h: 0 }); // measured again when it is back
    };
  }, [el]);
  return el && seen.of === el ? { w: seen.w, h: seen.h } : { w: 0, h: 0 };
}

/** The session head's height in rem, from its token (--head-h), read once: it is in rem, so a new text
 *  size does not change it. */
let headRem: number | null = null;
function HEAD_REM(): number {
  headRem ??= parseFloat(getComputedStyle(document.documentElement).getPropertyValue("--head-h")) || 2.75;
  return headRem;
}
