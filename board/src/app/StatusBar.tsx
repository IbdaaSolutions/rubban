import { useId, useRef, useState, type ReactNode, type RefObject } from "react";
import { useTranslation } from "react-i18next";

import { api, ApiError, type CardData, type ThreadMeta } from "../api";
import { ContextMeter, Cost, Fact, UsageFacts, useUsageAge } from "../components/ContextMeter";
import { Icon } from "../components/Icon";
import { useLockLine } from "../components/LockMark";
import { Ltr } from "../components/Ltr";
import { Modal } from "../components/Modal";
import { showWhy } from "../components/WhyNote";
import { duration, messageTime } from "../components/time";
import { Confirm, refusalText } from "./ConversationActions";
import { errorText } from "./ConversationList";
import { SessionFacts } from "./ContextPane";
import { useLive } from "./live";

// A session's facts (005 FR-019): its model and how long this conversation has run, each with
// where it comes from and since when. A value Rubban does not know is a dash with the reason.
// 008: effort, context, lines changed and (where the project shows it) cost, from Claude Code's
// status-line input (UsageFacts), each with its source and age. 006 US4: Compact and Restart, each after a confirm,
// for a session with a conversation; the result of a press is said here, from the catalogue.
const COMPACT = "/compact"; // Claude Code's own command: a code island in every sentence

export function StatusBar({
  card,
  meta,
  name,
  sheet,
  tools,
}: {
  card: CardData | null;
  meta: ThreadMeta | undefined;
  name: string;
  /** A phone (or a folded head): every reading opens as a sheet; elsewhere they unfold in place. */
  sheet: boolean;
  /** The session's tools, at the strip's end where they fit (not on a phone: they are in ⋯). */
  tools?: ReactNode;
}) {
  const { t, i18n } = useTranslation();
  const { serviceNow } = useLive();
  const [open, setOpen] = useState(false);
  const fold = useRef<HTMLButtonElement>(null);
  const panel = useId();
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
  const facts = (shown: boolean) => (
    <dl className="statusbar-facts" aria-label={t("statusbar.label")}>
      <Fact term={t("statusbar.model")} why={modelWhy} stale={reported !== null && card?.usage?.stale === true} shown={shown}>
        {model ? <Ltr value={model} /> : t("context.unknown")}
      </Fact>
      {card && <UsageFacts card={card} shown={shown} />}
      <Fact term={t("statusbar.conversation")} why={ageWhy} stale={false} shown={shown}>
        {age ?? t("context.unknown")}
      </Fact>
    </dl>
  );
  // 010 FR-006: one line under the thread's name, at every size (the context meter, the model,
  // and a stale or unknown flag: never hidden by the fold, Constitution V). A press shows every
  // reading, each with its source and age on screen, the session's own facts (what the live
  // session pane held), and Compact and Restart: in place beside the thread, a sheet on a phone.
  const usage = card?.usage ?? null;
  const effort = card?.effort ?? usage?.effort ?? null;
  const flag = usage?.stale ? "stale" : usage === null || usage.context_pct === null ? "unknown" : null;
  return (
    <div className={sheet ? "statusbar statusbar-fold" : "statusbar statusbar-fold session-strip"}>
      <button
        ref={fold}
        type="button"
        className="status-fold touch-target"
        aria-haspopup={sheet ? "dialog" : undefined}
        aria-expanded={open}
        aria-controls={sheet ? undefined : panel}
        onClick={() => setOpen(sheet ? true : !open)}
      >
        {sheet && <span className="visually-hidden">{t("statusbar.label")}</span>}
        <ContextMeter usage={usage} missing={card?.usage_missing ?? null} compact />
        <span className="status-fold-model">{model ? <Ltr value={model} /> : t("context.unknown")}</span>
        {/* Beside a pane the line has room for the rest of the pulse: effort, cost where the
            project shows it, and the conversation's age; their sources are in the unfolded facts. */}
        {!sheet && effort && (
          <span className="status-fold-extra">
            <span className="visually-hidden">{t("usage.effort")} </span>
            {effort}
          </span>
        )}
        {!sheet && card?.cost_shown === true && usage?.cost_usd != null && (
          <span className="status-fold-extra">
            <span className="visually-hidden">{t("usage.estimate")} </span>
            <Cost usd={usage.cost_usd} />
          </span>
        )}
        {!sheet && age && (
          <span className="status-fold-extra">
            <span className="visually-hidden">{t("statusbar.conversation")} </span>
            {age}
          </span>
        )}
        {flag && (
          <span className={`status-fold-flag is-${flag}`}>
            <Icon name={flag === "stale" ? "check_pending" : "check_unknown"} size={14} />
            <span>{t(`display.${flag}`)}</span>
          </span>
        )}
        {/* Beside a pane the press is said in words at the line's end, where the eye looks for
            more; a phone's whole line is one press, its ⋯ enough. */}
        {sheet ? (
          <span className="status-fold-more" aria-hidden="true">
            <Icon name="more" size={16} />
          </span>
        ) : (
          <span className="status-fold-more status-fold-open">
            <span className="status-fold-label">{t("statusbar.label")}</span>
            <Icon name="expand" size={16} />
          </span>
        )}
      </button>
      {!sheet && tools}
      {!sheet && open && (
        <div id={panel} className="session-panel" role="region" aria-label={t("statusbar.label")}>
          {facts(true)}
          <SessionFacts card={card} />
          <SessionActions card={card} name={name} />
        </div>
      )}
      {sheet && open && (
        <Modal variant="sheet" title={t("statusbar.label")} className="statusbar-sheet" onClose={() => setOpen(false)} returnFocus={fold}>
          {facts(true)}
          <SessionActions card={card} name={name} />
        </Modal>
      )}
    </div>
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
