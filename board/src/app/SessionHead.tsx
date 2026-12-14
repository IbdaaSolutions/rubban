import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { api, ApiError, type CardData, type RosterAgent, type TicketDetail } from "../api";
import { sourceText } from "../components/ConversationState";
import { type Shown } from "../components/displayState";
import { Icon, type IconName } from "../components/Icon";
import { useLockLine } from "../components/LockMark";
import { Ltr } from "../components/Ltr";
import { Menu } from "../components/Menu";
import { Modal } from "../components/Modal";
import { PermissionModeBadge } from "../components/PermissionModeBadge";
import { ProgressLine } from "../components/ProgressLine";
import { RosterBadge } from "./Roster";
import { StateBadge } from "../components/StateBadge";
import { StatePress } from "../components/StatePress";
import { useStateText } from "../components/stateText";
import { useTicker } from "../components/ticker";
import { relativeAge } from "../components/time";
import { showWhy } from "../components/WhyNote";
import { Confirm } from "./ConversationActions";
import { errorText } from "./ConversationList";
import { AgentThreads, useOpenTickets } from "./LeftPane";
import { ROOM, useLive } from "./live";
import { agentStateKey, outcomeKey } from "./tickets";
import { useFoldedHead, useLayout } from "./layout";
import { useLockAction } from "./LockToggle";
import { NewConversationDialog } from "./NewConversation";
import { RemoteControlDialog } from "./RemoteControl";
import { historyHref, navigate } from "./router";
import { setSessionCommands, type SessionCommand } from "./sessionCommands";
import { ContextHigh, SessionDetails } from "./SessionDetails";
import { SidebarButton } from "./Sidebar";
import { TerminalPlaceControl, TerminalSizeControl } from "./TerminalControls";
import { TicketLine } from "./TicketLine";
import { TicketDialog, TicketMenuItems, type TicketDialogKind } from "./TicketActions";
import { sidebarCollapsed } from "./viewPrefs";
import { openTool, toolsFor, useProjectTools, type ToolMode } from "./workbench";

// 016 FR-027: one thin line over a session, the audit's "keep, one line": the name; word, source and
// age together where there is room (a press on word and age where there is not, research L2); lock
// and a mode beyond the default at rest (Principle IV); the context meter past its threshold; the
// switch between conversation and terminal; and one menu holding what the head, the tool strip, the
// status strip and the terminal's own head used to show. The same menu is a sheet on a phone.

/** Each workbench tool's icon and name, as the menu shows it. */
const TOOL_ICONS: Record<ToolMode, { icon: IconName; label: string }> = {
  files: { icon: "file", label: "toolbar.files" },
  prs: { icon: "pull_request", label: "toolbar.prs" },
  memory: { icon: "memory", label: "toolbar.memory" },
  partner: { icon: "shell", label: "toolbar.partner" },
};

export function SessionHead({
  thread,
  name,
  variant,
  owner,
  card,
  shown,
  ticket,
  agent,
  terminalOn,
  terminalInMain,
  onShowTerminal,
  onShowConversation,
  both = null,
  onCloseTerminal,
  onNotice,
  onClearFailed,
}: {
  thread: string;
  name: string;
  variant: "full" | "room-column";
  owner: boolean;
  card: CardData | null;
  shown: Shown;
  ticket?: TicketDetail;
  agent: RosterAgent | null;
  /** The terminal is what the switch shows now (in the main area, or floating over it). */
  terminalOn: boolean;
  /** It is in the main area, so its size and place belong in this menu. */
  terminalInMain: boolean;
  onShowTerminal: () => void;
  onShowConversation: () => void;
  /** 019 US4: the third place, the conversation and the terminal area together; null where it
   *  cannot be (a phone, a narrow window, a terminal set to Overlay or Floating). */
  both?: BothControl | null;
  /** Close its connection, not just its view; null while none is open here. */
  onCloseTerminal: (() => void) | null;
  onNotice: (text: string | null) => void;
  onClearFailed: (failed: boolean) => void;
}) {
  const { t, i18n } = useTranslation();
  const { workspace, threads, elapsed, threadMeta, project } = useLive();
  const tools = useProjectTools(project); // 007: the project's, so a stopped session keeps them
  const text = useStateText();
  const layout = useLayout();
  const folded = useFoldedHead();
  const collapsed = sidebarCollapsed.use();
  useTicker(10_000); // ages move on with no new event (FR-021)
  const messages = threads[thread] ?? [];
  const [confirm, setConfirm] = useState<"clear" | "remove" | null>(null);
  const [naming, setNaming] = useState(false); // "Turn on Remote Control": asking for its name
  const [starting, setStarting] = useState(false); // New conversation
  const [ticketDialog, setTicketDialog] = useState<TicketDialogKind | null>(null); // 011
  const [sheet, setSheet] = useState<"more" | "about" | "details" | null>(null);
  const more = useRef<HTMLButtonElement>(null); // ⋯: where its dialogs return focus
  // One Interrupt at a time: busy (and off) until the service answers, so a double tap sends one Esc.
  const [interrupting, setInterrupting] = useState(false);
  const interruptSent = useRef(false);
  // 006: who locked this conversation and when; controls it turns off point at this line.
  const lockId = useId();
  const lockLine = useLockLine(card?.session_lock ?? null);
  const lock = useLockAction(card, name, onNotice);
  const role = thread === ROOM ? null : (workspace?.members?.find((m) => m.name === thread)?.role ?? null);
  const session = thread === ROOM ? "lead" : thread; // its own name: Remote Control's default title
  const waiting = card?.lane === "waiting_on_me";
  const open = useOpenTickets(project);
  const agentIndex = thread === ROOM ? ("lead" as const) : (workspace?.members ?? []).findIndex((m) => m.name === thread);

  // Where the state comes from, with its age (Constitution V: never a state without its source).
  const age = card
    ? relativeAge(card.age_seconds === null ? null : card.age_seconds + elapsed(), i18n.language)
    : null;
  const observed = text.observed(shown) ?? age;
  const detail = text.detail(shown);

  // Remote Control's state comes from the session's latest Claude Code hook (002 research F-rc):
  // said with that hook and its age, like the lane's. The age is measured on the service's clock
  // where the card carries one (its own observation and that observation's age), so this device's
  // clock never skews it.
  const rcAge = card?.remote_control ? serviceAge(card, card.remote_control_observed_at, elapsed()) : null;
  const rcSource = card?.remote_control_source ? sourceText(t, card.remote_control_source) : null;
  const rcObserved =
    rcAge === null || rcSource === null ? null : t("card.observed", { source: rcSource, age: relativeAge(rcAge, i18n.language) });
  const rcRequested = card?.remote_control_requested ?? null;
  // "Requested" says how long ago, on the same clock: it may wait for the session's next turn.
  const rcAskedAge = card && rcRequested ? serviceAge(card, card.remote_control_requested_at, elapsed()) : null;
  const rcPending = rcRequested
    ? rcAskedAge === null
      ? t(`thread.remote_control.pending_${rcRequested}`)
      : t("card.observed", { source: t(`thread.remote_control.pending_${rcRequested}`), age: relativeAge(rcAskedAge, i18n.language) })
    : null;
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
  const rcFailed = (err: unknown) => onNotice(errorText(t, err, ["thread.remote_control.failed", "composer.result", "errors"], { name }));
  const remoteOn = async (title: string) => {
    if (!card) return;
    try {
      const r = await api.remoteControlOn(card.id, title);
      onNotice(t(`thread.remote_control.${r.outcome}`, { name }));
    } catch (err) {
      if (err instanceof ApiError && err.code.startsWith("rc_name_")) throw err; // said in the dialog
      rcFailed(err);
    }
  };
  const remoteOff = async () => {
    if (!card) return;
    try {
      const r = await api.remoteControlOff(card.id);
      onNotice(t(`thread.remote_control.${r.outcome}`, { name }));
    } catch (err) {
      rcFailed(err);
    }
  };

  // Interrupt is offered while the session works, or while it waits (then unavailable, saying
  // why); never when writing from the board is off or the session is not running.
  const offerInterrupt =
    card !== null && (card.lane === "working" || waiting) && card.interrupt_block_reason !== "composer_disabled";
  const interruptOff = card === null || card.interrupt_block_reason !== null || interrupting;
  const interrupt = async () => {
    if (!card || interruptSent.current) return;
    interruptSent.current = true;
    setInterrupting(true);
    try {
      // What was sent, not an outcome nobody saw; "uncertain" when the service could not confirm it.
      const r = await api.interrupt(card.id);
      onNotice(t(r.outcome === "uncertain" ? "thread.interrupt_uncertain" : "thread.interrupted", { name }));
    } catch (err) {
      onNotice(errorText(t, err, ["thread.interrupt_failed", "composer.result", "errors"], { name }));
    } finally {
      interruptSent.current = false;
      setInterrupting(false);
    }
  };

  const terminalWhy =
    card === null
      ? t("session.not_running")
      : card.terminal_state === "off"
        ? t("terminal.off")
        : null;
  const appWhy = card === null ? t("session.not_running") : card.remote_control?.url ? null : t("session.no_app");
  const shownTools = variant === "full" ? toolsFor(tools, card, thread, owner) : [];
  const details = () => setSheet("details");
  const firstAgent = ticket && agent ? agent.agent === ticket.started_agent : true;
  const removable = ticket !== undefined && agent !== null && !firstAgent && agent.agent !== "";

  // 016 FR-031: what this menu holds, also from the command palette while this session is open.
  const commands: SessionCommand[] = [
      { id: "s-details", label: t("statusbar.label"), run: details },
      ...(terminalOn
        ? [{ id: "s-conversation", label: t("session.conversation"), run: onShowConversation }]
        : terminalWhy === null
          ? [{ id: "s-terminal", label: t("thread.terminal"), run: onShowTerminal }]
          : []),
      { id: "s-history", label: t("history.open"), run: () => navigate(historyHref(project, thread)) },
      ...(project ? [{ id: "s-new", label: t("new.open"), run: () => setStarting(true) }] : []),
      ...(offerInterrupt && !interruptOff ? [{ id: "s-interrupt", label: t("thread.interrupt"), run: () => void interrupt() }] : []),
      ...shownTools.map((tool) => ({ id: `s-${tool}`, label: t(TOOL_ICONS[tool].label), run: () => openTool({ tool, project, thread }) })),
  ];
  // A compact head holds no menu, and must not touch the full one's.
  useEffect(() => {
    if (variant === "full") setSessionCommands(commands);
  });
  useEffect(() => {
    if (variant === "full") return () => setSessionCommands([]);
  }, [variant]);

  const rowFacts = (
    <div className="thread-sub">
      {ticket && <TicketLine ticket={ticket} />}
      {ticket && agent?.thread_id && (
        <p className="thread-sub-line">
          <span>{t("roster.thread_id")}</span> <Ltr value={agent.thread_id} />
        </p>
      )}
      {ticket && agent?.agent === ticket.started_agent && <p className="roster-first">{t("roster.started_here")}</p>}
      <p className="thread-sub-state">
        {ticket ? <RosterBadge agent={agent} card={card} /> : <StateBadge shown={shown} />}
        {observed && <span className="thread-age">{observed}</span>}
      </p>
      {detail && <p className="thread-detail">{detail}</p>}
      {role && <p className="thread-role">{role}</p>}
      {/* 004 US3: what the open turn did last. A stale card's own words are said under the head. */}
      {card?.progress && shown.state !== "stale" && (
        <p className="thread-progress">
          <ProgressLine progress={card.progress} shown={shown} />
        </p>
      )}
      {card?.remote_control &&
        (card.remote_control_name ? (
          <p className="thread-rc">{t("thread.remote_control.on_named", { name: card.remote_control_name })}</p>
        ) : (
          <p className="thread-rc">{t("thread.remote_control.on")}</p>
        ))}
      {rcObserved && <p className="thread-rc-age">{rcObserved}</p>}
      {rcRequested && <p className="thread-rc">{rcPending}</p>}
      {lockLine && (
        <p className="thread-lock-line">
          <Icon name="lock" size={14} />
          <span>{lockLine.node}</span>
        </p>
      )}
    </div>
  );

  const menuItem = (icon: IconName, label: string, run: () => void) => (
    <button type="button" className="menu-item menu-place" onClick={run}>
      <Icon name={icon} size={18} />
      <span>{label}</span>
    </button>
  );

  // ⋯'s actions: a dropdown, or (a phone) the sheet's body. ``close`` closes either.
  const menuBody = (close: () => void) =>
    confirm === "clear" ? (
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
              () => onClearFailed(false),
              () => onClearFailed(true),
            );
            setConfirm(null);
            close();
          }}
        >
          {t("thread.clear")}
        </button>
        <button type="button" className="menu-item" onClick={() => setConfirm(null)}>
          {t("action.cancel")}
        </button>
      </>
    ) : confirm === "remove" && ticket && agent ? (
      <Confirm
        text={t("roster.remove_confirm", { name })}
        confirmLabel={t("roster.remove")}
        onCancel={() => setConfirm(null)}
        onConfirm={() => {
          setConfirm(null);
          close();
          api.tickets.removeAgent(ticket.id, agent.agent).then(
            () => onNotice(t("roster.removed", { name })),
            (err: unknown) => onNotice(errorText(t, err, ["roster.remove_refused", "errors"], { name })),
          );
        }}
      />
    ) : (
      <>
        {variant === "room-column" && terminalWhy === null &&
          menuItem("terminal", t("thread.terminal"), () => {
            close();
            onShowTerminal();
          })}
        {menuItem("info", t("statusbar.label"), () => {
          close();
          details();
        })}
        {/* The record's notice (010 FR-017): it repeats on every visit, so one press away. */}
        {menuItem("record", t("thread.about"), () => {
          close();
          setSheet("about");
        })}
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
        {removable && (
          <button type="button" className="menu-item" onClick={() => setConfirm("remove")}>
            {t("roster.remove")}
          </button>
        )}
        <hr className="menu-rule" />
        {variant === "full" && (
          <a className="menu-item menu-place" href={historyHref(project, thread)} onClick={close}>
            <Icon name="history" size={18} />
            <span>{t("history.open")}</span>
          </a>
        )}
        {variant === "full" && project &&
          menuItem("new", t("new.open"), () => {
            close();
            setStarting(true);
          })}
        {/* 007: the session's workbench tools, only those that are built and turned on. */}
        {shownTools.map((tool) => (
          <span key={tool} className="menu-item-wrap">
            {menuItem(TOOL_ICONS[tool].icon, t(TOOL_ICONS[tool].label), () => {
              close();
              openTool({ tool, project, thread });
            })}
          </span>
        ))}
        {offerInterrupt && (
          <>
            <hr className="menu-rule" />
            <button
              id="interrupt"
              type="button"
              className="menu-item menu-place"
              disabled={interruptOff}
              aria-busy={interrupting}
              title={t("thread.interrupt_hint", { name })}
              aria-describedby={card?.session_lock != null ? lockId : waiting ? "interrupt-menu-why" : undefined}
              onClick={() => {
                close();
                void interrupt();
              }}
            >
              <Icon name="interrupt" size={18} />
              <span>{t("thread.interrupt")}</span>
            </button>
            {/* Off while it asks, and why (Principle IV: Esc would answer its question). */}
            {waiting && (
              <p className="menu-note" id="interrupt-menu-why">
                {t("thread.interrupt_waiting", { name })}
              </p>
            )}
          </>
        )}
        <hr className="menu-rule" />
        {/* The Claude app: the real session, one action away (Constitution VI, 005 FR-020). */}
        {appWhy === null && card?.remote_control ? (
          <a className="menu-item menu-place" href={card.remote_control.url} target="_blank" rel="noreferrer noopener" onClick={close}>
            <Icon name="open_app" size={18} />
            <span>{t("card.open_remote")}</span>
          </a>
        ) : (
          <button type="button" className="menu-item menu-place" aria-disabled="true" onClick={(e) => appWhy && showWhy(appWhy, e.currentTarget)}>
            <Icon name="open_app" size={18} />
            <span>{t("card.open_remote")}</span>
            <span className="entry-note">{appWhy}</span>
          </button>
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
              {rcOnBlock === null ? t("thread.remote_control.turn_on_hint", { name }) : blockText(rcOnBlock)}
            </p>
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
              {rcOffBlock === null ? t("thread.remote_control.turn_off_hint", { name }) : blockText(rcOffBlock)}
            </p>
          </>
        )}
        {rcRequested && <p className="menu-note">{rcPending}</p>}
        {!rcWritable && card?.remote_control && <p className="menu-note">{t("thread.remote_control.off_how")}</p>}
        {/* A stopped session has no connection to tell: the block reason says why. */}
        {card !== null && card.lane !== "offline" && !rcRequested && rcState === "unknown" && (
          <p className="menu-note">{t("thread.remote_control.unknown", { name })}</p>
        )}
        {card && (
          <>
            <hr className="menu-rule" />
            <button
              type="button"
              className="menu-item menu-place"
              disabled={lock.busy}
              aria-busy={lock.busy}
              aria-pressed={lock.locked}
              aria-describedby={`${lockId}-menu`}
              onClick={() => {
                close();
                void lock.toggle();
              }}
            >
              <Icon name="lock" size={18} />
              <span>{t(lock.locked ? "lock.unlock" : "lock.lock")}</span>
            </button>
            {/* What it does, and while it is off (on its way) why, in words (XII). */}
            <p className="menu-note" id={`${lockId}-menu`}>
              {lock.busy ? t(lock.locked ? "lock.unlocking" : "lock.locking", { name }) : lockLine ? lockLine.node : t("lock.hint", { name })}
            </p>
          </>
        )}
        {/* The terminal head's own controls, while the terminal is in the main area. */}
        {terminalInMain && (
          <>
            <hr className="menu-rule" />
            <p className="menu-note terminal-key-hint">{t("terminal.leave_hint")}</p>
            <p className="menu-note terminal-key-hint">{t("terminal.select_hint")}</p>
            <div className="menu-row">
              <span>{t("terminal.size")}</span>
              <TerminalSizeControl />
            </div>
            {layout !== "phone" && (
              <div className="menu-row">
                <span>{t("terminal.place")}</span>
                <TerminalPlaceControl onChosen={close} />
              </div>
            )}
            {onCloseTerminal && menuItem("close", t("terminal.close"), () => {
              close();
              onCloseTerminal();
            })}
          </>
        )}
        <hr className="menu-rule" />
        <button type="button" className="menu-item menu-danger" disabled={messages.length === 0} onClick={() => setConfirm("clear")}>
          {t("thread.clear")}
        </button>
      </>
    );

  const showToggle = variant === "full" && (folded || collapsed);
  const stateRoom = layout === "wide" && !folded && variant === "full";
  const locked = card?.session_lock != null;
  return (
    <>
      <header className="thread-head">
        {showToggle && <SidebarButton drawer={folded} />}
        <div className="head-title">
          <h1 id="thread-title" className="thread-title" title={name}>
            {thread === ROOM ? name : <Ltr value={name} />}
          </h1>
          {ticket && (
            <span className="ticket-ref" title={ticket.title || t("history.untitled")}>
              <Ltr value={ticket.ref} />
            </span>
          )}
          {/* 011 FR-040: a closed (or archived) conversation says so at rest; how it ended, too. */}
          {ticket && ticket.state !== "open" && (
            <span className="ticket-state">
              {ticket.outcome
                ? t("outcome.state_line", { state: t(`roster.ticket_state.${ticket.state}`), outcome: t(...outcomeKey(ticket.outcome)) })
                : t(`roster.ticket_state.${ticket.state}`)}
            </span>
          )}
          {!stateRoom && (
            <span className="head-state">
              <StatePress shown={shown} word={ticket && !card ? rosterWord(t, agent) : undefined} glyph />
            </span>
          )}
        </div>
        {stateRoom && (
          // FR-023: word, source and age on screen together.
          <p className="head-state head-state-line">
            {ticket ? <RosterBadge agent={agent} card={card} /> : <StateBadge shown={shown} />}
            {observed && (
              <span className="thread-age" title={observed}>
                {observed}
              </span>
            )}
          </p>
        )}
        {/* Principle IV: stays visible at rest, in words as well as its shape. */}
        {locked && (
          <span className="thread-lock" title={lockLine?.text}>
            <Icon name="lock" size={14} />
            <span>{t("lock.mark")}</span>
            <span id={lockId} className="visually-hidden">
              {lockLine?.node}
            </span>
          </span>
        )}
        <PermissionModeBadge mode={card?.permission_mode} variant={stateRoom ? "inline" : "press"} />
        {/* Remote Control, as its latest hook said (D-27); where the line has no room, in the
            session's facts and the menu. A long name gives way first; the whole is said and on hover. */}
        {stateRoom && card?.remote_control && (
          <span className="thread-rc head-rc" title={card.remote_control_name ? t("thread.remote_control.on_named", { name: card.remote_control_name }) : (rcObserved ?? undefined)}>
            {card.remote_control_name && <span className="visually-hidden">{t("thread.remote_control.on_named", { name: card.remote_control_name })}</span>}
            <span aria-hidden={card.remote_control_name ? "true" : undefined}>{t("thread.remote_control.on")}</span>
            {rcObserved && <span className="thread-rc-age visually-hidden">{rcObserved}</span>}
          </span>
        )}
        {rcRequested && stateRoom && (
          <span className="thread-rc head-rc" title={rcPending ?? undefined}>
            {rcPending}
          </span>
        )}
        <ContextHigh card={card} />
        <div className="thread-actions">
          {variant === "full" && (
            <ViewSwitch
              terminal={terminalOn}
              terminalWhy={terminalWhy}
              iconsOnly={folded}
              onTerminal={onShowTerminal}
              onConversation={onShowConversation}
              both={both}
            />
          )}
          {folded ? (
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
            <Menu triggerRef={more} label={t("thread.more")} button={<Icon name="more" />}>
              {menuBody}
            </Menu>
          )}
        </div>
      </header>
      {/* A state with its own sentence (Stale, Stopped, Rate-limited) says it under the head: two
          sentences beside the source, never joined in code (XI), and never only behind a press. */}
      {detail && <p className="thread-notice thread-detail">{detail}</p>}
      {folded && sheet === "more" && (
        <Modal
          variant="sheet"
          title={thread === ROOM ? name : <Ltr value={name} />}
          className="thread-sheet"
          onClose={() => {
            setSheet(null);
            setConfirm(null);
          }}
        >
          <div className="thread-sheet-menu" role="group" aria-label={t("thread.more")}>
            {menuBody(() => setSheet(null))}
          </div>
        </Modal>
      )}
      {sheet === "details" && (
        <SessionDetails key={threadMeta[thread]?.conversation ?? ""} card={card} meta={threadMeta[thread]} name={name} head={rowFacts} onClose={() => setSheet(null)} returnFocus={more}>
          {project && variant === "full" && <AgentThreads project={project} thread={thread} items={open.items} index={agentIndex} />}
        </SessionDetails>
      )}
      {sheet === "about" && (
        <Modal variant="sheet" title={t("thread.about")} className="thread-sheet" onClose={() => setSheet(null)} returnFocus={more}>
          <p className="thread-about-text">{t(thread === ROOM ? "thread.record_room" : "thread.record_agent")}</p>
          {/* FR-022: a conversation's threads are linked, never a full record of what was said. */}
          {ticket && <p className="thread-about-text">{t("roster.linked_note")}</p>}
          {card?.terminal_available && (
            <button
              type="button"
              className="button"
              onClick={() => {
                setSheet(null);
                onShowTerminal();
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
    </>
  );
}

function rosterWord(t: (key: string) => string, agent: RosterAgent | null): string {
  return agent ? t(agentStateKey(agent)) : t("roster.outside");
}

/** FR-027, US3: conversation or terminal, one action. Two toggles, the pressed one marked by more
 *  than colour; a terminal that cannot open says why on a press (010 FR-011). */
export interface BothControl {
  on: boolean;
  dir: "row" | "column";
  onBoth: () => void;
  /** Only while the other direction fits too: otherwise there is nothing to switch to. */
  onDir: ((dir: "row" | "column") => void) | null;
}

function ViewSwitch({
  terminal,
  terminalWhy,
  iconsOnly,
  onTerminal,
  onConversation,
  both,
}: {
  both: BothControl | null;
  terminal: boolean;
  terminalWhy: string | null;
  iconsOnly: boolean;
  onTerminal: () => void;
  onConversation: () => void;
}) {
  const { t } = useTranslation();
  const id = useId();
  return (
    <span className="view-switch" role="group" aria-label={t("session.view")}>
      <button
        type="button"
        className="view-switch-part touch-target"
        aria-pressed={!terminal}
        aria-label={iconsOnly ? t("session.conversation") : undefined}
        title={iconsOnly ? t("session.conversation") : undefined}
        onClick={() => terminal && onConversation()}
      >
        <Icon name="lead" size={18} />
        {!iconsOnly && <span>{t("session.conversation")}</span>}
      </button>
      <button
        id="open-terminal"
        type="button"
        className="view-switch-part touch-target"
        aria-pressed={terminal && !both?.on}
        aria-disabled={terminalWhy !== null || undefined}
        aria-describedby={terminalWhy ? id : undefined}
        aria-label={iconsOnly ? t("thread.terminal") : undefined}
        title={terminalWhy ?? (iconsOnly ? t("thread.terminal") : undefined)}
        onClick={(e) => {
          if (terminalWhy !== null) {
            showWhy(terminalWhy, e.currentTarget);
            return;
          }
          if (!terminal || both?.on) onTerminal();
        }}
      >
        <Icon name="terminal" size={18} />
        {!iconsOnly && <span>{t("thread.terminal")}</span>}
      </button>
      {both && terminalWhy === null && (
        <button
          type="button"
          className="view-switch-part touch-target"
          aria-pressed={terminal && both.on}
          aria-label={iconsOnly ? t("session.both") : undefined}
          title={iconsOnly ? t("session.both") : t("session.both_note")}
          onClick={() => !(terminal && both.on) && both.onBoth()}
        >
          <Icon name={both.dir === "row" ? "panel" : "panel_below"} size={18} />
          {!iconsOnly && <span>{t("session.both")}</span>}
        </button>
      )}
      {both?.onDir && terminal && both.on && (
        <button
          type="button"
          className="view-switch-part view-switch-dir touch-target"
          aria-label={t(both.dir === "row" ? "session.both_stack" : "session.both_side")}
          title={t(both.dir === "row" ? "session.both_stack" : "session.both_side")}
          onClick={() => both.onDir?.(both.dir === "row" ? "column" : "row")}
        >
          <Icon name={both.dir === "row" ? "panel_below" : "panel"} size={18} />
        </button>
      )}
      {terminalWhy && (
        <span id={id} className="visually-hidden">
          {terminalWhy}
        </span>
      )}
    </span>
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
