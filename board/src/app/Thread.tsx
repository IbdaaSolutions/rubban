import { useEffect, useState } from "react";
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
  if (notice && messages.length !== seenAt) {
    setNotice(null); // a newer message says more than the notice did
    setSeenAt(messages.length);
  } else if (!notice && messages.length !== seenAt) setSeenAt(messages.length);
  const members = (workspace?.members ?? []).map((m) => m.name);
  const known = thread === ROOM || members.includes(thread);
  const name = thread === ROOM ? t("room.lead") : thread;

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
  const waiting = card?.lane === "waiting_on_me";
  const activity =
    card === null
      ? t("thread.not_running", { name })
      : card.lane === "working"
        ? t("thread.working", { name })
        : null;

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
          </p>
        </div>
        <div className="thread-actions">
          <a className="button button-quiet" href={historyHref(project, thread)}>
            {t("history.open")}
          </a>
          <NewConversation thread={thread} />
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
                  {card && (
                    <a
                      className="menu-item"
                      href={card.remote_control.url}
                      target="_blank"
                      rel="noreferrer noopener"
                    >
                      {t(
                        card.remote_control.kind === "session"
                          ? "card.open_remote"
                          : "card.open_remote_generic",
                      )}{" "}
                      <span className="ext" aria-hidden="true">
                        ↗
                      </span>
                    </a>
                  )}
                  <hr className="menu-rule" />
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
        waiting ||
        (card !== null &&
          !card.composer_available &&
          card.lane !== "working") ? (
          <div className="thread-spacer" />
        ) : (
          <p className="thread-empty-note">
            {thread === ROOM
              ? t("room.empty")
              : t("thread.empty_agent", { name })}
          </p>
        )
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
        <p className="action-body">{t("action_card.answer_elsewhere")}</p>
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
        {!canAnswer && card.remote_control.kind === "session" && (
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
