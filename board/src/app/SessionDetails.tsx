import { useId, useRef, useState, type ReactNode, type RefObject } from "react";
import { useTranslation } from "react-i18next";

import { api, ApiError, type CardData, type ThreadMeta } from "../api";
import { ContextMeter, Fact, UsageFacts, useUsageAge } from "../components/ContextMeter";
import { Icon } from "../components/Icon";
import { useLockLine } from "../components/LockMark";
import { Ltr } from "../components/Ltr";
import { Modal } from "../components/Modal";
import { showWhy } from "../components/WhyNote";
import { duration, messageTime } from "../components/time";
import { Confirm, refusalText } from "./ConversationActions";
import { errorText } from "./ConversationList";
import { useLive } from "./live";

// 016: a session's facts on demand, from its head's menu (what the status strip and the live session
// pane held). 005 FR-019: its model and how long this conversation has run, each with where it comes
// from and since when. A value Rubban does not know is a dash with the reason. 008: effort, context,
// lines changed and (where the project shows it) cost, from Claude Code's status-line input
// (UsageFacts), each with its source and age on screen. 006 US4: Compact and Restart, each after a
// confirm, for a session with a conversation; the result of a press is said here, from the catalogue.
const COMPACT = "/compact"; // Claude Code's own command: a code island in every sentence

export function SessionDetails({
  card,
  meta,
  name,
  head,
  children,
  onClose,
  returnFocus,
}: {
  card: CardData | null;
  meta: ThreadMeta | undefined;
  name: string;
  /** What comes first: which conversation, its state's sentences, Remote Control, the lock. */
  head?: ReactNode;
  /** What comes last: the agent's threads across the open conversations. */
  children?: ReactNode;
  onClose: () => void;
  returnFocus: RefObject<HTMLButtonElement | null>;
}) {
  const { t, i18n } = useTranslation();
  const { serviceNow } = useLive();
  const started = meta?.started_at ? Date.parse(meta.started_at) : NaN;
  const age = Number.isNaN(started) ? null : duration((serviceNow().getTime() - started) / 1000, i18n.language);
  // The model Claude Code reports (its status line, with the sample's age) wins over the one the
  // launch asked for; the launch model shows only when no sample names one, labelled as such (V).
  const usageAge = useUsageAge(card?.usage);
  const reported = card?.usage?.model ?? null;
  const model = reported ?? card?.model ?? null;
  const modelWhy = reported
    ? usageAge
      ? t("usage.source", { age: usageAge })
      : t("usage.source_no_age")
    : card?.model
      ? t("statusbar.model_source")
      : t("statusbar.model_unknown");
  const ageWhy =
    meta?.started_at && age
      ? t("statusbar.conversation_source", { time: messageTime(meta.started_at, i18n.language) })
      : t("statusbar.conversation_unknown");
  return (
    <Modal variant="sheet" title={t("statusbar.label")} className="statusbar-sheet" onClose={onClose} returnFocus={returnFocus}>
      {head}
      <dl className="statusbar-facts" aria-label={t("statusbar.label")}>
        <Fact term={t("statusbar.model")} why={modelWhy} stale={reported !== null && card?.usage?.stale === true} shown>
          {model ? <Ltr value={model} /> : t("context.unknown")}
        </Fact>
        {card && <UsageFacts card={card} shown />}
        <Fact term={t("statusbar.conversation")} why={ageWhy} stale={false} shown>
          {age ?? t("context.unknown")}
        </Fact>
      </dl>
      <SessionFacts card={card} />
      <SessionActions card={card} name={name} />
      {children}
    </Modal>
  );
}

/** The session's own facts (005 FR-008): what this turn answers, when it began, the session's
 *  name and folder. Every fact is observed or configured; one not known is a dash. */
export function SessionFacts({ card }: { card: CardData | null }) {
  const { t, i18n } = useTranslation();
  const turn = card?.turn_from
    ? t(`nav.turn.${card.turn_from.kind}`, { name: card.turn_from.name ?? "" })
    : null;
  const dash = t("context.unknown");
  return (
    <dl className="facts">
      <div>
        <dt>{t("context.turn")}</dt>
        {/* "No turn running" only when the session was seen to finish its turn (idle, ready
            to review, or a failed turn); otherwise what it answers is not known: a dash. */}
        <dd>{turn ?? (card && (card.lane === "idle" || card.lane === "ready_to_review" || card.error) && !card.turn_started_at ? t("context.no_turn") : dash)}</dd>
      </div>
      <div>
        <dt>{t("context.started")}</dt>
        <dd>{card?.turn_started_at ? messageTime(card.turn_started_at, i18n.language) : dash}</dd>
      </div>
      <div>
        <dt>{t("context.session")}</dt>
        <dd className="mono">{card?.session ? <Ltr value={card.session} /> : dash}</dd>
      </div>
      <div>
        <dt>{t("context.path")}</dt>
        <dd className="mono">{card?.path ? <Ltr value={card.path} /> : dash}</dd>
      </div>
    </dl>
  );
}

/** The context meter in a session's head, once its share is at CONTEXT_HIGH_PCT (the audit): the
 *  head stays quiet below it, and the details keep it always. */
export const CONTEXT_HIGH_PCT = 80;
export function ContextHigh({ card }: { card: CardData | null }) {
  const usage = card?.usage ?? null;
  if (usage === null || usage.context_pct === null || usage.context_pct < CONTEXT_HIGH_PCT) return null;
  return (
    <span className="head-context">
      <ContextMeter usage={usage} missing={card?.usage_missing ?? null} labelled compact />
    </span>
  );
}

type Asking = "compact" | "restart" | "restart_unknown" | null;
type Said = { lines: string[]; failed: boolean };

/** Compact and Restart (006 US4, FR-011, FR-012): absent for a session without a conversation. */
function SessionActions({ card, name }: { card: CardData | null; name: string }) {
  const { t, i18n } = useTranslation();
  const id = useId();
  const [asking, setAsking] = useState<Asking>(null);
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<Said | null>(null);
  const sent = useRef(false); // one press, one request
  const compactRef = useRef<HTMLButtonElement>(null);
  const restartRef = useRef<HTMLButtonElement>(null);
  const lockLine = useLockLine(card?.session_lock ?? null);
  const offered = card !== null && card.restart_block_reason !== "no_conversation";

  // Why a button is off, in words: the lock line (who and when) while locked, else the reason.
  const compactWhy = (code: string): string =>
    code === "locked" && lockLine
      ? lockLine.text
      : t(`statusbar.compact_blocked.${code}`, { defaultValue: t(`composer.blocked.${code}`, { defaultValue: t("composer.blocked.unknown") }) });
  const restartWhy = (code: string): string =>
    t(`statusbar.restart_blocked.${code}`, { defaultValue: t("composer.blocked.unknown") });
  const compactBlock = card?.compact_block_reason ?? null;
  const restartBlock = card?.restart_block_reason ?? null;

  const params = { name, command: COMPACT };
  const compactFailed = (err: unknown) =>
    errorText(t, err, ["statusbar.compact_errors", "composer.result", "errors"], params);
  const restartFailed = (err: unknown): string[] => {
    if (!(err instanceof ApiError)) return [refusalText(t, err)];
    if (err.code === "restart_failed") {
      // Stopped, but the relaunch failed: said, then why, as two sentences (never joined in code).
      const inner = typeof err.params.code === "string" ? err.params.code : "unknown_error";
      return [t("statusbar.restart_errors.restart_failed", { name }), refusalText(t, new ApiError(err.status, inner))];
    }
    if (i18n.exists(`statusbar.restart_errors.${err.code}`)) return [t(`statusbar.restart_errors.${err.code}`, { name })];
    return [refusalText(t, err)];
  };

  const run = async (what: "compact" | "restart", anyway = false) => {
    if (!card || sent.current) return;
    sent.current = true;
    setBusy(true);
    setSaid(null);
    let next: Said;
    try {
      if (what === "compact") {
        await api.compact(card.id);
        next = { lines: [t("statusbar.compact_sent", params)], failed: false };
      } else {
        // The thread is the member's (or the lead's), so it follows the new launch's card itself.
        await api.restart(card.id, anyway);
        next = { lines: [t("statusbar.restart_done", { name })], failed: false };
      }
    } catch (err) {
      if (what === "restart" && !anyway && err instanceof ApiError && err.code === "not_resumable" && err.params.reason === "unknown") {
        // Rubban can't tell: nothing was stopped. Say so, and let the user choose to try.
        sent.current = false;
        setBusy(false);
        setAsking("restart_unknown");
        return;
      }
      next = { lines: what === "compact" ? [compactFailed(err)] : restartFailed(err), failed: true };
    } finally {
      sent.current = false;
      setBusy(false);
    }
    setSaid(next);
  };

  const close = (back: RefObject<HTMLButtonElement | null>) => {
    setAsking(null);
    back.current?.focus();
  };

  // An unavailable action stays focusable (aria-disabled), so its reason can be read and shown;
  // a press says the reason instead of acting.
  const press = (block: string | null, why: string, ask: Asking, from: Element) => {
    if (busy) {
      showWhy(t("composer.sending"), from); // one request at a time: said, never silent (FR-011)
      return;
    }
    if (block !== null) {
      setSaid({ lines: [why], failed: true });
      return;
    }
    setSaid(null);
    setAsking(ask);
  };

  return (
    <>
      {offered && (
        <div className="statusbar-actions">
          <span className="statusbar-act-wrap">
            <button
              ref={compactRef}
              type="button"
              className="button button-quiet statusbar-act touch-target"
              aria-disabled={compactBlock !== null || busy}
              aria-busy={busy && asking === null}
              aria-describedby={compactBlock !== null ? `${id}-compact-why` : undefined}
              title={compactBlock !== null ? compactWhy(compactBlock) : t("statusbar.compact_hint", params)}
              onClick={(e) => press(compactBlock, compactBlock !== null ? compactWhy(compactBlock) : "", "compact", e.currentTarget)}
            >
              <Icon name="compact" size={16} />
              <span>{t("statusbar.compact")}</span>
            </button>
            {compactBlock !== null && (
              <span id={`${id}-compact-why`} className="statusbar-why" role="tooltip">
                {compactWhy(compactBlock)}
              </span>
            )}
          </span>
          <span className="statusbar-act-wrap">
            <button
              ref={restartRef}
              type="button"
              className="button button-quiet statusbar-act touch-target"
              aria-disabled={restartBlock !== null || busy}
              aria-busy={busy && asking === null}
              aria-describedby={restartBlock !== null ? `${id}-restart-why` : undefined}
              title={restartBlock !== null ? restartWhy(restartBlock) : t("statusbar.restart_hint", { name })}
              onClick={(e) => press(restartBlock, restartBlock !== null ? restartWhy(restartBlock) : "", "restart", e.currentTarget)}
            >
              <Icon name="restart" size={16} />
              <span>{t("statusbar.restart")}</span>
            </button>
            {restartBlock !== null && (
              <span id={`${id}-restart-why`} className="statusbar-why" role="tooltip">
                {restartWhy(restartBlock)}
              </span>
            )}
          </span>
        </div>
      )}
      <p className={`statusbar-result${said?.failed ? " is-error" : ""}`} role="status">
        {said?.lines.map((line, i) => (
          // Two lines may read the same: the position is what tells them apart.
          <span key={i}>{line}</span>
        ))}
      </p>
      {asking === "compact" && (
        <AskDialog
          label={t("statusbar.compact")}
          text={t("statusbar.compact_confirm", params)}
          confirmLabel={t("statusbar.compact_go", params)}
          onClose={() => close(compactRef)}
          back={compactRef}
          onConfirm={() => void run("compact")}
        />
      )}
      {asking === "restart" && (
        <AskDialog
          label={t("statusbar.restart")}
          text={t("statusbar.restart_confirm", { name })}
          confirmLabel={t("statusbar.restart_go")}
          onClose={() => close(restartRef)}
          back={restartRef}
          onConfirm={() => void run("restart")}
        >
          {card?.lane === "working" && <p className="confirm-text confirm-warn">{t("statusbar.restart_cut")}</p>}
        </AskDialog>
      )}
      {asking === "restart_unknown" && (
        <AskDialog
          label={t("statusbar.restart")}
          text={t("statusbar.restart_unknown_confirm", { name })}
          confirmLabel={t("statusbar.restart_anyway")}
          onClose={() => close(restartRef)}
          back={restartRef}
          onConfirm={() => void run("restart", true)}
        >
          <p className="confirm-text">{t("conversation.resumable.unknown")}</p>
        </AskDialog>
      )}
    </>
  );
}

/** A confirm as a modal dialog (a sheet on phones). Escape and Cancel close it; either way focus
 * goes back to the button (``back``). */
function AskDialog({
  label,
  text,
  confirmLabel,
  onConfirm,
  onClose,
  back,
  children,
}: {
  label: string;
  text: string;
  confirmLabel: string;
  onConfirm: () => void;
  onClose: () => void;
  back: RefObject<HTMLButtonElement | null>;
  children?: ReactNode;
}) {
  return (
    <Modal className="sheet statusbar-confirm" label={label} onClose={onClose} returnFocus={back}>
      <div className="sheet-body">
        <Confirm
          text={text}
          confirmLabel={confirmLabel}
          onCancel={onClose}
          onConfirm={() => {
            onClose();
            onConfirm();
          }}
        >
          {children}
        </Confirm>
      </div>
    </Modal>
  );
}
