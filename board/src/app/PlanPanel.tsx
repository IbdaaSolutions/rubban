import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { api, ApiError, type ConversationItem, type ImplementHolder, type ImplementResult, type PlanDocument, type PlanReview, type RoomMessage } from "../api";
import { Ltr } from "../components/Ltr";
import { Modal } from "../components/Modal";
import { stateObserved } from "../components/ConversationState";
import { refusalText } from "./ConversationActions";
import { errorText } from "./ConversationList";
import { fullTime } from "./DateGroups";
import { useLive } from "./live";
import { recordHref, threadHref } from "./router";

// Plan first, then build (002 US5, FR-040 to FR-045). The mode badge shows only the mode the
// session itself last reported, with its source and age; nothing reported reads as unknown
// (Constitution V). A lead plan conversation's plan document is a copy Rubban keeps, labelled as
// a plan; a member's plan lives in its replies, so having no document there is normal. A user
// marks one exact reply or document version reviewed. Approving a plan or changing the mode
// happens only in the session: nothing here does either (Constitution IV, FR-043). "Start
// implementation" starts normal conversations and fills their message boxes with the plan text,
// never sending it (FR-044).

type T = (key: string, options?: Record<string, unknown>) => string;

/** The reported mode in words; a mode this board has no words for is named as Claude Code names it. */
export function modeWord(t: T, value: string | null): string {
  if (value === null) return t("plan.mode.unknown");
  const other = t("plan.mode.other", { mode: value });
  return /^[A-Za-z]+$/.test(value) ? t(`plan.mode.value.${value}`, { defaultValue: other }) : other;
}

function ModeIcon({ value }: { value: string | null }) {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      {value === null ? (
        // Not reported: a dashed ring around a question mark.
        <>
          <circle cx="12" cy="12" r="9" fill="none" stroke="currentColor" strokeWidth="2" strokeDasharray="4 3" />
          <path d="M9.5 9.5a2.5 2.5 0 1 1 3.5 2.3c-.6.3-1 .8-1 1.5V14M12 17h.01" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
        </>
      ) : value === "plan" ? (
        // A chart with a plotted course.
        <path
          d="M4 5h16v14H4z M7 15l3-4 3 2 4-5"
          fill="none"
          stroke="currentColor"
          strokeWidth="2"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      ) : (
        // Any other mode: a steering wheel's rim and hub.
        <>
          <circle cx="12" cy="12" r="8" fill="none" stroke="currentColor" strokeWidth="2" />
          <circle cx="12" cy="12" r="2.5" fill="currentColor" />
        </>
      )}
    </svg>
  );
}

/** The mode badge: shape and word, then where it was reported and how long ago. */
export function ModeBadge({ conversation }: { conversation: ConversationItem }) {
  const { t, i18n } = useTranslation();
  const { serviceNow } = useLive();
  const mode = conversation.permission_mode ?? null;
  const value = mode?.value ?? null;
  return (
    <span className="mode-badge">
      <span className={`status status-still ${value === null ? "status-unknown" : "mode-known"}`}>
        <ModeIcon value={value} />
        <span>{modeWord(t, value)}</span>
      </span>
      {value !== null && mode && (
        <span className="thread-age">{stateObserved(t, { state_source: mode.source, state_at: mode.at }, i18n.language, serviceNow())}</span>
      )}
    </span>
  );
}

/** Who reviewed it and when, or that nobody has: a word and a mark, never colour alone. */
function ReviewState({ reviewed }: { reviewed: { user: string | null; at: string } | null }) {
  const { t, i18n } = useTranslation();
  if (!reviewed) return <span className="plan-review-state">{t("plan.not_reviewed")}</span>;
  const time = fullTime(reviewed.at, i18n.language);
  return (
    <span className="plan-review-state plan-reviewed">
      <svg width="16" height="16" viewBox="0 0 24 24" aria-hidden="true" focusable="false">
        <path d="M5 12.5l4.5 4.5L19 7.5" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" />
      </svg>
      <span>{reviewed.user ? t("plan.reviewed_by", { user: reviewed.user, time }) : t("plan.reviewed", { time })}</span>
    </span>
  );
}

/** Mark one exact reply or document version reviewed; the service refuses a target that changed. */
function useReview(conversation: string, onReviewed: () => void) {
  const { t } = useTranslation();
  const [busy, setBusy] = useState<string | null>(null);
  const [failed, setFailed] = useState<{ ref: string; text: string } | null>(null);
  const mark = async (target_kind: PlanReview["target_kind"], target_ref: string) => {
    setBusy(target_ref);
    setFailed(null);
    try {
      await api.review(conversation, { target_kind, target_ref });
      onReviewed();
    } catch (err) {
      setFailed({ ref: target_ref, text: errorText(t, err) });
      onReviewed(); // a changed plan is shown as it is now
    } finally {
      setBusy(null);
    }
  };
  return { busy, failed, mark };
}

function ReviewRow({
  reviewed,
  canMark,
  busy,
  failed,
  onMark,
}: {
  reviewed: { user: string | null; at: string } | null;
  canMark: boolean;
  busy: boolean;
  failed: string | null;
  onMark: () => void;
}) {
  const { t } = useTranslation();
  return (
    <div className="plan-review">
      <ReviewState reviewed={reviewed} />
      {!reviewed && canMark && (
        <button type="button" className="button" disabled={busy} onClick={onMark}>
          {busy ? t("plan.marking") : t("plan.mark_reviewed")}
        </button>
      )}
      {failed && (
        <p className="thread-result" role="alert">
          {failed}
        </p>
      )}
    </div>
  );
}

const lastReply = (messages: RoomMessage[]): RoomMessage | null => messages.filter((m) => m.author !== "user").at(-1) ?? null;
const reviewOf = (reviews: PlanReview[], kind: PlanReview["target_kind"], ref: string) =>
  reviews.find((r) => r.target_kind === kind && r.target_ref === ref) ?? null;
const docRef = (plan: PlanDocument) => `${plan.name}@${plan.sha256}`;

/** A plan conversation's reply in its record: labelled as a plan; the newest one can be marked
 * reviewed. A review belongs to that reply only: a newer reply starts unreviewed (FR-042). */
export function usePlanReplyMark(
  conversation: ConversationItem | null,
  messages: RoomMessage[],
  reviews: PlanReview[],
  onReviewed: () => void,
): ((m: RoomMessage) => ReactNode) | undefined {
  const { t } = useTranslation();
  const { busy, failed, mark } = useReview(conversation?.id ?? "", onReviewed);
  if (conversation?.start_mode !== "plan") return undefined;
  const newest = lastReply(messages);
  return (m: RoomMessage) => {
    if (m.author === "user" || m.missed) return null;
    const review = reviewOf(reviews, "reply", m.id);
    return (
      <div className="plan-reply-mark">
        <span className="chip chip-static plan-label">{t("plan.reply_label")}</span>
        {(review || m.id === newest?.id) && (
          <ReviewRow
            reviewed={review}
            canMark={m.id === newest?.id}
            busy={busy === m.id}
            failed={failed?.ref === m.id ? failed.text : null}
            onMark={() => void mark("reply", m.id)}
          />
        )}
      </div>
    );
  };
}

export function PlanPanel({
  conversation,
  plan,
  reviews,
  messages,
  onReviewed,
}: {
  conversation: ConversationItem;
  plan: PlanDocument | null;
  reviews: PlanReview[];
  messages: RoomMessage[];
  onReviewed: () => void;
}) {
  const { t, i18n } = useTranslation();
  const heading = useId();
  const { busy, failed, mark } = useReview(conversation.id, onReviewed);
  const [implementing, setImplementing] = useState(false);
  const opener = useRef<HTMLButtonElement>(null);
  if (conversation.start_mode !== "plan") return null;

  const newest = lastReply(messages);
  const planReviewed = plan ? (plan.reviewed ?? reviewOf(reviews, "plan_file", docRef(plan))) : null;
  const reviewed = planReviewed !== null || (newest !== null && reviewOf(reviews, "reply", newest.id) !== null);

  return (
    <section className="plan-panel" aria-labelledby={heading}>
      <h2 id={heading} className="plan-heading">
        {t("plan.title")}
      </h2>
      <p className="thread-record-note">{t("plan.started_in_plan")}</p>
      <p className="thread-record-note">{t("plan.in_session_only")}</p>
      {plan ? (
        <article className="plan-doc" aria-label={t("plan.document.label")}>
          <h3 className="plan-doc-title">
            <span className="chip chip-static plan-label">{t("plan.document.label")}</span>
            <span className="plan-doc-meta">
              <Ltr value={plan.name} />
              <time dateTime={plan.created_at}>{t("plan.document.saved", { time: fullTime(plan.created_at, i18n.language) })}</time>
            </span>
          </h3>
          <p className="thread-record-note">{t("plan.document.scope")}</p>
          <div className="plan-text" dir="auto" tabIndex={0} role="region" aria-label={t("plan.document.text_label")}>
            {plan.text}
          </div>
          {plan.truncated && <p className="message-note">{t("plan.document.truncated")}</p>}
          <ReviewRow
            reviewed={planReviewed}
            canMark
            busy={busy === docRef(plan)}
            failed={failed?.ref === docRef(plan) ? failed.text : null}
            onMark={() => void mark("plan_file", docRef(plan))}
          />
        </article>
      ) : conversation.member === null && conversation.lead_folder_kind === "chosen" ? (
        // 012 FR-036, research R3 (H2 failed): a lead in a folder the owner chose writes its plans
        // to Claude Code's own folder, which Rubban does not read. Its plan replies still show.
        <p className="thread-notice notice-block plan-doc-none">{t("plan.document.not_shown_chosen")}</p>
      ) : (
        <p className="thread-record-note plan-doc-none">
          {conversation.member === null ? t("plan.document.none_lead") : t("plan.document.none_member")}
        </p>
      )}
      <div className="action-buttons plan-implement">
        <button ref={opener} type="button" className="button button-primary" disabled={!reviewed} onClick={() => setImplementing(true)}>
          {t("plan.implement.open")}
        </button>
      </div>
      {!reviewed && <p className="thread-record-note">{t("plan.implement.needs_review")}</p>}
      {implementing && (
        <ImplementDialog
          conversation={conversation}
          onClose={() => {
            setImplementing(false);
            opener.current?.focus();
          }}
        />
      )}
    </section>
  );
}

/** "Start implementation": pick members, see what holds their folders, confirm once, then each
 * member's outcome on its own. The plan text goes into each started member's message box, unsent. */
function ImplementDialog({ conversation, onClose }: { conversation: ConversationItem; onClose: () => void }) {
  const { t } = useTranslation();
  const { setDraft } = useLive();
  const title = useId();
  const project = conversation.project;
  const [members, setMembers] = useState<string[] | null>(null);
  const [chosen, setChosen] = useState<string[]>(conversation.member ? [conversation.member] : []);
  const [holders, setHolders] = useState<ImplementHolder[] | null>(null);
  const [results, setResults] = useState<ImplementResult[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);

  useEffect(() => {
    api.project(project).then(
      (r) => setMembers(r.members.map((m) => m.name)),
      (err: unknown) => {
        setMembers([]);
        setFailed(errorText(t, err));
      },
    );
  }, [project, t]);

  const close = onClose;
  const step = async <R,>(fn: () => Promise<R>, done: (r: R) => void) => {
    setBusy(true);
    setFailed(null);
    try {
      done(await fn());
    } catch (err) {
      setFailed(refusalText(t, err));
    } finally {
      setBusy(false);
    }
  };
  const check = () => void step(() => api.implementCheck(conversation.id, chosen), (r) => setHolders(r.members));
  const confirm = async () => {
    // Exactly what this step showed: the service stops nothing else.
    const seen = Object.fromEntries((holders ?? []).map((h) => [h.member, h.holding?.conversation ?? null]));
    setBusy(true);
    setFailed(null);
    try {
      const r = await api.implement(conversation.id, chosen, seen);
      // Filled, never sent: the user reads it in each box and sends it themselves.
      if (r.draft) for (const res of r.results) if (res.outcome === "started") setDraft(project, res.member, r.draft);
      setResults(r.results);
    } catch (err) {
      setFailed(refusalText(t, err));
      if (err instanceof ApiError && err.code === "holder_changed") {
        // Something else holds a folder now: show what holds them now, to confirm again.
        api.implementCheck(conversation.id, chosen).then(
          (fresh) => setHolders(fresh.members),
          (again: unknown) => {
            setHolders(null);
            setFailed(refusalText(t, again));
          },
        );
      }
    } finally {
      setBusy(false);
    }
  };
  // Only plan conversations are stopped here (R19); a normal one in the folder stays, and that
  // member's start is refused, said per member.
  const held = holders?.some((h) => h.holding?.start_mode === "plan") ?? false;

  return (
    <Modal className="sheet" labelledBy={title} onClose={close}>
      <div className="sheet-body">
        <h2 id={title} className="sheet-title">
          {t("plan.implement.title")}
        </h2>
        {results ? (
          <>
            <ul className="plan-results">
              {results.map((r) => (
                <li key={r.member} className={`plan-result plan-result-${r.outcome}`}>
                  <strong>
                    <Ltr value={r.member} />
                  </strong>
                  <span>{t(`plan.implement.outcome.${r.outcome}`)}</span>
                  {r.code && r.outcome !== "started" && <span className="choice-hint">{refusalText(t, new ApiError(0, r.code))}</span>}
                  {r.outcome !== "started" && r.params?.conversation && (
                    <a className="button" href={recordHref(r.params.conversation)} onClick={close}>
                      {t("conversation.open_holder")}
                    </a>
                  )}
                  {r.outcome === "started" && (
                    <a className="button" href={threadHref(project, r.member)} onClick={close}>
                      {t("plan.implement.open_member")}
                    </a>
                  )}
                </li>
              ))}
            </ul>
            <p className="thread-record-note">{t("plan.implement.draft_note")}</p>
            <div className="action-buttons sheet-buttons">
              <button type="button" className="button" onClick={close}>
                {t("context.close")}
              </button>
            </div>
          </>
        ) : holders ? (
          <>
            <ul className="plan-results">
              {holders.map((h) => (
                <li key={h.member} className="plan-result">
                  <strong>
                    <Ltr value={h.member} />
                  </strong>
                  <span>
                    {h.holding === null
                      ? t("plan.implement.free")
                      : h.holding.start_mode === "plan"
                        ? t("plan.implement.held_plan")
                        : t("plan.implement.held_normal")}
                  </span>
                  {h.holding && (
                    <a className="button" href={recordHref(h.holding.conversation)} onClick={close}>
                      {t("conversation.open_holder")}
                    </a>
                  )}
                </li>
              ))}
            </ul>
            <div className="action-buttons sheet-buttons">
              <button type="button" className={held ? "button button-danger" : "button button-primary"} disabled={busy} onClick={() => void confirm()}>
                {held ? t("plan.implement.confirm_stop") : t("plan.implement.confirm")}
              </button>
              <button type="button" className="button" disabled={busy} onClick={() => setHolders(null)}>
                {t("plan.implement.back")}
              </button>
            </div>
          </>
        ) : (
          <>
            <p className="thread-record-note">{t("plan.implement.intro")}</p>
            {members === null ? (
              <p>{t("board.loading")}</p>
            ) : members.length === 0 ? (
              <p className="empty">{t("plan.implement.no_members")}</p>
            ) : (
              <fieldset className="choices">
                <legend className="choices-legend">{t("plan.implement.members")}</legend>
                {members.map((m) => (
                  <label key={m} className="choice">
                    <input
                      type="checkbox"
                      checked={chosen.includes(m)}
                      onChange={(e) => setChosen((cur) => (e.target.checked ? [...cur, m] : cur.filter((x) => x !== m)))}
                    />
                    <span>
                      <Ltr value={m} />
                    </span>
                  </label>
                ))}
              </fieldset>
            )}
            <div className="action-buttons sheet-buttons">
              <button type="button" className="button button-primary" disabled={busy || chosen.length === 0} onClick={check}>
                {t("plan.implement.next")}
              </button>
              <button type="button" className="button" onClick={close}>
                {t("action.cancel")}
              </button>
            </div>
          </>
        )}
        {busy && (
          <p className="thread-record-note" role="status">
            {t("conversation.busy")}
          </p>
        )}
        {failed && (
          <p className="action-card action-failed" role="alert">
            {failed}
          </p>
        )}
      </div>
    </Modal>
  );
}
