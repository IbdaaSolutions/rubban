import { useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { api, ApiError, type CardData, type RoomMessage } from "../api";
import { errorText } from "../app/ConversationList";
import { ROOM } from "../app/live";
import { openTerminal } from "../app/router";
import { Icon } from "./Icon";
import { LockLine } from "./LockMark";
import { Ltr, slot, withIslands } from "./Ltr";
import { RetryButton } from "./RetryButton";
import { displayState } from "./displayState";
import { visible } from "./visible";

// What a session needs from you, with the ways to act (FR-100, FR-103; 005 FR-021). Allow once
// and Deny exist only when the owner turned answering on, and only for a command the user can
// see. The command shown is the one the hook reported (FR-104); the answer carries its digest, so
// it can only approve that command. No key or gesture answers (005 FR-023): only these buttons,
// pressed on purpose. Forms: full (thread, queue item), compact (rail, band), touch (phone).
// A failed turn shows here too, with "Send it again" (the failed form); a rate-limited one also
// offers Retry (006 US3) where the card allows it. While the conversation is locked (006 US5),
// every answer and send here is off, saying who locked it and when; "Answer in terminal" stays.
type PermissionForm = "full" | "compact" | "touch";

export function PermissionCard({
  project,
  thread,
  name,
  card,
  messages = [],
  form = "full",
  onDone = () => undefined,
  onTerminal,
}: {
  project: string | null;
  thread: string;
  name: string;
  card: CardData;
  messages?: RoomMessage[];
  form?: PermissionForm;
  onDone?: (notice: string) => void;
  /** 012 US9: open the session's terminal in place (over the page), instead of its own page. */
  onTerminal?: () => void;
}) {
  const { t } = useTranslation();
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<string | null>(null);
  const terminal = card.terminal_available && (
    <button type="button" className="button perm-terminal touch-target" onClick={() => (onTerminal ? onTerminal() : openTerminal(project, thread, card.id))}>
      <Icon name="terminal" size={18} />
      <span>{t("perm.answer_in_terminal")}</span>
    </button>
  );
  const fail = (err: unknown) => setResult(errorText(t, err, ["answer.result", "composer.result", "errors"]));
  const heading = `perm-title-${card.id}-${form}`;
  const lockId = useId();
  const imagesId = useId();
  const locked = card.session_lock != null;
  const lockLine = <LockLine lock={card.session_lock} id={lockId} className="action-locked" />;

  if (card.error) {
    // Retry only where the card says it may be pressed now (Rate-limited, nothing in its way).
    const retry = displayState(card, null).state === "rate_limited" && card.retry_block_reason === null;
    const last = [...messages].reverse().find((m) => m.author === "user" && m.mine);
    // Images are never sent again (their uploads are used up): an image-only message cannot be
    // resent, and one with text resends its text alone; either way the card says so first.
    const hadImages = (last?.attachments.length ?? 0) > 0;
    const imagesOnly = hadImages && !last?.text.trim();
    const againOff = busy || locked || imagesOnly;
    const againWhy = locked ? lockId : hadImages ? imagesId : undefined;
    const again = async () => {
      if (!last || imagesOnly) return;
      setBusy(true);
      try {
        if (thread === ROOM) {
          if (!project) throw new ApiError(0, "unknown_error");
          await api.roomSend(project, last.mentions, last.text, []); // never its images
        } else await api.compose(card.id, last.text, []);
        setResult(t("action_card.sent_again"));
        onDone(t("action_card.sent_again"));
      } catch (err) {
        fail(err);
      } finally {
        setBusy(false);
      }
    };
    return (
      <section className="perm perm-failed action-card action-failed" data-form={form} aria-labelledby={heading}>
        <h2 id={heading} className="action-title">
          {t(`turn_errors.${card.reason ?? ""}`, {
            defaultValue: t("thread.failed", { code: card.reason ?? "" }),
          })}
        </h2>
        <p className="action-body">{t("action_card.failed_body", { name })}</p>
        {retry && (
          <>
            <p className="action-body">
              {withIslands(t("retry.note", { name: slot("name") }), { name: thread === ROOM ? name : <Ltr value={name} /> })}
            </p>
            <p className="action-body">{t("retry.limit")}</p>
          </>
        )}
        {lockLine}
        {last && hadImages && (
          <p id={imagesId} className="action-body">
            {t(imagesOnly ? "action_card.images_not_resent" : "action_card.text_only_resent")}
          </p>
        )}
        <div className="action-buttons">
          {retry && <RetryButton card={card.id} name={name} onResult={onDone} />}
          {last && (
            <button
              type="button"
              className={`button touch-target${retry ? "" : " button-primary"}`}
              disabled={againOff}
              aria-describedby={againWhy}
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
      const r = await api.answerPermission(card.id, card.permission.request, card.permission.digest, decision);
      // An unconfirmed answer is never presented as done: say only what is known.
      const done = r.outcome === "uncertain" ? t("answer.uncertain_only") : t(`answer.done_${decision}`, { name });
      setResult(done);
      onDone(done);
    } catch (err) {
      fail(err);
    } finally {
      setBusy(false);
    }
  };
  // Only ever for a command the user can see: nothing shown, nothing to approve.
  const canAnswer = card.can_answer && !!card.permission?.command && card.permission.digest != null && tool !== null;

  // The compact form repeats a full card shown elsewhere on the same screen (the rail beside the
  // thread): it is not a second region of the same name, and its title is not a heading.
  const Root = form === "compact" ? "div" : "section";
  const Title = form === "compact" ? "p" : "h2";
  return (
    <Root
      className="perm action-card action-waiting"
      data-form={form}
      aria-labelledby={form === "compact" ? undefined : heading}
    >
      <Title id={heading} className="action-title perm-title">
        <Icon name="flag" size={18} />
        <span>{tool ? t("action_card.wants", { name, tool }) : t("thread.waiting", { name })}</span>
      </Title>
      {card.permission?.command ? (
        <div className="perm-command" aria-label={t("perm.command_label", { name })}>
          <pre className="action-command" dir="ltr">
            <code>{visible(card.permission.command)}</code>
          </pre>
          {card.path && (
            <p className="perm-folder">
              {t("perm.in_folder", { folder: card.path })}
            </p>
          )}
        </div>
      ) : (
        <p className="action-body">
          {t(card.remote_control ? "action_card.answer_elsewhere" : "action_card.answer_elsewhere_no_app")}
        </p>
      )}
      {canAnswer && lockLine}
      <div className="action-buttons perm-answers">
        {canAnswer && (
          <>
            <button
              type="button"
              className="button button-primary perm-allow touch-target"
              disabled={busy || locked}
              aria-describedby={locked ? lockId : undefined}
              onClick={() => void decide("allow")}
            >
              {t("answer.allow_once")}
            </button>
            <button
              type="button"
              className="button button-danger perm-deny touch-target"
              disabled={busy || locked}
              aria-describedby={locked ? lockId : undefined}
              onClick={() => void decide("deny")}
            >
              {t("answer.deny")}
            </button>
          </>
        )}
        {terminal}
        {!canAnswer && card.remote_control && (
          <a className="button touch-target" href={card.remote_control.url} target="_blank" rel="noreferrer noopener">
            {t("action_card.answer_in_claude")}{" "}
            <span className="ext" aria-hidden="true">
              ↗
            </span>
          </a>
        )}
      </div>
      {form !== "compact" && <p className="perm-why">{t("perm.only_you")}</p>}
      {result && (
        <p className="action-result" role="status">
          {result}
        </p>
      )}
    </Root>
  );
}
