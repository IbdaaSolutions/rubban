import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { api, ApiError, type CardData, type RoomMessage } from "../api";
import { BackLink } from "../components/BackLink";
import { Ltr } from "../components/Ltr";
import { Menu } from "../components/Menu";
import { StatusBadge } from "../components/StatusBadge";
import { relativeAge } from "../components/time";
import { visible } from "../components/visible";
import { Composer } from "./Composer";
import { cardFor, ROOM, useLive } from "./live";
import { Messages } from "./Messages";
import { NewConversation } from "./NewConversation";
import { RemoteControlDialog } from "./RemoteControl";
import { historyHref, openTerminal, projectHref } from "./router";

// One conversation (FR-088 to FR-092, FR-100, FR-103): the lead's room or one agent. The header
// says what the session is doing; an action card says what it needs from you and lets you act;
// the terminal opens over the board, never instead of it.
export function Thread({ thread }: { thread: string }) {
  const { t, i18n } = useTranslation();
  const { cards, workspace, threads, elapsed, threadMeta, project } = useLive();
  const [confirm, setConfirm] = useState(false);
  // The result of an action outlives its card: the card goes away once the session moves on.
  const [notice, setNotice] = useState<string | null>(null);
  // A failed clear is shown whatever else the thread shows (akhiq T090 cycle 5).
  const [clearFailed, setClearFailed] = useState(false);
  const card = cardFor(cards, thread);
  const messages = threads[thread] ?? [];
  const [seenAt, setSeenAt] = useState(messages.length);
  const [naming, setNaming] = useState(false); // "Turn on Remote Control": asking for its name
  const more = useRef<HTMLButtonElement>(null); // "More actions": where that dialog returns focus
  // One Interrupt at a time: busy (and off) until the service answers, so a double tap sends one Esc.
  const [interrupting, setInterrupting] = useState(false);
  const interruptSent = useRef(false);
  if (notice && messages.length !== seenAt) {
    setNotice(null); // a newer message says more than the notice did
    setSeenAt(messages.length);
  } else if (!notice && messages.length !== seenAt) setSeenAt(messages.length);
  const members = (workspace?.members ?? []).map((m) => m.name);
  const known = thread === ROOM || members.includes(thread);
  const name = thread === ROOM ? t("room.lead") : thread; // as shown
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
  // Where the state comes from, with its age (Constitution V: never a state without its source).
  const src = card?.source ? sourceKey(card.source) : null;
  const observed =
    src && age
      ? t("card.observed", {
          source: t(src.key, { event: src.event ?? "" }),
          age,
        })
      : age;
  // Remote Control's state is read off the session's own screen (R9): said with that source and
  // its age, like the lane's. The age is measured on the service's clock where the card carries
  // one (its own observation and that observation's age), so this device's clock never skews it.
  const rcAge = card?.remote_control ? remoteControlAge(card, elapsed()) : null;
  const rcObserved =
    rcAge === null ? null : t("card.observed", { source: t("source.pane_text"), age: relativeAge(rcAge, i18n.language) });
  const waiting = card?.lane === "waiting_on_me";
  const activity =
    card === null
      ? t("thread.not_running", { name })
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
      const code = err instanceof ApiError ? err.code : "unknown_error";
      setNotice(t(`thread.interrupt_failed.${code}`, { name, defaultValue: t(`errors.${code}`, { defaultValue: t("errors.unknown_error") }) }));
    } finally {
      interruptSent.current = false;
      setInterrupting(false);
    }
    setSeenAt(messages.length);
  };
  // Remote Control for this conversation (D-27; 002 research F-rc), as its pane last said: turned
  // on with Claude Code's own /remote-control <name>, typed like a message, and off through its
  // status panel's "Disconnect this session", both only while the session is idle. Unknown when
  // the line that said so has scrolled away: then the board offers neither.
  const rcState = card?.remote_control_state ?? "off";
  const rcWritable = card !== null && card.remote_control_on_block_reason !== "composer_disabled";
  const rcOnBlock = card?.remote_control_on_block_reason ?? null;
  const rcOffBlock = card?.remote_control_off_block_reason ?? null;
  const rcFailed = (err: unknown) => {
    const code = err instanceof ApiError ? err.code : "unknown_error";
    setNotice(
      t(`thread.remote_control.failed.${code}`, {
        name,
        defaultValue: t(`composer.result.${code}`, { defaultValue: t("errors.unknown_error") }),
      }),
    );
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

  return (
    <section className="thread" aria-labelledby="thread-title">
      <header className="thread-head">
        <BackLink className="thread-back" href={projectHref(project)} />
        <div className="thread-title-block">
          <h1 id="thread-title" className="thread-title">
            {thread === ROOM ? name : <Ltr value={name} />}
          </h1>
          <p className="thread-sub">
            <StatusBadge card={card} />
            {observed && (
              <span className="thread-age" title={observed}>
                {observed}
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
                <span className="thread-rc">{t("thread.remote_control.on")}</span>
              ))}
            {rcObserved && (
              <span className="thread-rc-age" title={rcObserved}>
                {rcObserved}
              </span>
            )}
          </p>
        </div>
        <div className="thread-actions">
          <a className="button button-quiet" href={historyHref(project, thread)}>
            {t("history.open")}
          </a>
          <NewConversation thread={thread} />
          {offerInterrupt && (
            <button
              id="interrupt"
              type="button"
              className="button"
              disabled={card.interrupt_block_reason !== null || interrupting}
              aria-busy={interrupting}
              title={t("thread.interrupt_hint", { name })}
              aria-describedby={waiting ? "interrupt-why" : undefined}
              onClick={() => void interrupt()}
            >
              {t("thread.interrupt")}
            </button>
          )}
          {card?.remote_control?.kind === "session" && (
            <a
              id="open-app"
              className="button button-quiet"
              href={card.remote_control.url}
              target="_blank"
              rel="noreferrer noopener"
            >
              {t("card.open_remote")}{" "}
              <span className="ext" aria-hidden="true">
                ↗
              </span>
            </a>
          )}
          {card?.terminal_available && (
            <button
              id="open-terminal"
              type="button"
              className="button"
              onClick={() => openTerminal(project, thread)}
            >
              {t("thread.terminal")}
            </button>
          )}
          <Menu
            triggerRef={more}
            label={t("thread.more")}
            button={<span aria-hidden="true">⋯</span>}
          >
            {(close) =>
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
                  {/* This session's own link is in the header; without it, the app's list. */}
                  {card?.remote_control && card.remote_control.kind !== "session" && (
                    <>
                      <a
                        className="menu-item"
                        href={card.remote_control.url}
                        target="_blank"
                        rel="noreferrer noopener"
                      >
                        {t("card.open_remote_generic")}{" "}
                        <span className="ext" aria-hidden="true">
                          ↗
                        </span>
                      </a>
                      <hr className="menu-rule" />
                    </>
                  )}
                  {rcWritable && rcState === "off" && (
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
                          : t(`composer.blocked.${rcOnBlock}`, { defaultValue: t("composer.blocked.unknown") })}
                      </p>
                      <hr className="menu-rule" />
                    </>
                  )}
                  {rcWritable && rcState === "on" && (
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
                          : t(`composer.blocked.${rcOffBlock}`, { defaultValue: t("composer.blocked.unknown") })}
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
                  {card !== null && rcState === "unknown" && (
                    <>
                      <p className="menu-note">{t("thread.remote_control.unknown", { name })}</p>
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
              )
            }
          </Menu>
        </div>
      </header>
      {naming && card && (
        <RemoteControlDialog
          session={session}
          label={name}
          onTurnOn={remoteOn}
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
        <ActionCard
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
      <p className="thread-record-note">
        {t(thread === ROOM ? "thread.record_room" : "thread.record_agent")}
      </p>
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
        <Messages thread={thread} messages={messages} />
      )}
      <p className="thread-activity" role="status">
        {activity}
      </p>
      {/* Thread itself is keyed per conversation (App), so these remount with it. */}
      <Composer thread={thread} card={card} members={members} />
    </section>
  );
}

/** Seconds since Remote Control's state was read off the session's screen, or null when it has
 * not been read. Measured on the service's clock when the card's own observation gives it. */
function remoteControlAge(card: CardData, sinceReceived: number): number | null {
  const read = card.remote_control_observed_at === null ? NaN : Date.parse(card.remote_control_observed_at);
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
  if (source.startsWith("board:")) return { key: "source.board" };
  return { key: `source.${source}` };
}

// What the session needs from you, with the ways to act (FR-100, FR-103). Allow once and Deny
// exist only when the owner turned answering on. The command shown is the one the hook reported
// (FR-104); the answer carries its digest, so it can only approve that command.
function ActionCard({
  thread,
  name,
  card,
  messages,
  onDone,
}: {
  thread: string;
  name: string;
  card: CardData;
  messages: RoomMessage[];
  onDone: (notice: string) => void;
}) {
  const { t } = useTranslation();
  const { project } = useLive();
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<string | null>(null);
  const terminal = card.terminal_available && (
    <button
      type="button"
      className="button"
      id="card-terminal"
      onClick={() => openTerminal(project, thread)}
    >
      {t("thread.terminal")}
    </button>
  );
  const fail = (err: unknown) => {
    const code = err instanceof ApiError ? err.code : "unknown_error";
    setResult(
      t(`answer.result.${code}`, {
        defaultValue: t(`composer.result.${code}`, {
          defaultValue: t("errors.unknown_error"),
        }),
      }),
    );
  };

  if (card.error) {
    const last = [...messages]
      .reverse()
      .find((m) => m.author === "user" && m.mine);
    const again = async () => {
      if (!last) return;
      setBusy(true);
      try {
        if (thread === ROOM) {
          if (!project) throw new ApiError(0, "unknown_error");
          await api.roomSend(project, last.mentions, last.text);
        }
        else await api.compose(card.id, last.text);
        setResult(t("action_card.sent_again"));
        onDone(t("action_card.sent_again"));
      } catch (err) {
        fail(err);
      } finally {
        setBusy(false);
      }
    };
    return (
      <section
        className="action-card action-failed"
        aria-labelledby="action-title"
      >
        <h2 id="action-title" className="action-title">
          {t(`turn_errors.${card.reason ?? ""}`, {
            defaultValue: t("thread.failed", { code: card.reason ?? "" }),
          })}
        </h2>
        <p className="action-body">{t("action_card.failed_body", { name })}</p>
        <div className="action-buttons">
          {last && (
            <button
              type="button"
              className="button button-primary"
              disabled={busy}
              onClick={() => void again()}
            >
              {t("action_card.send_again")}
            </button>
          )}
          {terminal}
        </div>
        {result && (
          <p className="action-result" role="status">
            {result}
          </p>
        )}
      </section>
    );
  }

  const tool = card.permission?.tool ?? card.tool;
  const decide = async (decision: "allow" | "deny") => {
    if (!card.permission?.digest) return;
    setBusy(true);
    try {
      // The digest of the command shown here: the answer is for exactly that command.
      const r = await api.answerPermission(
        card.id,
        card.permission.request,
        card.permission.digest,
        decision,
      );
      // An unconfirmed answer is never presented as done: say only what is known.
      const done =
        r.outcome === "uncertain"
          ? t("answer.uncertain_only")
          : t(`answer.done_${decision}`, { name });
      setResult(done);
      onDone(done);
    } catch (err) {
      fail(err);
    } finally {
      setBusy(false);
    }
  };
  // Only ever for a command the user can see: nothing shown, nothing to approve.
  const canAnswer =
    card.can_answer &&
    !!card.permission?.command &&
    card.permission.digest != null &&
    tool !== null;

  return (
    <section
      className="action-card action-waiting"
      aria-labelledby="action-title"
    >
      <h2 id="action-title" className="action-title">
        {tool ? (
          <>{t("action_card.wants", { name, tool })}</>
        ) : (
          t("thread.waiting", { name })
        )}
      </h2>
      {card.permission?.command ? (
        <pre className="action-command" dir="ltr">
          <code>{visible(card.permission.command)}</code>
        </pre>
      ) : (
        <p className="action-body">
          {t(card.remote_control ? "action_card.answer_elsewhere" : "action_card.answer_elsewhere_no_app")}
        </p>
      )}
      <div className="action-buttons">
        {canAnswer && (
          <>
            <button
              type="button"
              className="button button-primary"
              disabled={busy}
              onClick={() => void decide("allow")}
            >
              {t("answer.allow_once")}
            </button>
            <button
              type="button"
              className="button button-danger"
              disabled={busy}
              onClick={() => void decide("deny")}
            >
              {t("answer.deny")}
            </button>
          </>
        )}
        {terminal}
        {!canAnswer && card.remote_control?.kind === "session" && (
          <a
            className="button"
            href={card.remote_control.url}
            target="_blank"
            rel="noreferrer noopener"
          >
            {t("action_card.answer_in_claude")}{" "}
            <span className="ext" aria-hidden="true">
              ↗
            </span>
          </a>
        )}
      </div>
      {result && (
        <p className="action-result" role="status">
          {result}
        </p>
      )}
    </section>
  );
}
