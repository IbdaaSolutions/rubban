import { Fragment, useEffect, useId, useRef, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { api, ApiError, type CardData, type ConversationItem, type TicketDetail } from "../api";
import { Ltr } from "../components/Ltr";
import { useLockLine } from "../components/LockMark";
import { Menu } from "../components/Menu";
import { Modal } from "../components/Modal";
import { Icon } from "../components/Icon";
import { SessionControl, cardTarget } from "../components/SessionControl";
import { StateBadge } from "../components/StateBadge";
import { useStateText } from "../components/stateText";
import { relativeAge } from "../components/time";
import { PermissionCard } from "../components/PermissionCard";
import { PermissionModeBadge } from "../components/PermissionModeBadge";
import { ProgressLine } from "../components/ProgressLine";
import { Composer } from "./Composer";
import { ConversationActions } from "./ConversationActions";
import { shownState } from "../components/ConversationState";
import { errorText } from "./ConversationList";
import { cardFor, ROOM, shownFor, useLive } from "./live";
import { Messages } from "./Messages";
import { NewConversation, NewConversationDialog } from "./NewConversation";
import { useFoldedHead, useLayout } from "./layout";
import { StatusBar } from "./StatusBar";
import { ContextDrawer, ContextPane } from "./ContextPane";
import { Toolbar } from "./Toolbar";
import { useLockAction } from "./LockToggle";
import { RemoteControlDialog } from "./RemoteControl";
import { historyHref, openTerminal, projectHref, threadHref } from "./router";
import { TeamStrip } from "../components/TeamStrip";
import { setContextHidden, takeContextFocus, useContextHidden } from "./contextHidden";
import { TOOL_ICONS } from "./Toolbar";
import { openTool, toolsFor, useProjectTools } from "./workbench";
import { RosterBadge, rosterHref, rosterShown } from "./Roster";
import { TicketLine } from "./TicketLine";
import { OutcomeNote, SuggestionBar, TicketDialog, TicketMenuItems, type TicketDialogKind } from "./TicketActions";
import { agentStateKey, rosterAgent, rosterOrder, threadOf, ticketCard } from "./tickets";

// One conversation (FR-088 to FR-092, FR-100, FR-103): the lead's room or one agent. The header
// says what the session is doing; an action card says what it needs from you and lets you act;
// the terminal opens over the board, never instead of it. 011: inside a conversation (ticket) the
// thread is that agent's thread in it: its session is the one running for this conversation only,
// never the same member's session in another (FR-016), and the header names the conversation.
export function Thread({
  thread,
  variant = "full",
  owner = false,
  ticket,
}: {
  thread: string;
  variant?: "full" | "room-column";
  owner?: boolean;
  ticket?: TicketDetail;
}) {
  const { t, i18n } = useTranslation();
  const { cards, workspace, threads, elapsed, threadMeta, project } = useLive();
  const [confirm, setConfirm] = useState(false);
  // The result of an action outlives its card: the card goes away once the session moves on.
  const [notice, setNotice] = useState<string | null>(null);
  // A failed clear is shown whatever else the thread shows (akhiq T090 cycle 5).
  const [clearFailed, setClearFailed] = useState(false);
  const agent = ticket ? rosterAgent(ticket, thread) : null;
  const card = ticket ? ticketCard(cards, agent) : cardFor(cards, thread);
  const tools = useProjectTools(project); // 007: the project's, so a stopped session keeps them
  const shown = ticket ? rosterShown(agent, card) : shownFor(cards, workspace, thread);
  const text = useStateText();
  const messages = threads[thread] ?? [];
  const [seenAt, setSeenAt] = useState(messages.length);
  const [naming, setNaming] = useState(false); // "Turn on Remote Control": asking for its name
  const [starting, setStarting] = useState(false); // New conversation, from ⋯ on a phone
  const [ticketDialog, setTicketDialog] = useState<TicketDialogKind | null>(null); // 011
  const [drawer, setDrawer] = useState(false); // the live session, 768–1279: a drawer
  const layout = useLayout();
  const phone = useFoldedHead(); // a phone, or a very short screen (landscape): 010 FR-007
  const more = useRef<HTMLButtonElement>(null); // "More actions": where that dialog returns focus
  // 010 FR-007, FR-015: on a phone, ⋯ and the record's notice (ⓘ) open as bottom sheets.
  const [sheet, setSheet] = useState<"more" | "about" | null>(null);
  // One Interrupt at a time: busy (and off) until the service answers, so a double tap sends one Esc.
  const [interrupting, setInterrupting] = useState(false);
  const interruptSent = useRef(false);
  // At wide widths the live session pane may be hidden (one choice for every thread): this
  // header's "Live session" brings it back, and takes focus when the pane is hidden.
  const contextHidden = useContextHidden();
  const showContext = useRef<HTMLButtonElement>(null);
  // 006: who locked this conversation and when; controls it turns off point at this line.
  const lockId = useId();
  const lockLine = useLockLine(card?.session_lock ?? null);
  const say = (text: string) => {
    setNotice(text);
    setSeenAt(messages.length);
  };
  const lock = useLockAction(card, thread === ROOM ? t("room.lead") : thread, say);
  useEffect(() => {
    if (contextHidden && takeContextFocus("opener")) showContext.current?.focus();
  }, [contextHidden]);
  if (notice && messages.length !== seenAt) {
    setNotice(null); // a newer message says more than the notice did
    setSeenAt(messages.length);
  } else if (!notice && messages.length !== seenAt) setSeenAt(messages.length);
  const members = (workspace?.members ?? []).map((m) => m.name);
  const known = ticket ? agent !== null : thread === ROOM || members.includes(thread);
  const name = thread === ROOM ? t("room.lead") : thread; // as shown
  const role = thread === ROOM ? null : (workspace?.members?.find((m) => m.name === thread)?.role ?? null);
  const session = thread === ROOM ? "lead" : thread; // its own name: Remote Control's default title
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

  const age = card
    ? relativeAge(
        card.age_seconds === null ? null : card.age_seconds + elapsed(),
        i18n.language,
      )
    : null;
  // Where the state comes from, with its age (Constitution V: never a state without its source);
  // a state with its own sentence (Stale, Stopped, Rate-limited) says that too, beside it: two
  // sentences, never joined in code (XI).
  const detail = text.detail(shown);
  const observed = text.observed(shown) ?? age;
  // Remote Control's state comes from the session's latest Claude Code hook (002 research F-rc):
  // said with that hook and its age, like the lane's. The age is measured on the service's clock
  // where the card carries one (its own observation and that observation's age), so this device's
  // clock never skews it.
  const rcAge = card?.remote_control ? serviceAge(card, card.remote_control_observed_at, elapsed()) : null;
  const rcSrc = card?.remote_control_source ? sourceKey(card.remote_control_source) : null;
  const rcObserved =
    rcAge === null || rcSrc === null
      ? null
      : t("card.observed", { source: t(rcSrc.key, { event: rcSrc.event ?? "" }), age: relativeAge(rcAge, i18n.language) });
  const rcRequested = card?.remote_control_requested ?? null;
  // "Requested" says how long ago, on the same clock: it may wait for the session's next turn.
  const rcAskedAge = card && rcRequested ? serviceAge(card, card.remote_control_requested_at, elapsed()) : null;
  const rcPending = rcRequested
    ? rcAskedAge === null
      ? t(`thread.remote_control.pending_${rcRequested}`)
      : t("card.observed", { source: t(`thread.remote_control.pending_${rcRequested}`), age: relativeAge(rcAskedAge, i18n.language) })
    : null;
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
  // Interrupt is offered while the session works, or while it waits (then unavailable, saying
  // why); never when writing from the board is off or the session is not running.
  const offerInterrupt =
    card !== null &&
    (card.lane === "working" || waiting) &&
    card.interrupt_block_reason !== "composer_disabled";
  const interrupt = async () => {
    if (!card || interruptSent.current) return;
    interruptSent.current = true;
    setInterrupting(true);
    try {
      // What was sent, not an outcome nobody saw; "uncertain" when the service could not confirm it.
      const r = await api.interrupt(card.id);
      setNotice(t(r.outcome === "uncertain" ? "thread.interrupt_uncertain" : "thread.interrupted", { name }));
    } catch (err) {
      setNotice(errorText(t, err, ["thread.interrupt_failed", "composer.result", "errors"], { name }));
    } finally {
      interruptSent.current = false;
      setInterrupting(false);
    }
    setSeenAt(messages.length);
  };
  // Remote Control for this conversation (D-27; 002 research F-rc), as its latest hook said:
  // turned on with Claude Code's own /remote-control <name>, typed like a message (also while
  // unknown), and off through its status panel's "Disconnect this session" (only while on), both
  // only while the session is idle. While a change asked for has no later hook, neither is offered.
  const rcState = card?.remote_control_state ?? "unknown";
  const rcWritable = card !== null && card.remote_control_on_block_reason !== "composer_disabled";
  const rcOnBlock = card?.remote_control_on_block_reason ?? null;
  const rcOffBlock = card?.remote_control_off_block_reason ?? null;
  // Why an action is off, in words: the lock line while locked (who and when), else the reason.
  const blockText = (code: string): ReactNode =>
    code === "locked" && lockLine ? lockLine.node : t(`composer.blocked.${code}`, { defaultValue: t("composer.blocked.unknown") });
  const locked = card?.session_lock != null;
  // Interrupt off: said by the lock line while locked, by the waiting note while it asks.
  const interruptWhy = (waitingId: string) => (locked ? lockId : waiting ? waitingId : undefined);
  // The toolbar (and its Lock) is not shown on a phone or in the deck's room column: Lock is in ⋯.
  const toolbarShown = variant === "full" && !phone; // on the session strip; a phone's are in ⋯
  const rcFailed = (err: unknown) => {
    setNotice(errorText(t, err, ["thread.remote_control.failed", "composer.result", "errors"], { name }));
    setSeenAt(messages.length);
  };
  const remoteOn = async (title: string) => {
    if (!card) return;
    try {
      const r = await api.remoteControlOn(card.id, title);
      setNotice(t(`thread.remote_control.${r.outcome}`, { name }));
      setSeenAt(messages.length);
    } catch (err) {
      if (err instanceof ApiError && err.code.startsWith("rc_name_")) throw err; // said in the dialog
      rcFailed(err);
    }
  };
  const remoteOff = async () => {
    if (!card) return;
    try {
      const r = await api.remoteControlOff(card.id);
      setNotice(t(`thread.remote_control.${r.outcome}`, { name }));
      setSeenAt(messages.length);
    } catch (err) {
      rcFailed(err);
    }
  };

  // The thread's facts under its name: its role, what it is doing with its source and age (V),
  // what it did last, Remote Control and the lock. The subtitle beside the name, or a phone's ⋯ sheet.
  const subItems = (
    <>
      {role && <span className="thread-role">{role}</span>}
      {detail && (
        <span className="thread-detail" title={detail}>
          {detail}
        </span>
      )}
      {observed && (
        <span className="thread-age" title={observed}>
          {observed}
        </span>
      )}
      {/* 004 US3: what the open turn did last. A stale card's own words are said above. */}
      {card?.progress && shown.state !== "stale" && (
        <span className="thread-progress">
          <ProgressLine progress={card.progress} shown={shown} />
        </span>
      )}
      {card?.remote_control &&
        (card.remote_control_name ? (
          // A long name shrinks with an ellipsis on a phone; the whole of it, and what it
          // is, are said to assistive technology and shown on hover.
          <span className="thread-rc" title={t("thread.remote_control.on_named", { name: card.remote_control_name })}>
            <span className="visually-hidden">{t("thread.remote_control.on_named", { name: card.remote_control_name })}</span>
            <span aria-hidden="true">
              <span>{t("thread.remote_control.on")}</span>
              {" · "}
              <bdi dir="auto">{card.remote_control_name}</bdi>
            </span>
          </span>
        ) : (
          <span className="thread-rc" title={rcObserved ?? undefined}>{t("thread.remote_control.on")}</span>
        ))}
      {rcRequested && (
        <span className="thread-rc">{rcPending}</span>
      )}
      {lockLine && (
        <span className="thread-lock">
          <Icon name="lock" size={14} />
          <span id={lockId}>{lockLine.node}</span>
        </span>
      )}
      {/* Where the Remote Control state came from: said to assistive technology, shown on hover. */}
      {rcObserved && <span className="thread-rc-age visually-hidden">{rcObserved}</span>}
    </>
  );

  // ⋯'s actions: a dropdown, or (phone) the sheet's body. ``close`` closes either.
  const menuBody = (close: () => void) =>
    confirm ? (
      <>
        <p className="menu-note">{t("thread.confirm_clear")}</p>
        <button
          type="button"
          className="menu-item menu-danger"
          onClick={() => {
            // A failed clear says so; the messages stay (akhiq T090 cycle 4 W10).
            (!project
              ? Promise.reject(new Error("no project"))
              : ticket
                ? threadMeta[thread]?.conversation
                  ? api.clearRecord(threadMeta[thread].conversation)
                  : Promise.reject(new Error("no conversation"))
                : thread === ROOM
                ? api.roomClear(project)
                : api.threadClear(project, thread)
            ).then(
              () => setClearFailed(false),
              () => setClearFailed(true),
            );
            setConfirm(false);
            close();
          }}
        >
          {t("thread.clear")}
        </button>
        <button
          type="button"
          className="menu-item"
          onClick={() => setConfirm(false)}
        >
          {t("action.cancel")}
        </button>
      </>
    ) : (
      <>
        {/* 011: the conversation's own actions (rename, close or reopen, the Lead's switch). */}
        {ticket && variant === "full" && (
          <TicketMenuItems
            ticket={ticket}
            owner={owner}
            onOpen={(kind) => {
              close();
              setTicketDialog(kind);
            }}
          />
        )}
        {phone && variant === "full" && (
          <>
            {/* A folded head at split width (a phone in landscape): its live session is here. */}
            {layout === "split" && (
              <button
                type="button"
                className="menu-item"
                onClick={() => {
                  close();
                  setDrawer(true);
                }}
              >
                {t("context.open")}
              </button>
            )}
            <a className="menu-item" href={historyHref(project, thread)}>
              {t("history.open")}
            </a>
          </>
        )}
        {/* 007: where the toolbar is not shown (a phone, touch, a short screen), its tools are here. */}
        {!toolbarShown && variant === "full" && (
          <>
            {toolsFor(tools, card, thread, owner).map((tool) => (
              <button
                key={tool}
                type="button"
                className="menu-item"
                onClick={() => {
                  close();
                  openTool({ tool, project, thread });
                }}
              >
                {t(TOOL_ICONS[tool].label)}
              </button>
            ))}
          </>
        )}
        {phone && variant === "full" && (
          <>
            <button
              type="button"
              className="menu-item"
              onClick={() => {
                close();
                setStarting(true);
              }}
            >
              {t("new.open")}
            </button>
            {offerInterrupt && (
              <>
                <button
                  type="button"
                  className="menu-item"
                  disabled={card.interrupt_block_reason !== null || interrupting}
                  aria-busy={interrupting}
                  aria-describedby={interruptWhy("interrupt-menu-why")}
                  onClick={() => {
                    close();
                    void interrupt();
                  }}
                >
                  {t("thread.interrupt")}
                </button>
                {/* Off while it asks, and why: as the header's Interrupt says it. */}
                {waiting && (
                  <p className="menu-note" id="interrupt-menu-why">
                    {t("thread.interrupt_waiting", { name })}
                  </p>
                )}
              </>
            )}
            <hr className="menu-rule" />
          </>
        )}
        {/* Started with it and not reported yet: most likely on, so not offered. */}
        {rcWritable && !rcRequested && rcState !== "on" && rcOnBlock !== "rc_unknown" && (
          <>
            <button
              type="button"
              className="menu-item"
              disabled={rcOnBlock !== null}
              aria-describedby="rc-on-why"
              onClick={() => {
                close();
                setNaming(true);
              }}
            >
              {t("thread.remote_control.turn_on")}
            </button>
            <p className="menu-note" id="rc-on-why">
              {rcOnBlock === null
                ? t("thread.remote_control.turn_on_hint", { name })
                : blockText(rcOnBlock)}
            </p>
            <hr className="menu-rule" />
          </>
        )}
        {rcWritable && !rcRequested && rcState === "on" && (
          <>
            <button
              type="button"
              className="menu-item"
              disabled={rcOffBlock !== null}
              aria-describedby="rc-off-why"
              onClick={() => {
                close();
                void remoteOff();
              }}
            >
              {t("thread.remote_control.turn_off")}
            </button>
            <p className="menu-note" id="rc-off-why">
              {rcOffBlock === null
                ? t("thread.remote_control.turn_off_hint", { name })
                : blockText(rcOffBlock)}
            </p>
            <hr className="menu-rule" />
          </>
        )}
        {!rcWritable && card?.remote_control && (
          <>
            <p className="menu-note">{t("thread.remote_control.off_how")}</p>
            <hr className="menu-rule" />
          </>
        )}
        {/* A stopped session has no connection to tell: the block reason says why. */}
        {card !== null && card.lane !== "offline" && !rcRequested && rcState === "unknown" && (
          <>
            <p className="menu-note">{t("thread.remote_control.unknown", { name })}</p>
            <hr className="menu-rule" />
          </>
        )}
        {!toolbarShown && card && (
          <>
            <button
              type="button"
              className="menu-item"
              disabled={lock.busy}
              aria-busy={lock.busy}
              aria-describedby={`${lockId}-menu`}
              onClick={() => {
                close();
                void lock.toggle();
              }}
            >
              {t(lock.locked ? "lock.unlock" : "lock.lock")}
            </button>
            {/* What it does, and while it is off (on its way) why, in words (XII). */}
            <p className="menu-note" id={`${lockId}-menu`}>
              {lock.busy
                ? t(lock.locked ? "lock.unlocking" : "lock.locking", { name })
                : lockLine
                  ? lockLine.node
                  : t("lock.hint", { name })}
            </p>
            <hr className="menu-rule" />
          </>
        )}
        <button
          type="button"
          className="menu-item menu-danger"
          disabled={messages.length === 0}
          onClick={() => setConfirm(true)}
        >
          {t("thread.clear")}
        </button>
      </>
    );

  return (
    <section className={`thread thread-${variant}${phone ? " is-folded" : ""}`} aria-labelledby="thread-title">
      {/* 011: unfolded, the conversation line is a row of its own above the name and the
          actions, the whole head wide (a laptop's labelled actions leave the name little room). */}
      <header className={`thread-head${ticket && !phone ? " has-ticket" : ""}`}>
        {ticket && !phone && <TicketLine ticket={ticket} />}
        {ticket ? (
          // 011: back to the conversation's agents (a phone lists them on a screen of their own).
          <a className="button button-quiet icon-button thread-back" href={rosterHref(ticket, thread, "open")} aria-label={t("roster.back")}>
            <Icon name="back" />
          </a>
        ) : (
          <a className="button button-quiet icon-button thread-back" href={projectHref(project)} aria-label={t("deck.team")}>
            <Icon name="back" />
          </a>
        )}
        <div className="thread-title-block">
          {ticket && phone && <TicketLine ticket={ticket} />}
          <div className="thread-title-row">
            <h1 id="thread-title" className="thread-title">
              {thread === ROOM ? name : <Ltr value={name} />}
            </h1>
            {ticket ? <RosterBadge agent={agent} card={card} /> : <StateBadge shown={shown} />}
            {/* 010 FR-021: a mode beyond default or plan; on a folded head a press says its source and age. */}
            <PermissionModeBadge mode={card?.permission_mode} variant={phone ? "press" : "inline"} />
          </div>
          {/* On a phone the subtitle is dropped: its items are in the ⋯ sheet (010 FR-007). */}
          {!phone && <p className="thread-sub">{subItems}</p>}
        </div>
        <div className="thread-actions">
          {variant === "full" && (
            <>
              <a className="button button-quiet thread-act" href={historyHref(project, thread)} title={t("history.open")}>
                <Icon name="history" size={18} />
                <span className="label">{t("history.open")}</span>
              </a>
              <NewConversation thread={thread} className="button button-quiet thread-act" />
            </>
          )}
          {offerInterrupt && (
            <button
              id="interrupt"
              type="button"
              className="button thread-act"
              disabled={card.interrupt_block_reason !== null || interrupting}
              aria-busy={interrupting}
              title={t("thread.interrupt_hint", { name })}
              aria-describedby={interruptWhy("interrupt-why")}
              onClick={() => void interrupt()}
            >
              <Icon name="interrupt" size={18} />
              <span className="label">{t("thread.interrupt")}</span>
            </button>
          )}
          {variant === "full" && (layout === "split" || (layout === "wide" && contextHidden)) && (
            <button
              ref={showContext}
              id="context-show"
              type="button"
              className="button button-quiet thread-act"
              aria-expanded={layout === "wide" ? false : undefined}
              title={t("context.open")}
              onClick={() => (layout === "wide" ? setContextHidden(false) : setDrawer(true))}
            >
              <Icon name="panel" size={18} />
              <span className="label">{t("context.open")}</span>
            </button>
          )}
          {/* The record's notice, behind ⓘ on every layout (010 FR-017): it repeats on every visit. */}
          <button
            type="button"
            className="button button-quiet icon-button thread-about touch-target"
            aria-label={t("thread.about")}
            aria-haspopup="dialog"
            aria-expanded={sheet === "about"}
            onClick={() => setSheet("about")}
          >
            <Icon name="info" />
          </button>
          <SessionControl
            target={cardTarget(project, thread, name, card)}
            variant={phone ? "icon" : "full"}
            terminalId="open-terminal"
          />
          {phone ? (
            <button
              ref={more}
              type="button"
              className="button button-quiet icon-button thread-more touch-target"
              aria-label={t("thread.more")}
              aria-haspopup="dialog"
              aria-expanded={sheet === "more"}
              onClick={() => setSheet("more")}
            >
              <Icon name="more" />
            </button>
          ) : (
            <Menu triggerRef={more} label={t("thread.more")} button={<span aria-hidden="true">⋯</span>}>
              {menuBody}
            </Menu>
          )}
        </div>
      </header>
      {/* The session strip, right under the name (keyed as the box below: a new conversation
          starts it afresh). */}
      {variant === "full" && (
        <StatusBar
          key={`strip:${threadMeta[thread]?.conversation ?? ""}`}
          card={card}
          meta={threadMeta[thread]}
          name={name}
          sheet={phone}
          tools={
            toolbarShown && <Toolbar project={project} thread={thread} name={name} card={card} owner={owner} onNotice={say} />
          }
        />
      )}
      {/* 013: the Lead's suggestion to close, or how a closed conversation ended (source, age, note). */}
      {ticket && variant === "full" && <SuggestionBar ticket={ticket} onClose={() => setTicketDialog("close_suggested")} />}
      {ticket && variant === "full" && <OutcomeNote ticket={ticket} />}
      {phone && sheet === "more" && (
        <Modal
          variant="sheet"
          title={thread === ROOM ? name : <Ltr value={name} />}
          className="thread-sheet"
          onClose={() => {
            setSheet(null);
            setConfirm(false);
          }}
        >
          <div className="thread-sheet-facts">
            {ticket ? <RosterBadge agent={agent} card={card} /> : <StateBadge shown={shown} />}
            {subItems}
          </div>
          <div className="thread-sheet-menu" role="group" aria-label={t("thread.more")}>
            {menuBody(() => setSheet(null))}
          </div>
        </Modal>
      )}
      {sheet === "about" && (
        <Modal variant="sheet" title={t("thread.about")} className="thread-sheet" onClose={() => setSheet(null)}>
          <p className="thread-about-text">{t(thread === ROOM ? "thread.record_room" : "thread.record_agent")}</p>
          {/* FR-022: a conversation's threads are linked, never a full record of what was said. */}
          {ticket && <p className="thread-about-text">{t("roster.linked_note")}</p>}
          {card?.terminal_available && (
            <button
              type="button"
              className="button"
              onClick={() => {
                setSheet(null);
                openTerminal(project, thread, card.id);
              }}
            >
              <Icon name="terminal" size={18} />
              <span>{t("thread.full_session")}</span>
            </button>
          )}
        </Modal>
      )}
      {ticketDialog && ticket && <TicketDialog kind={ticketDialog} ticket={ticket} onClose={() => setTicketDialog(null)} />}
      {starting && project && (
        <NewConversationDialog
          project={project}
          thread={thread}
          returnFocus={more}
          onClose={() => {
            setStarting(false);
            more.current?.focus();
          }}
        />
      )}
      {drawer && layout === "split" && (
        <ContextDrawer onClose={() => setDrawer(false)}>
          <ContextPane project={project} thread={thread} name={name} card={card} />
        </ContextDrawer>
      )}
      {naming && card && (
        <RemoteControlDialog
          session={session}
          label={name}
          onTurnOn={remoteOn}
          returnFocus={more}
          onClose={() => {
            setNaming(false);
            more.current?.focus(); // back where it was opened from
          }}
        />
      )}
      {offerInterrupt && waiting && (
        <p className="thread-notice" id="interrupt-why">
          {t("thread.interrupt_waiting", { name })}
        </p>
      )}
      {card?.terminal_state === "missing" && (
        <p className="thread-notice">{t("terminal.missing")}</p>
      )}
      {/* Retention shortened this conversation's record (FR-006): said here as in its record. */}
      {threadMeta[thread]?.pruned && (
        <p className="thread-notice">{t("conversation.pruned")}</p>
      )}
      {card && (waiting || card.error) && (
        <PermissionCard
          project={project}
          thread={thread}
          name={name}
          card={card}
          messages={messages}
          onDone={setNotice}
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
      {thread === ROOM && layout === "phone" && !ticket && (
        <TeamStrip
          items={members.map((m) => ({
            thread: m,
            name: m,
            lead: false,
            href: threadHref(project, m),
            shown: shownFor(cards, workspace, m),
          }))}
        />
      )}
      {/* 011: on a phone, the conversation's other agents, one tap away (never every member). */}
      {ticket && layout === "phone" && rosterOrder(ticket).length > 1 && (
        <TeamStrip
          label={t("roster.heading")}
          items={rosterOrder(ticket)
            .filter((a) => threadOf(a.agent) !== thread)
            .map((a) => {
              const c = ticketCard(cards, a);
              return {
                thread: threadOf(a.agent),
                name: a.agent === "" ? t("room.lead") : a.agent,
                lead: a.agent === "",
                href: rosterHref(ticket, threadOf(a.agent)),
                shown: rosterShown(a, c),
                word: c ? undefined : t(agentStateKey(a)),
              };
            })}
        />
      )}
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
      </p>
      {/* Keyed by the conversation shown: a Restart, Clear or Resume into another one starts the
          box, toolbar and status bar afresh, so no result or dialog of the last one stays. The
          draft itself is the thread's (FR-091) and stays. */}
      <Fragment key={threadMeta[thread]?.conversation ?? ""}>
        <Composer thread={thread} card={card} members={members} />
      </Fragment>
    </section>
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

/** Seconds since ``at``, on the service's clock where the card carries one. */
function serviceAge(card: CardData, at: string | null, sinceReceived: number): number | null {
  const read = at === null ? NaN : Date.parse(at);
  if (Number.isNaN(read)) return null;
  const seen = card.observed_at === null ? NaN : Date.parse(card.observed_at);
  const serviceNow =
    Number.isNaN(seen) || card.age_seconds === null ? Date.now() : seen + (card.age_seconds + sinceReceived) * 1000;
  // A reading slightly ahead of the clock it is measured on reads as just now.
  return Math.max(0, (serviceNow - read) / 1000);
}

function sourceKey(source: string): { key: string; event?: string } {
  if (source.startsWith("hook:"))
    return { key: "source.hook", event: source.slice(5) };
  if (source === "board:answer") return { key: "source.board" };
  if (source.startsWith("board:")) return { key: "source.board_action" }; // e.g. its Interrupt
  return { key: `source.${source}` };
}
